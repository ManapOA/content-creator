from concurrent.futures import ThreadPoolExecutor

from fastapi import FastAPI, Form, HTTPException, status
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse

from .config import Settings
from .models import CreateRunRequest, PipelineRun, VoiceAssignment
from .orchestrator import PipelineOrchestrator

settings = Settings()
orchestrator = PipelineOrchestrator(settings)
executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="pipeline")

app = FastAPI(title="Content Creator Pipeline", version="0.1.0")


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def dashboard() -> str:
    return DASHBOARD_HTML


@app.post("/studio/runs", include_in_schema=False)
def studio_create_run(
    title: str = Form(...), source_text: str = Form(...), project_id: str = Form("default")
):
    run = orchestrator.create_run(project_id, title, source_text)
    executor.submit(orchestrator.execute, run.id)
    return RedirectResponse(url=f"/?run={run.id}", status_code=303)


@app.post("/runs/{run_id}/retry", response_model=PipelineRun)
def retry_run(run_id: str) -> PipelineRun:
    run = orchestrator.repository.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    executor.submit(orchestrator.execute, run.id)
    return run


@app.get("/assets/{run_id}/{filename}", include_in_schema=False)
def asset(run_id: str, filename: str):
    root = settings.asset_dir.resolve()
    target = (root / run_id / filename).resolve()
    if root not in target.parents or not target.is_file():
        raise HTTPException(status_code=404, detail="Asset not found")
    return FileResponse(target)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "mode": settings.mode}


@app.get("/diagnostics")
def diagnostics():
    return settings.diagnostics()


@app.post("/runs", response_model=PipelineRun, status_code=status.HTTP_202_ACCEPTED)
def create_run(request: CreateRunRequest) -> PipelineRun:
    run = orchestrator.create_run(request.project_id, request.title, request.source_text)
    executor.submit(orchestrator.execute, run.id)
    return run


@app.get("/runs", response_model=list[PipelineRun])
def list_runs() -> list[PipelineRun]:
    return orchestrator.repository.list_runs()


@app.get("/runs/{run_id}", response_model=PipelineRun)
def get_run(run_id: str) -> PipelineRun:
    run = orchestrator.repository.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    return run


@app.get("/projects/{project_id}/lore")
def get_lore(project_id: str):
    return orchestrator.repository.get_lore(project_id)


@app.patch("/projects/{project_id}/lore/{lore_id}/voice")
def assign_voice(project_id: str, lore_id: str, assignment: VoiceAssignment):
    entity = orchestrator.repository.assign_voice(project_id, lore_id, assignment.voice_id)
    if not entity:
        raise HTTPException(status_code=404, detail="Lore entity not found")
    return entity


DASHBOARD_HTML = """<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>AI Content Studio</title><style>
:root{color-scheme:dark;--bg:#0e0f13;--card:#191b22;--muted:#9499a8;--accent:#a7f36b}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:#f5f6f8;font:15px system-ui}
main{max-width:1100px;margin:auto;padding:32px 20px}h1{font-size:34px;margin:0 0 8px}.muted{color:var(--muted)}
.grid{display:grid;grid-template-columns:1.1fr .9fr;gap:20px;margin-top:24px}.card{background:var(--card);border:1px solid #292c35;border-radius:16px;padding:20px}
input,textarea{width:100%;background:#101218;color:white;border:1px solid #343844;border-radius:9px;padding:11px;margin:6px 0 14px}textarea{min-height:330px;resize:vertical}
button{background:var(--accent);color:#13200b;border:0;border-radius:9px;padding:11px 18px;font-weight:700;cursor:pointer}.run{border-bottom:1px solid #30333d;padding:12px 0}.run:last-child{border:0}.tag{font-size:12px;background:#292d38;border-radius:20px;padding:4px 8px}.completed{color:var(--accent)}.failed{color:#ff7777}
progress{width:100%;accent-color:var(--accent)}a{color:var(--accent)}@media(max-width:750px){.grid{grid-template-columns:1fr}}
</style></head><body><main><h1>AI Content Studio</h1><div class="muted">Локальный конвейер: сценарий → лор → фокус-группа → голос → видео → QC → монтаж</div>
<div id="diag" class="card" style="margin-top:20px">Проверяю конфигурацию…</div><div class="grid"><section class="card"><h2>Новый выпуск</h2>
<form method="post" action="/studio/runs"><label>Проект</label><input name="project_id" value="default" required><label>Название</label><input name="title" placeholder="Глава 1" required>
<label>Исходный текст</label><textarea name="source_text" placeholder="Вставьте главу или рассказ…" required></textarea><button>Запустить агентов</button></form></section>
<section class="card"><h2>Запуски</h2><div id="runs">Загрузка…</div></section></div></main>
<script>
const stages=['ingest','storyboard','lore','focus_group','audio','video','quality','edit','complete'];
async function refresh(){let [d,r]=await Promise.all([fetch('/diagnostics').then(x=>x.json()),fetch('/runs').then(x=>x.json())]);
document.querySelector('#diag').innerHTML=`<b>Режим: ${d.mode}</b> · ${d.ready?'готов к запуску':'не заполнены ENV'}<br><span class="muted">${Object.entries(d.checks).map(([k,v])=>k+': '+(v?'✓':'—')).join(' · ')}</span>`;
document.querySelector('#runs').innerHTML=r.length?r.map(x=>{let p=(stages.indexOf(x.stage)+1)/stages.length*100;let final=x.artifacts.find(a=>a.kind==='final_video');let link=final?`<a href="/assets/${x.id}/${final.path.split(/[\\/]/).pop()}" target="_blank">Открыть результат</a>`:'';return `<div class="run"><b>${x.title}</b> <span class="tag ${x.status}">${x.status}</span><div class="muted">${x.stage} · ${x.scenes.length} сцен</div><progress max="100" value="${p}"></progress>${x.error?`<div class="failed">${x.error}</div>`:''}${link}</div>`}).join(''):'Запусков пока нет';}
refresh();setInterval(refresh,3000);
</script></body></html>"""
