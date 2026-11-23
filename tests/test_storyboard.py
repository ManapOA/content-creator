import pytest

from content_creator.agents import ArchivistAgent, FocusGroupAgent
from content_creator.models import DialogueLine, Scene


class ScriptedRoleEngine:
    def __init__(self, *results):
        self.results = iter(results)
        self.calls = []

    def structured(self, **kwargs):
        self.calls.append(kwargs)
        return kwargs["output_type"].model_validate(next(self.results))


def shot(title: str, *, ending: str = "") -> Scene:
    return Scene(
        id="provider-shot-id",
        ordinal=99,
        title=title,
        narration="The pilot seals the hatch.",
        visual_prompt="A pilot pulling the hatch lever",
        duration_seconds=5,
        continuity="Red scarf on the pilot",
        end_frame=ending,
        dialogue=[DialogueLine(character="Pilot", text="We're safe.")],
        sound_prompt="Low engine hum",
    )


def test_excess_shots_are_replanned_with_closing_state() -> None:
    closing = "The hatch is closed and the pilot is safe."
    end = "Red scarf visible as the pilot faces the sealed hatch."
    engine = ScriptedRoleEngine(
        {"scenes": [shot("Opening"), shot("Action"), shot("Ending", ending=end)]},
        {"scenes": [shot("Opening and action"), shot("Ending", ending=end)]},
    )
    storyboard = ArchivistAgent(ai=engine, max_scenes=12).create_storyboard(
        "The pilot crosses the ship and closes the hatch.",
        {"maximum_scenes": 2, "opening_state": "The hatch is open.", "closing_state": closing},
    )

    assert [scene.title for scene in storyboard] == ["Opening and action", "Ending"]
    assert [scene.ordinal for scene in storyboard] == [1, 2]
    assert len({scene.id for scene in storyboard}) == 2
    assert all(scene.id.startswith("scene_") for scene in storyboard)
    assert storyboard[-1].end_frame == end
    assert len(engine.calls) == 2
    repair = engine.calls[1]
    assert repair["payload"]["closing_state"] == closing
    assert repair["payload"]["opening_state"] == "The hatch is open."
    assert "maximum of 2" in repair["payload"]["validation_error"]


def test_invalid_storyboard_fails_after_one_correction() -> None:
    engine = ScriptedRoleEngine(
        {"scenes": []},
        {"scenes": [shot("No ending")]},
    )
    with pytest.raises(ValueError, match="after one correction.*closing state"):
        ArchivistAgent(ai=engine).create_storyboard(
            "The hatch is closed.",
            {"closing_state": "Hatch closed", "maximum_scenes": 1},
        )
    assert len(engine.calls) == 2


def test_focus_review_only_changes_episode_presentation() -> None:
    original = shot("Ending", ending="The hatch is closed.")
    attempt = original.model_copy(update={
        "end_frame": "The hatch stays open.",
        "continuity": "Blue scarf",
        "dialogue": [],
        "visual_prompt": "An unrelated scene",
        "sound_prompt": "Quiet engine hum",
    })
    engine = ScriptedRoleEngine({
        "score": 8,
        "verdict": "Tighten the sound bed.",
        "revised_scenes": [attempt],
        "closing_state_preserved": True,
    })
    revised = FocusGroupAgent(ai=engine).review_and_rewrite(
        [original], {"closing_state": "The hatch is closed."},
    )

    assert revised == [original.model_copy(update={"sound_prompt": "Quiet engine hum"})]
    assert original.sound_prompt == "Low engine hum"


def test_focus_review_can_flag_a_closing_state_mismatch() -> None:
    engine = ScriptedRoleEngine({
        "score": 3,
        "verdict": "The hatch remains open.",
        "revised_scenes": [],
        "closing_state_preserved": False,
    })
    with pytest.raises(ValueError, match="closing-state mismatch"):
        FocusGroupAgent(ai=engine).review_and_rewrite(
            [shot("Ending", ending="The hatch stays open.")],
            {"closing_state": "The hatch is closed."},
        )


def test_mock_preserves_all_text_when_grouping_shots() -> None:
    text = "Alice: We should go.\n\nShe checks the corridor.\n\nShe comes back with the key."
    storyboard = ArchivistAgent(max_scenes=2).create_storyboard(text)

    assert len(storyboard) == 2
    assert "\n\n".join(scene.narration for scene in storyboard) == text
