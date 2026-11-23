from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from content_creator.cli import app
from content_creator.config import Settings
from content_creator.models import FalClipAttempt
from content_creator.orchestrator import PipelineOrchestrator
from content_creator.providers import LiveMediaProvider
from content_creator.season import CreateSeasonRequest, EditShotRequest, SeasonPipeline


def test_cli_run_without_video(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("CC_MODE", "mock")
    monkeypatch.setenv("CC_ENABLE_VIDEO", "false")
    monkeypatch.setenv("CC_DATABASE_PATH", str(tmp_path / "store.db"))
    monkeypatch.setenv("CC_ASSET_DIR", str(tmp_path / "assets"))
    source = tmp_path / "story.txt"
    source.write_text("A short story.")
    result = CliRunner().invoke(app, ["run", str(source)])
    assert result.exit_code == 0, result.output
    assert "Completed:" in result.output


def test_operator_edit_and_recover(tmp_path: Path):
    pipeline = PipelineOrchestrator(Settings(
        mode="mock", database_path=tmp_path / "store.db", asset_dir=tmp_path / "assets",
    ))
    seasons = SeasonPipeline(pipeline)
    season = seasons.create(CreateSeasonRequest(
        title="Pilot", episode_count=2, source_text="Alice: Hello.\n---\nAlice: Farewell.",
    ))
    season = seasons.plan(season.id)
    assert season.planned_sources == ["Alice: Hello.", "Alice: Farewell."]
    run = pipeline.repository.get_run(season.episode_ids[0])
    shot = run.scenes[0]
    run = seasons.edit_shot(season.id, run.id, shot.id, EditShotRequest(
        narration="", visual_prompt="A wide shot", end_frame="Fade",
        dialogue_text="Alice: Good evening.",
    ))
    assert run.scenes[0].dialogue[0].text == "Good evening."
    run.fal_clip_attempts.append(FalClipAttempt(
        scene_id=shot.id, attempt=1, manual=False, seconds=5, state="submitting",
        resolution="768P", visual_prompt="A wide shot",
    ))
    pipeline.repository.save_run(run)
    job = pipeline.uncertain_fal_jobs(run)[0]
    pipeline.reconcile_fal(run, job["id"], "provider-job")
    saved = pipeline.repository.get_run(run.id).fal_clip_attempts[0]
    assert saved.state == "submitted" and saved.queue_job.request_id == "provider-job"
    assert not pipeline.uncertain_fal_jobs(run)


def test_image_checkpoint_resumes_existing_request(tmp_path: Path, monkeypatch):
    settings = Settings(image_provider="fal", video_provider="fal", asset_dir=tmp_path)
    provider = LiveMediaProvider(settings)
    methods = []
    original_client = httpx.Client

    def response(request):
        methods.append(request.method)
        if request.method == "POST":
            return httpx.Response(200, json={
                "request_id": "image", "status_url": "https://queue.fal.run/status",
                "response_url": "https://queue.fal.run/result",
            })
        if len(methods) == 2:
            raise httpx.ReadTimeout("offline")
        if request.url.path == "/status":
            return httpx.Response(200, json={"status": "COMPLETED"})
        return httpx.Response(200, json={"images": [{"url": "https://example.test/frame.png"}]})

    monkeypatch.setattr(httpx, "Client", lambda **kwargs: original_client(
        transport=httpx.MockTransport(response), **kwargs,
    ))
    with pytest.raises(httpx.ReadTimeout):
        provider.tracked_image("run", "frame", "Storyboard", [])
    reopened = LiveMediaProvider(settings)
    assert reopened.tracked_image("run", "frame", "Storyboard", []) == (
        "https://example.test/frame.png", "image",
    )
    assert methods == ["POST", "GET", "GET", "GET"]
