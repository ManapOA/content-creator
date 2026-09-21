from pathlib import Path
from typing import Annotated

import typer

from .config import Settings
from .orchestrator import PipelineOrchestrator

app = typer.Typer(help="Long-form story to video agent pipeline")


@app.command()
def doctor() -> None:
    """Check API keys, FFmpeg and the selected operating mode."""
    status = Settings().diagnostics()
    typer.echo(f"Mode: {status['mode']}")
    for name, ok in status["checks"].items():
        label = "OK" if ok else ("MISSING" if status["mode"] == "live" else "OPTIONAL")
        typer.echo(f"{label:8} {name}")
    if not status["ready"]:
        raise typer.Exit(1)


@app.command()
def run(
    source: Annotated[Path, typer.Argument(exists=True, readable=True)],
    title: Annotated[str, typer.Option("--title", "-t")] = "Untitled",
    project: Annotated[str, typer.Option("--project", "-p")] = "default",
) -> None:
    """Run the full pipeline synchronously for a UTF-8 text file."""
    pipeline = PipelineOrchestrator(Settings())
    item = pipeline.create_run(project, title, source.read_text(encoding="utf-8"))
    typer.echo(f"Started {item.id}")
    result = pipeline.execute(item.id)
    final = next(a for a in result.artifacts if a.kind == "final_video")
    typer.echo(f"Completed: {final.path}")


@app.command("serve")
def serve(host: str = "127.0.0.1", port: int = 8000) -> None:
    """Start the HTTP API."""
    import uvicorn

    uvicorn.run("content_creator.api:app", host=host, port=port, reload=False)


if __name__ == "__main__":
    app()
