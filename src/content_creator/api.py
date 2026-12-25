import json
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import asynccontextmanager
from hashlib import sha256
from pathlib import Path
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
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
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
from .usage import SPEECH_PER_THOUSAND, VIDEO_RATES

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


app = FastAPI(lifespan=lifespan, title="Content Creator Pipeline", version=__version__)
app.mount("/ui", StaticFiles(directory=Path(__file__).with_name("ui")), name="ui")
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
            "font-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
        )
        response.headers["Referrer-Policy"] = "no-referrer"
    elif request.url.path in {"/", "/studio/seasons"}:
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; script-src 'self' 'unsafe-inline'; "
            "style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; "
            "media-src 'self' https://storage.googleapis.com https://*.elevenlabs.io; "
            "base-uri 'none'; form-action 'self'"
        )
    return response


def studio_page(template: str) -> str:
    live = settings.mode == "live"
    notice = (
        "LIVE · GPT-6.3 Astra · Планирование и генерация используют платные API."
        if live else "Тестовый режим · Без списаний"
    )
    if not live and settings.enable_video:
        notice = "Тестовый режим · Без списаний и генерации видео"
    if not settings.enable_video:
        notice += " · Видео отключено"
    elif live:
        notice += (
            f" Лимит видео на эпизод с повторами — {settings.max_video_seconds} с."
            f" На ручные дубли отдельно — {settings.max_manual_video_seconds} с."
        )
    if not settings.enable_audio:
        notice += " · Озвучка отключена"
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
    for run in orchestrator.repository.episode_runs(season.episode_ids):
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
    return {"season": season.model_dump(mode="json", exclude={"source_text", "planned_sources",
                                                             "translation_progress"}),
            "episodes": runs, "busy": busy, "style_label": season.animation_style.label,
            "enable_video": settings.enable_video,
            "enable_audio": settings.enable_audio,
            "manual_budget": settings.max_manual_video_seconds,
            "clip_seconds": settings.video_clip_seconds,
            "speech_kzt": SPEECH_PER_THOUSAND * settings.usd_kzt / 1000 if settings.enable_audio else 0,
            "clip_kzt": VIDEO_RATES[settings.fal_resolution] * settings.video_clip_seconds * settings.usd_kzt}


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
         response_model_exclude={"__all__": {"source_text", "planned_sources", "translation_progress"}})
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


@app.get("/seasons/{season_id}/translation.txt", response_class=PlainTextResponse)
def download_translation(season_id: str) -> PlainTextResponse:
    season = get_season(season_id)
    if season.mode != "live" or season.language == "source" or not season.planned_sources:
        raise HTTPException(status_code=404, detail="Перевод недоступен")
    return script_download("\n\n---\n\n".join(season.planned_sources), f"{season.id}-{season.language}.txt")


@app.get("/seasons/{season_id}/script.txt", response_class=PlainTextResponse)
def download_season_script(season_id: str) -> PlainTextResponse:
    season = get_season(season_id)
    if (len(season.episode_ids) != season.episode_count
            or len(season.outline) != season.episode_count):
        raise HTTPException(status_code=409, detail="План сезона ещё не готов")
    episodes = orchestrator.repository.episode_runs(season.episode_ids)
    if len(episodes) != season.episode_count or any(
        run.season_id != season.id or not run.plan_ready for run in episodes
    ):
        raise HTTPException(status_code=409, detail="План сезона ещё не готов")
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


@app.get("/studio/seasons/{season_id}/library", include_in_schema=False)
def season_library(season_id: str):
    season = get_season(season_id)

    def preview(path: str) -> str | None:
        file = Path(path)
        if file.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"} or not file.is_file():
            return None
        if file.resolve().parent.parent != settings.asset_dir.resolve():
            return None
        return f"/assets/{file.parent.name}/{file.name}"

    entities = []
    for entity in get_lore(season.id):
        if entity.kind not in {"character", "location"}:
            continue
        info = entity.model_dump(exclude={"reference_assets", "voice_id"})
        info["image"] = next((url for p in entity.reference_assets if (url := preview(p))), None)
        entities.append(info)
    frames = []
    for index, run in enumerate(orchestrator.repository.episode_runs(season.episode_ids), 1):
        shots = {s.id: s for s in run.scenes}
        for art in run.artifacts:
            if art.kind not in {"shot_frame", "shot_end"} or art.scene_id not in shots:
                continue
            shot = shots[art.scene_id]
            frames.append({"episode": index, "shot": shot.ordinal, "location": shot.location,
                           "continuity": shot.continuity, "ending": art.kind == "shot_end",
                           "reused": bool(art.metadata.get("reused")), "image": preview(art.path)})
    return {"entities": entities, "frames": frames}


@app.patch("/projects/{project_id}/lore/{lore_id}/voice")
def assign_voice(project_id: str, lore_id: str, assignment: VoiceAssignment):
    with jobs_lock:
        if project_id in active_jobs:
            raise HTTPException(status_code=409, detail="Дождитесь завершения текущей задачи")
        season = seasons.get(project_id)
        if season is not None:
            require_season_mode(season)
            if season.status != "planned":
                raise HTTPException(409, detail="Голоса меняются до начала озвучки.")
        try:
            entity = orchestrator.repository.assign_voice(project_id, lore_id, assignment.voice_id)
        except ValueError as error:
            raise HTTPException(409, detail=str(error)) from error
    if not entity:
        raise HTTPException(status_code=404, detail="Lore entity not found")
    return entity


DASHBOARD_HTML = """<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>Один выпуск · Content Creator</title>
<link rel="stylesheet" href="/ui/theme.css">
<link rel="stylesheet" href="/ui/studio.css">
</head><body>
<header class="mast wrap">
<a class="brand" href="/studio/seasons">Content Creator</a>
<nav aria-label="Студия"><a href="/studio/seasons">Мини-сериалы</a><a href="/" aria-current="page">Один выпуск</a><a href="/admin">Настройки</a></nav>
</header>
<main class="wrap">
<div class="hero"><div><h1>Один <em>выпуск</em></h1>
<p id="mode" data-mode="{{MODE}}" role="status">{{NOTICE}}</p></div>
<img src="/ui/frames.svg" alt="" width="540" height="194"></div>
<div class="grid"><section><h2>Новый выпуск</h2>
<form method="post" action="/studio/runs?studio_mode={{MODE}}">
<label>Проект<input name="project_id" maxlength="120" value="default" required></label>
<label>Название<input name="title" maxlength="200" placeholder="Глава 1" required></label>
<label>Исходный текст<textarea name="source_text" maxlength="120000" placeholder="Вставьте главу или рассказ…" required></textarea></label>
<button>Создать выпуск →</button></form></section>
<section><h2>История запусков</h2><div id="runs">Загрузка…</div>
<details><summary>Проверить подключение сервисов</summary><div id="diag">Проверяю настройки…</div></details></section></div></main>
<script>
const escapeHtml=value=>String(value).replace(/[&<>"']/g,c=>({38:"&amp;",60:"&lt;",62:"&gt;",34:"&quot;",39:"&#39;"}[c.charCodeAt(0)]));
const steps={ingest:'Подготовка',storyboard:'Раскадровка',lore:'Персонажи',focus_group:'Проверка сценария',
  audio:'Озвучка',video:'Видео',quality:'Проверка кадров',edit:'Монтаж',complete:'Завершено'};
const stages=Object.keys(steps);
const statuses={pending:'В очереди',running:'В работе',completed:'Готово',failed:'Ошибка'};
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
    <span class="tag ${x.status}">${statuses[x.status]}</span>
    <div class="muted">${steps[x.stage]} · Сцен: ${x.scenes.length}</div>
    <progress max="100" value="${p}"></progress>
    ${x.error?`<div class="failed">${escapeHtml(x.error)}</div>`:''}${link}
    ${x.plan_ready?`<a href="/runs/${encodeURIComponent(x.id)}/script.txt">Сценарий TXT</a>`:''}</div>`;
}).join(''):'Запусков пока нет';
}
refresh();
setInterval(() => { if (!document.hidden) refresh(); }, 3000);
</script></body></html>"""
