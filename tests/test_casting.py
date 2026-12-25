from types import SimpleNamespace

import pytest

from content_creator import casting
from content_creator.agents import AudioAgent
from content_creator.config import Settings
from content_creator.models import DialogueLine, LoreEntity, Scene
from content_creator.orchestrator import PipelineOrchestrator
from content_creator.providers import LiveMediaProvider, MockMediaProvider
from content_creator.season import CreateSeasonRequest, SeasonPipeline, Translation
from content_creator.storage import Repository
from content_creator.usage import summary


def settings(tmp_path, **kwargs):
    return Settings(_env_file=None, database_path=tmp_path / "test.db", asset_dir=tmp_path / "assets",
                    **kwargs)


def test_cast_distinct_persistent_and_manual(tmp_path, monkeypatch):
    config = settings(tmp_path, mode="mock", ELEVENLABS_NARRATOR_VOICE_ID="")
    repo = Repository(config.database_path)
    monkeypatch.setattr(casting, "catalog", lambda _: [
        {"voice_id": "male", "labels": {"gender": "male", "age": "young"}},
        {"voice_id": "female", "labels": {"gender": "female", "age": "young"}},
        {"voice_id": "author", "labels": {"tone": "neutral", "use_case": "narration"}},
    ])
    for name, profile in [("Anna", "female young"), ("Max", "male young")]:
        repo.upsert_lore(LoreEntity(project_id="book", name=name, kind="character",
                                    description=name, visual_anchor=name, voice_description=profile))
    assert casting.cast(repo, config, "book", ["Anna", "Max", "Anna"], "en") == "author"
    roles = {e.name: e for e in repo.get_lore("book")}
    assert roles["Anna"].voice_id == "female"
    assert roles["Max"].voice_id == "male"
    repo.assign_voice("book", roles["Max"].id, "override")
    monkeypatch.setattr(casting, "catalog", lambda _: pytest.fail("already cast"))
    scene = Scene(title="Test", narration="Morning.", ordinal=1, visual_prompt="morning",
                  dialogue=[DialogueLine(character="Max", text="Hello!")])
    audio = AudioAgent(Repository(config.database_path), MockMediaProvider(config))
    recordings = list(audio.generate("second", "book", [scene]))
    assert [a.metadata["voice_id"] for a in recordings] == ["author", "override"]


def test_narrator_only_and_insufficient_voices(tmp_path, monkeypatch):
    config = settings(tmp_path, mode="mock", ELEVENLABS_NARRATOR_VOICE_ID="")
    repo = Repository(config.database_path)
    monkeypatch.setattr(casting, "catalog", lambda _: [{"voice_id": "neutral"}])
    assert casting.cast(repo, config, "book", [], "ru") == "neutral"
    with pytest.raises(ValueError, match="Озвучка"):
        casting.cast(repo, config, "book", ["Anna"], "ru")


def test_translation_resume_and_original(tmp_path):
    config = settings(tmp_path, mode="mock", enable_audio=False)
    app = SeasonPipeline(PipelineOrchestrator(config))
    request = CreateSeasonRequest(title="Test", source_text="Привет.\n---\nПока.", episode_count=2,
                                  language="en")
    season = app.create(request)
    calls = []

    def translate(**kwargs):
        assert kwargs["output_type"] is Translation
        text = kwargs["payload"]["excerpt"]
        calls.append(text)
        if len(calls) == 2:
            raise TimeoutError()
        return Translation(text="Hello." if text == "Привет." else "Bye.")

    app.pipeline.archivist.ai = SimpleNamespace(structured=translate)
    with pytest.raises(TimeoutError):
        app.translate(season, ["Привет.", "Пока."])
    saved = app.get(season.id)
    assert saved.source_text == request.source_text
    assert app.translate(saved, ["Привет.", "Пока."]) == ["Hello.", "Bye."]
    assert calls == ["Привет.", "Пока.", "Пока."]


@pytest.mark.parametrize("lang,model", [("kk", "eleven_v3"), ("en", "eleven_multilingual_v2")])
def test_language_speech_payload(tmp_path, monkeypatch, lang, model):
    config = settings(tmp_path, mode="live", enable_video=False, OPENAI_API_KEY="test",
                      ELEVENLABS_API_KEY="test", ELEVENLABS_NARRATOR_VOICE_ID="")
    config.validate_live()
    requests = []

    def post(url, **kwargs):
        requests.append(kwargs["json"])
        return SimpleNamespace(raise_for_status=lambda: None, content=b"mock", headers={})

    monkeypatch.setattr("content_creator.providers.httpx.post", post)
    scene = Scene(ordinal=1, title="Test", narration="Hello", visual_prompt="Test")
    LiveMediaProvider(config).speech("run", scene, "Author", scene.narration, "voice", lang)
    assert requests[0]["model_id"] == model
    assert requests[0].get("language_code") == ("kk" if lang == "kk" else None)
    assert summary(config, 1)["models"][0]["model"] == model


def test_live_plan_uses_translation_for_story_and_cast(tmp_path, monkeypatch):
    from content_creator.agents import EpisodeFocusReview
    from content_creator.ai import OpenAIRoleEngine
    from content_creator.models import LoreResult, StoryboardResult
    from content_creator.season import SeasonOutline

    config = settings(tmp_path, mode="live", enable_audio=True, enable_video=True,
                      OPENAI_API_KEY="test", ELEVENLABS_API_KEY="test", FAL_KEY="test",
                      ELEVENLABS_NARRATOR_VOICE_ID="")
    app = SeasonPipeline(PipelineOrchestrator(config))
    request = CreateSeasonRequest(title="Поезд", source_text="Я вернулась.", episode_count=1,
                                  language="en")

    def respond(self, *, output_type, payload, **kwargs):
        if output_type is Translation:
            return Translation(text="I came back.")
        if output_type is SeasonOutline:
            assert payload["episode_sources"] == ["I came back."]
            return SeasonOutline(bible="Home", episodes=[
                {"title": "Return", "purpose": "Homecoming", "closing_state": "At home"}])
        if output_type is StoryboardResult:
            assert payload["source_text"] == "I came back."
            return StoryboardResult(scenes=[Scene(ordinal=1, title="Home", visual_prompt="House",
                                                   narration="I came back.", end_frame="At home")])
        if output_type is EpisodeFocusReview:
            return EpisodeFocusReview(score=9, verdict="OK", revised_scenes=[], closing_state_preserved=True)
        assert output_type is LoreResult
        return LoreResult(entities=[])

    monkeypatch.setattr(OpenAIRoleEngine, "structured", respond)
    monkeypatch.setattr(casting, "catalog", lambda _: [{"voice_id": "n", "description": "neutral"}])
    result = app.plan(app.create(request).id)
    assert result.source_text == request.source_text
    assert result.planned_sources == ["I came back."]
    assert not result.translation_progress
    assert app.repository.get_run(result.episode_ids[0]).language == "en"
    assert app.repository.get_lore(result.id)[0].voice_id == "n"


def test_language_menu_matches_validation():
    from typing import get_args

    assert set(get_args(casting.Language)) == set(casting.LANGUAGES)
