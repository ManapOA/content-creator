from pathlib import Path
from types import SimpleNamespace

import pytest

from content_creator.agents import QualityAgent
from content_creator.config import Settings
from content_creator.models import Artifact, QualityResult, Scene
from content_creator.orchestrator import PipelineOrchestrator
from content_creator.season import CreateSeasonRequest, SeasonPipeline


def studio(tmp_path):
    config = Settings(_env_file=None, database_path=tmp_path / "test.db", asset_dir=tmp_path / "assets",
                      mode="mock", enable_video=True, enable_audio=True, ELEVENLABS_NARRATOR_VOICE_ID="")
    return SeasonPipeline(PipelineOrchestrator(config))


def create(app, parent=""):
    season = app.create(CreateSeasonRequest(
        title="Test", source_text="Anna: Hello!\nMax: Hi!", episode_count=1,
        animation_style="auto" if parent else "ink", library_from=parent,
    ))
    app.plan(season.id)
    return season


def test_reuse_only_related_seasons_and_unchanged_inputs(tmp_path, monkeypatch):
    app = studio(tmp_path)
    parent = create(app)
    app.preview(parent.id)
    original = {e.name: e for e in app.repository.get_lore(parent.id)}
    assert len({role.voice_id for role in original.values()}) == 3
    with pytest.raises(ValueError, match="голос"):
        app.repository.assign_voice(parent.id, original["Anna"].id, original["Max"].voice_id)

    app = studio(tmp_path)
    sequel = create(app, parent.id)
    assert sequel.animation_style == "ink"
    copied = {e.name: e for e in app.repository.get_lore(sequel.id)}
    assert copied["Max"].voice_id == original["Max"].voice_id
    assert copied["Max"].reference_assets == original["Max"].reference_assets
    assert copied["Max"].id != original["Max"].id
    app.repository.assign_voice(sequel.id, copied["Anna"].id, "different")
    assert all(e.voice_id != "different" for e in app.repository.get_lore(parent.id))

    with monkeypatch.context() as patch:
        for method in ("shot_frame", "concept_art"):
            patch.setattr(app.pipeline.media, method, lambda *a, **k: pytest.fail("unnecessary call"))
        app.preview(sequel.id)
    run = app.repository.get_run(app.get(sequel.id).episode_ids[0])
    frame = next(a for a in run.artifacts if a.kind == "shot_frame")
    assert frame.metadata["reused"] and Path(frame.path).is_file()
    changed = run.scenes[0].model_copy(update={"visual_prompt": "Different clothes"})
    assert not app.pipeline.frame(run, changed, app.pipeline.references(run, changed)).metadata.get("reused")

    independent = create(app)
    app.preview(independent.id)
    other = app.repository.get_run(app.get(independent.id).episode_ids[0])
    assert not any(a.metadata.get("reused") for a in other.artifacts if a.kind == "shot_frame")


def test_qc_compares_reference_before_clip_frames():
    def inspect(**kw):
        assert kw["vision_url"] == ["face.png", "room.png", "1.jpg", "2.jpg", "3.jpg"]
        assert kw["payload"]["reference_order"] == ["character: Anna", "location: Room"]
        return QualityResult(accepted=False, issues=[{"code":"identity", "message":"Face changed"}])

    agent = QualityAgent(SimpleNamespace(structured=inspect))
    scene = Scene(ordinal=1, title="Test", narration="", visual_prompt="Test")
    clip = Artifact(kind="video_clip", path="test", metadata={"preview_paths":["1.jpg","2.jpg","3.jpg"]})
    issues = agent.inspect(scene, clip, [("character: Anna","face.png"), ("location: Room","room.png")])
    assert issues[0].code == "identity"


@pytest.mark.parametrize("action", ["preview", "render"])
def test_missing_catalog_keeps_manual_cast_available(tmp_path, monkeypatch, action):
    app = studio(tmp_path)
    monkeypatch.setattr("content_creator.casting.catalog", lambda _: [])
    season = create(app)
    with pytest.raises(ValueError, match="ElevenLabs"):
        getattr(app, action)(season.id)
    saved = app.get(season.id)
    assert saved.status == "planned" and saved.cast_warning
    roles = app.repository.get_lore(season.id)
    narrator = next(role for role in roles if role.kind == "narrator")
    app.repository.assign_voice(season.id, narrator.id, "manual")
