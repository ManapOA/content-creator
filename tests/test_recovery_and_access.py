from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from content_creator import api
from content_creator.config import Settings
from content_creator.models import FalClipAttempt, PipelineRun
from content_creator.providers import LiveMediaProvider
from content_creator.storage import Repository


def test_remote_access_requires_credentials(monkeypatch):
    monkeypatch.setattr(api, "settings", Settings(studio_password="private-test-password-123"))
    client = TestClient(api.app, base_url="https://studio.example")
    assert client.get("/studio/state").status_code == 401
    client.auth = ("operator", "private-test-password-123")
    assert client.get("/studio/state").status_code == 200
    response = client.post("/seasons", headers={"Origin": "https://other.example"})
    assert response.status_code == 403


def test_fal_resume_polls_existing_job_after_restart(tmp_path: Path, monkeypatch):
    settings = Settings(image_provider="fal", video_provider="fal")
    provider = LiveMediaProvider(settings)
    repository = Repository(tmp_path / "jobs.db")
    attempt = FalClipAttempt(scene_id="shot", attempt=1, manual=False,
                             seconds=5, resolution="768P", visual_prompt="Test")
    run = PipelineRun(project_id="project", title="Pilot", source_text="Story",
                      generated_seconds=5, fal_clip_attempts=[attempt])
    sent = []
    client = httpx.Client

    def transport(request):
        sent.append(request.method)
        if request.method == "POST":
            return httpx.Response(200, json={"request_id": "job",
                "status_url": "https://queue.fal.run/status",
                "response_url": "https://queue.fal.run/result"})
        if sent == ["POST", "GET"]:
            raise httpx.ReadTimeout("offline")
        if request.url.path == "/status":
            return httpx.Response(200, json={"status": "COMPLETED"})
        return httpx.Response(200, json={"video": {"url": "https://example.test/video.mp4"}})

    monkeypatch.setattr(httpx, "Client", lambda **kwargs: client(
        transport=httpx.MockTransport(transport), **kwargs,
    ))
    with pytest.raises(httpx.ReadTimeout):
        provider.fal_video("Test", "image", None, attempt=attempt,
                           checkpoint=lambda: repository.save_run(run))
    recovered = repository.get_run(run.id)
    assert recovered.generated_seconds == 5
    resumed = recovered.fal_clip_attempts[0]
    assert resumed.queue_job.request_id == "job"
    provider.fal_video("Test", None, None, attempt=resumed,
                       checkpoint=lambda: repository.save_run(recovered))
    assert sent == ["POST", "GET", "GET", "GET"]

