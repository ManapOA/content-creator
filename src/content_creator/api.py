import json
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import asynccontextmanager
from hashlib import sha256
from threading import RLock
from typing import Literal

from fastapi import FastAPI, Form, HTTPException, Request, status
from fastapi.responses import (
    FileResponse,
    HTMLResponse,
    JSONResponse,
    PlainTextResponse,
    RedirectResponse,
)
from pydantic import BaseModel, Field

from .access import READ_METHODS, studio_access
from .admin import admin_router
from .config import Settings
from .models import CreateRunRequest, PipelineRun, VoiceAssignment
from .orchestrator import PipelineOrchestrator
from .script import episode_script, season_script
from .season import (
    CreateSeasonRequest,
    EditShotRequest,
    RegenerateShotRequest,
    Season,
    SeasonPipeline,
)
from .season_ui import SEASON_HTML
from .storage import studio_lock

settings = Settings()
orchestrator = PipelineOrchestrator(settings)
seasons = SeasonPipeline(orchestrator)
executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pipeline")
active_jobs: dict[str, Future] = {}
jobs_lock = RLock()


@asynccontextmanager
async def lifespan(app: FastAPI):
    with studio_lock(settings.database_path):
        try:
            yield
        finally:
            with jobs_lock:
                pending = list(active_jobs.values())
            if pending:
                from concurrent.futures import wait
                wait(pending)


app = FastAPI(lifespan=lifespan, title="Content Creator Pipeline", version="0.1.1")
app.include_router(admin_router(lambda: settings))


@app.middleware("http")
async def protect_studio(request: Request, call_next: Callable):
    denied = studio_access(request, settings.studio_password.get_secret_value())
    # A tab can outlive a server restart from mock to live. Existing API clients omit this hint.
    if (denied is None and request.method not in READ_METHODS
            and request.query_params.get("studio_mode", settings.mode) != settings.mode):
        denied = JSONResponse(
            {"detail": "Режим студии изменился. Обновите страницу перед запуском."},
            status_code=409,
        )
    request.state.container_admin = bool(settings.container_admin and settings.studio_password.get_secret_value())
    response = denied if denied is not None else await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Cache-Control"] = "no-store"
    if request.url.path.startswith("/admin"):
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
            "img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
        )
        response.headers["Referrer-Policy"] = "no-referrer"
    elif request.url.path in {"/", "/studio/seasons"}:
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self' 'unsafe-inline'; "
            "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; "
            "base-uri 'none'; form-action 'self'"
        )
    return response


def studio_page(template: str) -> str:
    live = settings.mode == "live"
    notice = (
        "LIVE · GPT-6.3 Astra · Планирование и генерация используют платные API."
        if live else "MOCK · Без платных запросов."
    )
    if not live and settings.enable_video:
        notice += " Вместо видео создаются JSON-файлы."
    if not settings.enable_video:
        notice += " Генерация видео отключена (CC_ENABLE_VIDEO=false)."
    elif live:
        notice += (
            f" Лимит видео на эпизод с повторами — {settings.max_video_seconds} с."
            f" На ручные дубли отдельно — {settings.max_manual_video_seconds} с."
        )
    if not settings.enable_audio:
        notice += " Озвучка отключена."
    return template.replace("{{MODE}}", "live" if live else "mock").replace("{{NOTICE}}", notice)


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def dashboard() -> str:
    return studio_page(DASHBOARD_HTML)


@app.get("/studio/seasons", response_class=HTMLResponse, include_in_schema=False)
def season_dashboard() -> str:
    return studio_page(SEASON_HTML)


@app.get("/studio/state", include_in_schema=False)
def studio_state() -> dict:
    with jobs_lock:
        active = set(active_jobs)
    items = []
    for season_id, *parts in orchestrator.repository.studio_versions():
        material = json.dumps([*parts, season_id in active], ensure_ascii=False).encode()
        items.append({"id": season_id, "version": sha256(material).hexdigest()})
    return {"mode": settings.mode, "seasons": items}


@app.get("/studio/seasons/{season_id}", include_in_schema=False)
def studio_season(season_id: str) -> dict:
    season = get_season(season_id)
    with jobs_lock:
        busy = season_id in active_jobs
    runs = []
    for run_id in season.episode_ids:
        run = orchestrator.repository.get_run(run_id)
        if run is None:
            continue
        view = run.model_dump(mode="json", include={
            "id", "title", "stage", "status", "approved", "media_phase",
            "active_shot_id", "scenes", "error", "manual_video_seconds",
        })
        view["uncertain_fal_jobs"] = orchestrator.uncertain_fal_jobs(run)
        view["pending_manual_shots"] = [
            shot.id for shot in run.scenes
            if orchestrator.pending_manual_attempt(run, shot.id) is not None
        ]
        view["artifacts"] = [
            {"kind": artifact.kind, "path": artifact.path.replace(chr(92), "/").rsplit("/", 1)[-1],
             "scene_id": artifact.scene_id,
             "metadata": {k: v for k, v in artifact.metadata.items()
                          if k in {"attempt", "qc", "web_subtitles", "dialogue_overruns"}}}
            for artifact in run.artifacts
            if artifact.kind in {"video_clip", "animatic", "final_video"}
        ]
        runs.append(view)
    return {"season": season.model_dump(mode="json", exclude={"source_text", "planned_sources"}),
            "episodes": runs, "busy": busy, "style_label": season.animation_style.label,
            "enable_video": settings.enable_video,
            "enable_audio": settings.enable_audio,
            "manual_budget": settings.max_manual_video_seconds,
            "clip_seconds": settings.video_clip_seconds}


def require_season_mode(season: Season) -> None:
    try:
        seasons.require_mode(season)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


def queue_job(item_id: str, operation: Callable, *arguments: str | int) -> None:
    with jobs_lock:
        if item_id in active_jobs:
            raise HTTPException(status_code=409, detail="Задача уже в очереди или выполняется")
        future = executor.submit(operation, item_id, *arguments)
        active_jobs[item_id] = future

        def release(finished: Future) -> None:
            with jobs_lock:
                if active_jobs.get(item_id) is finished:
                    active_jobs.pop(item_id)

        future.add_done_callback(release)


@app.post("/seasons", response_model=Season, status_code=202)
def create_season(request: CreateSeasonRequest) -> Season:
    try:
        season = seasons.create(request)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    queue_job(season.id, seasons.plan)
    return season


@app.get("/seasons", response_model=list[Season],
         response_model_exclude={"__all__": {"source_text", "planned_sources"}})
def list_seasons() -> list[Season]:
    return [Season.model_validate_json(payload) for payload in orchestrator.repository.list_seasons()]


@app.get("/seasons/{season_id}", response_model=Season)
def get_season(season_id: str) -> Season:
    season = seasons.get(season_id)
    if season is None:
        raise HTTPException(status_code=404, detail="Season not found")
    return season


def script_download(text: str, filename: str) -> PlainTextResponse:
    return PlainTextResponse(
        text, headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/seasons/{season_id}/script.txt", response_class=PlainTextResponse)
def download_season_script(season_id: str) -> PlainTextResponse:
    season = get_season(season_id)
    if (len(season.episode_ids) != season.episode_count
            or len(season.outline) != season.episode_count):
        raise HTTPException(status_code=409, detail="План сезона ещё не готов")
    episodes = []
    for run_id in season.episode_ids:
        run = orchestrator.repository.get_run(run_id)
        if run is None or run.season_id != season.id or not run.plan_ready:
            raise HTTPException(status_code=409, detail="План сезона ещё не готов")
        episodes.append(run)
    lore = orchestrator.repository.get_lore(season.id)
    return script_download(season_script(season, episodes, lore), f"{season.id}.txt")


@app.post("/seasons/{season_id}/{action}", response_model=Season, status_code=202)
def advance_season(season_id: str, action: Literal["plan", "preview", "render"]) -> Season:
    season = get_season(season_id)
    require_season_mode(season)
    allowed = {
        "plan": {"pending", "planning", "plan_failed"},
        "preview": {"planned", "previewing", "preview_failed"},
        "render": {"planned", "preview_ready", "rendering", "render_failed"},
    }
    if season.status not in allowed[action]:
        raise HTTPException(status_code=409, detail="Action unavailable at this stage")
    if action != "plan" and not settings.enable_video:
        raise HTTPException(status_code=409, detail="Генерация видео отключена")
    operation = {"plan": seasons.plan, "preview": seasons.preview, "render": seasons.render}[action]
    queue_job(season_id, operation)
    return season


class ReconcileFalRequest(BaseModel):
    job_id: str = Field(min_length=1, max_length=180)
    request_id: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_-]{1,100}$")


@app.post("/seasons/{season_id}/episodes/{run_id}/fal/reconcile")
def reconcile_fal(season_id: str, run_id: str, request: ReconcileFalRequest) -> dict:
    with jobs_lock:
        if season_id in active_jobs:
            raise HTTPException(status_code=409, detail="Дождитесь завершения текущей задачи")
        season = get_season(season_id)
        if run_id not in season.episode_ids:
            raise HTTPException(status_code=404, detail="Эпизод не найден")
        require_season_mode(season)
        try:
            orchestrator.reconcile_fal(get_run(run_id), request.job_id, request.request_id)
        except KeyError as error:
            raise HTTPException(status_code=404, detail="Попытка не найдена") from error
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
    return {"status": "saved"}


@app.patch("/seasons/{season_id}/episodes/{run_id}/shots/{shot_id}")
def edit_shot(season_id: str, run_id: str, shot_id: str, edit: EditShotRequest) -> dict:
    with jobs_lock:
        if season_id in active_jobs:
            raise HTTPException(status_code=409, detail="Дождитесь завершения текущей задачи")
        try:
            run = seasons.edit_shot(season_id, run_id, shot_id, edit)
        except KeyError as error:
            raise HTTPException(status_code=404, detail="План не найден") from error
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
    return {"id": run.id, "updated_at": run.updated_at}


@app.post("/seasons/{season_id}/episodes/{run_id}/approve", response_model=PipelineRun)
def approve_episode(season_id: str, run_id: str) -> PipelineRun:
    with jobs_lock:
        if season_id in active_jobs:
            raise HTTPException(status_code=409, detail="Дождитесь завершения текущей задачи")
        try:
            return seasons.approve(season_id, run_id)
        except KeyError as error:
            raise HTTPException(status_code=404, detail="Эпизод не найден") from error
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error


@app.post("/seasons/{season_id}/episodes/{run_id}/shots/{shot_id}/regenerate", status_code=202)
def regenerate_shot(season_id: str, run_id: str, shot_id: str,
                    request: RegenerateShotRequest) -> dict[str, str]:
    with jobs_lock:
        try:
            run = seasons.reviewable_episode(season_id, run_id, for_update=True)
            seasons.check_regeneration(run, shot_id)
        except KeyError as error:
            raise HTTPException(status_code=404, detail="Эпизод или план не найден") from error
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        queue_job(season_id, seasons.regenerate, run_id, shot_id, request.note)
    return {"status": "queued"}


@app.post(
    "/seasons/{season_id}/episodes/{run_id}/shots/{shot_id}/takes/{attempt}/select",
    status_code=202,
)
def select_take(season_id: str, run_id: str, shot_id: str, attempt: int) -> dict[str, str]:
    with jobs_lock:
        try:
            run = seasons.reviewable_episode(season_id, run_id, for_update=True)
            seasons.check_take_selection(run, shot_id, attempt)
        except KeyError as error:
            raise HTTPException(status_code=404, detail="Эпизод или дубль не найден") from error
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error
        queue_job(season_id, seasons.select_take, run_id, shot_id, attempt)
    return {"status": "queued"}


@app.post(
    "/seasons/{season_id}/episodes/{run_id}/shots/{shot_id}/takes/{attempt}/discard",
    response_model=PipelineRun,
)
def discard_take(season_id: str, run_id: str, shot_id: str, attempt: int) -> PipelineRun:
    with jobs_lock:
        if season_id in active_jobs:
            raise HTTPException(status_code=409, detail="Дождитесь завершения текущей задачи")
        try:
            return seasons.discard_take(season_id, run_id, shot_id, attempt)
        except KeyError as error:
            raise HTTPException(status_code=404, detail="Эпизод или дубль не найден") from error
        except ValueError as error:
            raise HTTPException(status_code=409, detail=str(error)) from error


@app.post("/studio/runs", include_in_schema=False)
def studio_create_run(
    title: str = Form(..., min_length=1, max_length=200),
    source_text: str = Form(..., min_length=1, max_length=120_000),
    project_id: str = Form("default", min_length=1, max_length=120),
):
    run = orchestrator.create_run(project_id, title, source_text)
    queue_job(run.id, orchestrator.execute)
    return RedirectResponse(url=f"/?run={run.id}", status_code=303)


@app.post("/runs/{run_id}/retry", response_model=PipelineRun)
def retry_run(run_id: str) -> PipelineRun:
    run = orchestrator.repository.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    if run.season_id:
        raise HTTPException(status_code=409, detail="Retry this episode through its season")
    try:
        orchestrator.check_mode(run)
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    queue_job(run.id, orchestrator.execute)
    return run


def asset_path(run_id: str, filename: str):
    if filename.startswith(".") or filename.endswith((".tmp", ".part")):
        raise HTTPException(status_code=404, detail="Asset not found")
    root = settings.asset_dir.resolve()
    directory = (root / run_id).resolve()
    target = (directory / filename).resolve()
    if directory.parent != root or target.parent != directory or not target.is_file():
        raise HTTPException(status_code=404, detail="Asset not found")
    return target


@app.get("/assets/{run_id}/{filename}", include_in_schema=False)
def asset(run_id: str, filename: str):
    return FileResponse(
        asset_path(run_id, filename), filename=filename, content_disposition_type="inline",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/seasons/{season_id}/episodes/{run_id}/download", include_in_schema=False)
def download_episode(season_id: str, run_id: str):
    try:
        run = seasons.reviewable_episode(season_id, run_id)
    except KeyError as error:
        raise HTTPException(status_code=404, detail="Эпизод не найден") from error
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error
    if not run.approved:
        raise HTTPException(status_code=409, detail="Сначала утвердите эпизод")
    final = next(a for a in run.artifacts if a.kind == "final_video")
    filename = asset_path(run_id, final.path.replace(chr(92), "/").rsplit("/", 1)[-1])
    episode_number = get_season(season_id).episode_ids.index(run_id) + 1
    return FileResponse(filename, filename=f"episode-{episode_number:02}{filename.suffix}")


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "mode": settings.mode}


@app.get("/diagnostics")
def diagnostics():
    return settings.diagnostics()


@app.post("/runs", response_model=PipelineRun, status_code=status.HTTP_202_ACCEPTED)
def create_run(request: CreateRunRequest) -> PipelineRun:
    run = orchestrator.create_run(request.project_id, request.title, request.source_text)
    queue_job(run.id, orchestrator.execute)
    return run


@app.get("/runs", response_model=list[PipelineRun],
         response_model_exclude={"__all__": {"source_text", "fal_clip_attempts"}})
def list_runs() -> list[PipelineRun]:
    return orchestrator.repository.list_runs()


@app.get("/runs/{run_id}", response_model=PipelineRun)
def get_run(run_id: str) -> PipelineRun:
    run = orchestrator.repository.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    return run


@app.get("/runs/{run_id}/script.txt", response_class=PlainTextResponse)
def download_run_script(run_id: str) -> PlainTextResponse:
    run = get_run(run_id)
    if not run.plan_ready:
        raise HTTPException(status_code=409, detail="Раскадровка ещё не готова")
    return script_download(episode_script(run), f"{run.id}.txt")


@app.get("/projects/{project_id}/lore")
def get_lore(project_id: str):
    return orchestrator.repository.get_lore(project_id)


@app.patch("/projects/{project_id}/lore/{lore_id}/voice")
def assign_voice(project_id: str, lore_id: str, assignment: VoiceAssignment):
    with jobs_lock:
        if project_id in active_jobs:
            raise HTTPException(status_code=409, detail="Дождитесь завершения текущей задачи")
        season = seasons.get(project_id)
        if season is not None:
            require_season_mode(season)
        entity = orchestrator.repository.assign_voice(project_id, lore_id, assignment.voice_id)
    if not entity:
        raise HTTPException(status_code=404, detail="Lore entity not found")
    return entity


DASHBOARD_HTML = """<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>AI Content Studio</title><style>
:root{color-scheme:dark;--bg:#0e0f13;--card:#191b22;--muted:#9499a8;--accent:#a7f36b}
*:focus-visible{outline:2px solid #a7f36b;outline-offset:3px}*{box-sizing:border-box}body{margin:0;background:var(--bg);color:#f5f6f8;font:15px system-ui}
main{max-width:1100px;margin:auto;padding:32px 20px}h1{font-size:34px;margin:0 0 8px}.muted{color:var(--muted)}
.grid{display:grid;grid-template-columns:1.1fr .9fr;gap:20px;margin-top:24px}.card{background:var(--card);border:1px solid #292c35;border-radius:16px;padding:20px}
input,textarea{width:100%;background:#101218;color:white;border:1px solid #343844;border-radius:9px;padding:11px;margin:6px 0 14px}textarea{min-height:330px;resize:vertical}
button{background:var(--accent);color:#13200b;border:0;border-radius:9px;padding:11px 18px;font-weight:700;cursor:pointer}.run{border-bottom:1px solid #30333d;padding:12px 0}.run:last-child{border:0}.tag{font-size:12px;background:#292d38;border-radius:20px;padding:4px 8px}.completed{color:var(--accent)}.failed{color:#ff7777}
progress{width:100%;accent-color:var(--accent)}a{color:var(--accent)}@media(max-width:750px){.grid{grid-template-columns:1fr}}
#mode{color:var(--accent)}#mode[data-mode="live"]{color:#ffc46b}#diag{overflow-wrap:anywhere}
</style></head><body><main><h1>AI Content Studio</h1><p><a href="/studio/seasons">Мини-сериалы</a> · <a href="/admin">Админ-панель</a></p><div class="muted">Локальный конвейер: сценарий → лор → фокус-группа → голос → видео → QC → монтаж</div>
<p id="mode" data-mode="{{MODE}}" role="status">{{NOTICE}}</p>
<div id="diag" class="card" style="margin-top:20px">Проверяю конфигурацию…</div><div class="grid"><section class="card"><h2>Новый выпуск</h2>
<form method="post" action="/studio/runs?studio_mode={{MODE}}"><label>Проект</label><input name="project_id" maxlength="120" value="default" required><label>Название</label><input name="title" maxlength="200" placeholder="Глава 1" required>
<label>Исходный текст</label><textarea name="source_text" maxlength="120000" placeholder="Вставьте главу или рассказ…" required></textarea><button>Запустить агентов</button></form></section>
<section class="card"><h2>Запуски</h2><div id="runs">Загрузка…</div></section></div></main>
<script>
const escapeHtml=value=>String(value).replace(/[&<>"']/g,c=>({38:"&amp;",60:"&lt;",62:"&gt;",34:"&quot;",39:"&#39;"}[c.charCodeAt(0)]));
const stages=['ingest','storyboard','lore','focus_group','audio','video','quality','edit','complete'];
async function refresh(){let [d,r]=await Promise.all([fetch('/diagnostics').then(x=>x.json()),fetch('/runs').then(x=>x.json())]);
const notice=document.querySelector('#mode');
if (d.mode!==notice.dataset.mode){
  notice.textContent='Режим студии изменился. Обновите страницу перед запуском.';
  document.querySelector('form button').disabled=true;
  return;
}
const diag=document.querySelector('#diag');
const checks=Object.entries(d.checks).map(([k,v])=>k+' '+(v?'✓':'—')).join(' · ');
const status=d.missing.length?'Проверьте настройки для LIVE':'Настройки для LIVE заполнены';
diag.innerHTML=`<b>${status}</b><br><span class="muted">${escapeHtml(checks)}</span>`;
if (d.models) {
  const labels={text:'Текст',vision:'Проверка',image:'Кадры',video:'Видео',audio:'Озвучка'};
  const models=document.createElement('p');
  models.textContent=Object.entries(d.models).map(([key,name])=>(labels[key] || key)+' — '+name).join(' · ');
  diag.append(models);
}
document.querySelector('#runs').innerHTML=r.length?r.map(x=>{
  const p=(stages.indexOf(x.stage)+1)/stages.length*100;
  const final=x.artifacts.find(a=>a.kind==='final_video');
  const filename=final?.path.replaceAll(String.fromCharCode(92),'/').split('/').pop();
  const link=filename?`<a href="/assets/${encodeURIComponent(x.id)}/${encodeURIComponent(filename)}" target="_blank">Открыть результат</a>`:'';
  return `<div class="run"><b>${escapeHtml(x.title)}</b>
    <span class="tag ${x.status}">${x.status}</span>
    <div class="muted">${x.stage} · ${x.scenes.length} сцен</div>
    <progress max="100" value="${p}"></progress>
    ${x.error?`<div class="failed">${escapeHtml(x.error)}</div>`:''}${link}
    ${x.plan_ready?`<a href="/runs/${encodeURIComponent(x.id)}/script.txt">Сценарий TXT</a>`:''}</div>`;
}).join(''):'Запусков пока нет';
}
refresh();setInterval(refresh,3000);
</script></body></html>"""
