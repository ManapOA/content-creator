from pathlib import Path

import pytest

from content_creator.config import Settings
from content_creator.models import Artifact, Scene
from content_creator.montage import ffmpeg, render_episode
from content_creator.orchestrator import PipelineOrchestrator
from content_creator.season import CreateSeasonRequest, SeasonPipeline


def test_season_plan_preview_and_resume(tmp_path: Path) -> None:
    settings = Settings(mode="mock", database_path=tmp_path / "studio.db",
                        asset_dir=tmp_path / "assets", max_qc_retries=0)
    pipeline = PipelineOrchestrator(settings)
    seasons = SeasonPipeline(pipeline)
    season = seasons.create(CreateSeasonRequest(
        title="Test season", episode_count=3,
        source_text="Alice: First scene.\n\nAlice: Second scene.\n\nAlice: Third scene.",
    ))
    planned = seasons.plan(season.id)
    assert len(planned.episode_ids) == 3
    with pytest.raises(ValueError, match="through its season"):
        pipeline.execute(planned.episode_ids[0])
    assert not list(settings.asset_dir.iterdir())
    assert seasons.preview(season.id).status == "preview_ready"
    assert all(
        not any(a.kind == "video_clip" for a in pipeline.repository.get_run(run_id).artifacts)
        for run_id in planned.episode_ids
    )

    restarted = SeasonPipeline(PipelineOrchestrator(settings))
    result = restarted.render(season.id)
    assert result.status == "completed"
    for run_id in result.episode_ids:
        run = restarted.repository.get_run(run_id)
        assert sum(a.kind == "animatic" for a in run.artifacts) == 1
        assert sum(a.kind == "final_video" for a in run.artifacts) == 1
    assert len(restarted.repository.get_lore(season.id)) == 1
    assert restarted.render(season.id) == result


def test_ffmpeg_episode_retains_video_and_aligns_subtitles(tmp_path: Path) -> None:
    binary = Settings().resolved_ffmpeg()
    assert binary
    scenes = [Scene(ordinal=i, title=str(i), narration="", visual_prompt="Test") for i in (1, 2)]
    clips = []
    for index, scene in enumerate(scenes):
        video = tmp_path / f"test_{index}.mp4"
        ffmpeg(binary, "-f", "lavfi", "-i", "color=red:s=64x64:r=24:d=1",
               "-c:v", "libx264", str(video))
        clips.append(Artifact(kind="video_clip", path=str(video), scene_id=scene.id,
                              metadata={"qc": "accepted"}))
    voice = tmp_path / "speech.wav"
    ffmpeg(binary, "-f", "lavfi", "-i", "sine=frequency=440:duration=0.25", str(voice))
    result = render_episode(binary, tmp_path, scenes, [
        *clips, Artifact(kind="dialogue_audio", path=str(voice), scene_id=scenes[1].id,
                         metadata={"text": "Second shot", "character": "Alice"}),
    ], "64:64", 1)
    assert Path(result.path).is_file()
    assert result.metadata["duration_seconds"] == 2
    assert "00:00:01,000 --> 00:00:01,250" in (tmp_path / "subtitles.srt").read_text()

