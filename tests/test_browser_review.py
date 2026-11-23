from pathlib import Path

from fastapi.testclient import TestClient

from content_creator import api
from content_creator.config import Settings
from content_creator.montage import ffmpeg
from content_creator.orchestrator import PipelineOrchestrator
from content_creator.season import SeasonPipeline


def test_browser_review_regenerate_and_explicit_download(tmp_path: Path, monkeypatch) -> None:
    settings = Settings(mode="mock", database_path=tmp_path / "review.db",
                        asset_dir=tmp_path / "assets", max_manual_video_seconds=5)
    pipeline = PipelineOrchestrator(settings)
    monkeypatch.setattr(api, "settings", settings)
    monkeypatch.setattr(api, "orchestrator", pipeline)
    monkeypatch.setattr(api, "seasons", SeasonPipeline(pipeline))
    client = TestClient(api.app, base_url="http://127.0.0.1")

    season = client.post("/seasons", json={
        "title": "Review", "episode_count": 1, "source_text": "Alice: Open the door.",
    }).json()
    api.executor.submit(lambda: None).result(timeout=10)
    sid = season["id"]
    base = f"/seasons/{sid}"
    run_id = client.get(base).json()["episode_ids"][0]

    assert client.post(base + "/render").status_code == 202
    api.executor.submit(lambda: None).result(timeout=10)
    run = pipeline.repository.get_run(run_id)
    shot_id = run.scenes[0].id
    episode = f"{base}/episodes/{run_id}"
    download = episode + "/download"
    assert client.get(download).status_code == 409

    regeneration = episode + f"/shots/{shot_id}/regenerate"
    assert client.post(regeneration, json={"note": "Use a slow pan."}).status_code == 202
    api.executor.submit(lambda: None).result(timeout=10)
    run = pipeline.repository.get_run(run_id)
    assert run.manual_video_seconds == 5
    assert run.media_phase is None and run.error is None
    shots = [a for a in run.artifacts if a.kind == "video_clip"]
    assert [a.metadata["qc"] for a in shots] == ["accepted", "candidate"]
    assert client.post(episode + "/approve").status_code == 409
    assert client.post(episode + f"/shots/{shot_id}/takes/2/select").status_code == 202
    api.executor.submit(lambda: None).result(timeout=10)
    run = pipeline.repository.get_run(run_id)
    assert [a.metadata["qc"] for a in run.artifacts if a.kind == "video_clip"] == [
        "replaced", "accepted",
    ]
    assert "Use a slow pan." in shots[1].metadata["prompt"]
    assert client.post(regeneration, json={}).status_code == 409

    final = next(a for a in run.artifacts if a.kind == "final_video")
    video = Path(final.path).with_suffix(".mp4")
    ffmpeg(settings.resolved_ffmpeg(), "-f", "lavfi", "-i", "color=blue:s=64x64:d=1",
           "-c:v", "libx264", str(video))
    final.path = str(video)
    pipeline.repository.save_run(run)
    stream = client.get(f"/assets/{run_id}/{video.name}", headers={"Range": "bytes=0-31"})
    assert stream.status_code == 206
    assert stream.headers["content-disposition"].startswith("inline")
    assert stream.content == video.read_bytes()[:32]
    assert client.get(download).status_code == 409

    assert client.post(episode + "/approve").json()["approved"]
    response = client.get(download)
    assert response.status_code == 200
    assert response.headers["content-disposition"] == 'attachment; filename="episode-01.mp4"'
    assert response.content == video.read_bytes()

