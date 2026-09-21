from pathlib import Path

from content_creator.config import Settings
from content_creator.models import RunStatus, Stage
from content_creator.orchestrator import PipelineOrchestrator


def test_end_to_end_pipeline(tmp_path: Path) -> None:
    settings = Settings(
        database_path=tmp_path / "test.db",
        asset_dir=tmp_path / "assets",
        mode="mock",
    )
    pipeline = PipelineOrchestrator(settings)
    source = """Сыпыргайша: Мы должны войти до рассвета.
Чжан Е: Тогда идём сейчас.

Они открыли дверь в тёмную комнату. За окном начиналась гроза."""
    run = pipeline.create_run("novel-1", "Пилот", source)
    result = pipeline.execute(run.id)

    assert result.status == RunStatus.COMPLETED
    assert result.stage == Stage.COMPLETE
    assert len(result.scenes) == 2
    assert any(a.kind == "final_video" for a in result.artifacts)
    assert {x.name for x in pipeline.repository.get_lore("novel-1")} == {"Сыпыргайша", "Чжан Е"}


def test_completed_run_is_idempotent(tmp_path: Path) -> None:
    settings = Settings(database_path=tmp_path / "test.db", asset_dir=tmp_path / "assets")
    pipeline = PipelineOrchestrator(settings)
    run = pipeline.create_run("p", "t", "Один короткий абзац.")
    first = pipeline.execute(run.id)
    second = pipeline.execute(run.id)
    assert first.model_dump() == second.model_dump()
