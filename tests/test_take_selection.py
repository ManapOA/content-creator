from pathlib import Path

import pytest

from content_creator.config import Settings
from content_creator.models import PipelineRun
from content_creator.orchestrator import PipelineOrchestrator
from content_creator.season import CreateSeasonRequest, SeasonPipeline


def setup_review(tmp_path: Path, count: int = 1):
    settings = Settings(
        mode="mock", database_path=tmp_path / "review.db",
        asset_dir=tmp_path / "assets", max_manual_video_seconds=15,
    )
    pipeline = PipelineOrchestrator(settings)
    seasons = SeasonPipeline(pipeline)
    season = seasons.create(CreateSeasonRequest(
        title="Review test", episode_count=count,
        source_text="Alice: Open the door.\n\nAlice: Close the window.",
    ))
    return seasons, seasons.plan(season.id)


def current_output(run: PipelineRun) -> str:
    return next(artifact.path for artifact in run.artifacts if artifact.kind == "final_video")


def take_statuses(run: PipelineRun, shot_id: str) -> dict[int, str]:
    return {
        artifact.metadata["attempt"]: artifact.metadata["qc"]
        for artifact in run.artifacts
        if artifact.kind == "video_clip" and artifact.scene_id == shot_id
    }


def test_select_take_keeps_previous_export_on_failure(tmp_path: Path, monkeypatch) -> None:
    seasons, season = setup_review(tmp_path)
    run_id = season.episode_ids[0]
    seasons.render(season.id)
    original = seasons.reviewable_episode(season.id, run_id)
    shot_id = original.scenes[0].id
    candidate = seasons.regenerate(season.id, run_id, shot_id, "Slow pan")
    assert take_statuses(candidate, shot_id) == {1: "accepted", 2: "candidate"}
    assert current_output(candidate) == current_output(original)
    with pytest.raises(ValueError, match="Выберите дубль"):
        seasons.approve(season.id, run_id)

    def fail_render(*args, **kwargs):
        raise RuntimeError("Failed montage")

    with monkeypatch.context() as mock:
        mock.setattr(seasons.pipeline.editor, "render", fail_render)
        with pytest.raises(RuntimeError, match="Failed montage"):
            seasons.select_take(season.id, run_id, shot_id, 2)
    failed = seasons.reviewable_episode(season.id, run_id)
    assert current_output(failed) == current_output(original)
    assert take_statuses(failed, shot_id) == {1: "accepted", 2: "candidate"}

    selected = seasons.select_take(season.id, run_id, shot_id, 2)
    assert current_output(selected) != current_output(original)
    assert Path(current_output(original)).is_file()
    assert take_statuses(selected, shot_id) == {1: "replaced", 2: "accepted"}

    restored = seasons.select_take(season.id, run_id, shot_id, 1)
    assert current_output(restored) != current_output(selected)
    assert take_statuses(restored, shot_id) == {1: "accepted", 2: "replaced"}


def test_ready_episode_review_survives_later_failure(tmp_path: Path, monkeypatch) -> None:
    seasons, season = setup_review(tmp_path, count=2)
    first, second = season.episode_ids
    execute = seasons.pipeline.execute

    def fail_second(run_id):
        if run_id == second:
            raise RuntimeError("Episode two failed")
        return execute(run_id)

    monkeypatch.setattr(seasons.pipeline, "execute", fail_second)
    with pytest.raises(RuntimeError, match="Episode two failed"):
        seasons.render(season.id)
    assert seasons.get(season.id).status == "render_failed"
    with pytest.raises(ValueError, match="ещё не собран"):
        seasons.reviewable_episode(season.id, second)

    before = seasons.reviewable_episode(season.id, first)
    shot_id = before.scenes[0].id
    seasons.regenerate(season.id, first, shot_id, "")
    kept = seasons.discard_take(season.id, first, shot_id, 2)
    assert current_output(kept) == current_output(before)
    assert take_statuses(kept, shot_id) == {1: "accepted", 2: "replaced"}
    assert seasons.approve(season.id, first).approved
