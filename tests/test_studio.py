import json
import subprocess
import sys
from pathlib import Path

import pytest

from content_creator.config import Settings
from content_creator.orchestrator import PipelineOrchestrator
from content_creator.season import CreateSeasonRequest, SeasonPipeline


def studio(root, **options):
    settings = Settings(_env_file=None, database_path=root / "studio.db", asset_dir=root / "assets",
                        mode="mock", enable_video=True, **options)
    return SeasonPipeline(PipelineOrchestrator(settings))


def plan(app, **options):
    request = CreateSeasonRequest(title="Test", source_text="Alice walked home.",
                                  episode_count=1, **options)
    return app.plan(app.create(request).id)


def test_episode_batch_preserves_order_and_skips_missing(tmp_path):
    pipeline = studio(tmp_path).pipeline
    ids = [pipeline.create_run("season", str(i), "Text").id for i in range(12)]
    repo = pipeline.repository
    assert repo.episode_runs([]) == []
    runs = repo.episode_runs([*reversed(ids), "missing"])
    assert [run.id for run in runs] == ids[::-1]


def test_example_settings_match_defaults(monkeypatch):
    from dotenv import dotenv_values

    path = Path(__file__).resolve().parents[1] / ".env.example"
    names = set()
    for name, field in Settings.model_fields.items():
        alias = field.validation_alias
        if alias is None:
            keys = ["CC_" + name.upper()]
        else:
            keys = [alias] if isinstance(alias, str) else alias.choices
        for key in keys:
            monkeypatch.delenv(key, raising=False)
        if name != "container_admin":  # Set only by compose.yaml.
            names.add(keys[0])
    assert set(dotenv_values(path)) == names
    assert Settings(_env_file=path) == Settings(_env_file=None)


def test_resume_with_audio(tmp_path):
    app = studio(tmp_path, enable_audio=False)
    season = plan(app)
    app.preview(season.id)
    resumed = studio(tmp_path, enable_audio=True)
    resumed.render(season.id)
    run = resumed.approve(season.id, season.episode_ids[0])
    assert len([a for a in run.artifacts if a.kind == "dialogue_audio"]) == 1


@pytest.mark.parametrize("size", [
    "720:1280", "1080:1920", "1280:720", "1920:1080", "720:720", "1080:1080",
])
def test_montage_keeps_original_duration(tmp_path, size):
    from content_creator.admin_settings import AdminSettings

    path = tmp_path / ".env"
    store = AdminSettings(path)
    settings = Settings(_env_file=path, mode="mock")
    revision = store.snapshot(settings)["revision"]
    store.save(settings, revision, {"CC_VIDEO_RATIO": size})
    saved = Settings(_env_file=path)
    assert saved.video_ratio == size
    assert saved.fal_resolution == settings.fal_resolution

    from content_creator.models import Artifact, Scene
    from content_creator.montage import ffmpeg, render_episode

    binary = Settings(_env_file=None).resolved_ffmpeg()
    scene = Scene(ordinal=1, title="Shot", narration="", visual_prompt="Sky")
    path = tmp_path / "old.mp4"
    ffmpeg(binary, "-f", "lavfi", "-i", "color=c=blue:s=64x64:r=24:d=2", str(path))
    clip = Artifact(kind="video_clip", path=str(path), scene_id=scene.id,
                    metadata={"qc": "accepted"})
    output = render_episode(binary, tmp_path, [scene], [clip], saved.video_ratio, 1)
    assert output.metadata["duration_seconds"] == 2
    probe = subprocess.run(
        [binary, "-xerror", "-i", output.path, "-f", "null", "-"],
        check=True, capture_output=True, encoding="utf-8", errors="replace",
    )
    assert size.replace(":", "x") in probe.stderr


def test_style_survives_restart_and_retake(tmp_path):
    app = studio(tmp_path)
    season = plan(app, animation_style="watercolor")
    app = studio(tmp_path)
    assert app.get(season.id).animation_style == "watercolor"
    app.preview(season.id)
    app.render(season.id)
    run = app.reviewable_episode(season.id, season.episode_ids[0])
    run = app.regenerate(season.id, run.id, run.scenes[0].id, "Sunset")
    prompts = [json.loads(Path(a.path).read_text(encoding="utf-8"))["prompt"]
               for a in run.artifacts if a.kind in {"shot_frame", "video_clip", "concept_art"}]
    assert len(prompts) >= 3
    assert all("watercolor" in prompt for prompt in prompts)


def test_second_process_cannot_open_busy_studio(tmp_path):
    from content_creator.storage import studio_lock

    database = tmp_path / "shared.db"
    command = [sys.executable, "-c", """
import sys
from pathlib import Path
from content_creator.storage import studio_lock
try:
    with studio_lock(Path(sys.argv[1])):
        pass
except RuntimeError:
    sys.exit(3)
""", str(database)]
    with studio_lock(database):
        assert subprocess.run(command, check=False).returncode == 3
    assert subprocess.run(command, check=False).returncode == 0


def test_manual_budget_survives_restart(tmp_path):
    app = studio(tmp_path, max_manual_video_seconds=5, video_clip_seconds=5)
    season = plan(app)
    app.render(season.id)
    run = app.reviewable_episode(season.id, season.episode_ids[0])
    shot = run.scenes[0].id
    app.regenerate(season.id, run.id, shot, "Rain")
    resumed = studio(tmp_path, max_manual_video_seconds=5, video_clip_seconds=5)
    with pytest.raises(ValueError, match="Лимит"):
        resumed.regenerate(season.id, run.id, shot, "Snow")


def test_monthly_budget(tmp_path):
    from content_creator.usage import UsageLimitError, check_budget, record_speech

    settings = studio(tmp_path, monthly_budget_kzt=40, usd_kzt=500).pipeline.settings
    check_budget(settings)
    record_speech(settings, 1000)
    with pytest.raises(UsageLimitError):
        check_budget(settings)


def test_http_styles_and_container_admin(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CC_MODE", "mock")
    monkeypatch.setenv("CC_DATABASE_PATH", str(tmp_path / "api.db"))
    monkeypatch.setenv("CC_ASSET_DIR", str(tmp_path / "assets"))
    monkeypatch.setenv("CC_CONTAINER_ADMIN", "true")
    monkeypatch.setenv("CC_STUDIO_PASSWORD", "local-test-password")
    from content_creator.api import app, settings

    with TestClient(app, base_url="http://localhost:8000", client=("172.18.0.1", 5000)) as c:
        assert c.get("/admin").status_code == 401
        c.auth = ("operator", "local-test-password")
        admin = c.get("/admin")
        assert admin.status_code == 200
        assert "font-src 'self'" in admin.headers["content-security-policy"]
        for asset in ("theme.css", "studio.css", "forecast.js", "frames.svg", "oswald-cyrillic-700-normal.woff2",
                      "manrope-cyrillic-500-normal.woff2"):
            assert c.get("/ui/" + asset).status_code == 200
        assert c.get("/admin/api/forecast").status_code == 403
        headers = {"X-Studio-Admin": "1"}
        forecast = c.get("/admin/api/forecast", headers=headers).json()
        assert forecast["settings"]["mode"] == "mock"
        assert not any("key" in key or "password" in key for key in forecast["settings"])
        assert forecast["spent"] == 0
        from content_creator.usage import record_video
        record_video(settings, "test-clip", 5, "768P")
        updated = c.get("/admin/api/forecast", headers=headers).json()
        assert updated["spent"] == 5 * forecast["rates"]["768p"]
        assert c.get("/admin", headers={"Forwarded": "for=localhost"}).status_code == 403
        page = c.get("/studio/seasons").text
        assert page.split('name="animation_style">')[1].split("</select>")[0].count("<option ") == 13
        assert '<option value="kk">Казахский</option>' in page
        data = {"title": "Season", "source_text": "Sunrise.", "episode_count": 1}
        assert c.post("/seasons", json={**data, "animation_style": "unknown"}).status_code == 422
        assert c.post("/seasons", json=data).json()["animation_style"] == "auto"
        monkeypatch.setattr(settings, "container_admin", False)
        assert c.get("/admin").status_code == 403
