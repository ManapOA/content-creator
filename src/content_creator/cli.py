from pathlib import Path
from typing import Annotated

import typer

from .access import LOOPBACK
from .config import Settings
from .orchestrator import PipelineOrchestrator
from .script import episode_script
from .storage import studio_lock

app = typer.Typer(help="Long-form story to video agent pipeline")


@app.command()
def doctor() -> None:
    """Check API keys, FFmpeg and the selected operating mode."""
    status = Settings().diagnostics()
    typer.echo(f"Mode: {status['mode']}")
    if status["mode"] == "mock":
        typer.echo("Mock uses no external models. Configured live services:")
    for role, model in status["models"].items():
        typer.echo(f"  {role:8} {model}")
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
    settings = Settings()
    with studio_lock(settings.database_path):
        pipeline = PipelineOrchestrator(settings)
        item = pipeline.create_run(project, title, source.read_text(encoding="utf-8-sig"))
        typer.echo(f"Started {item.id}")
        result = pipeline.execute(item.id)
        final = next((a for a in result.artifacts if a.kind == "final_video"), None)
        typer.echo(f"Completed: {result.id}")
        if not pipeline.settings.enable_video:
            path = pipeline.settings.asset_dir / result.id / "script.txt"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(episode_script(result), encoding="utf-8")
            typer.echo(f"Script: {path}")
        for artifact in [final] if final else result.artifacts:
            typer.echo(f"{artifact.kind}: {artifact.path}")


@app.command("serve")
def serve(host: str = "127.0.0.1", port: int = 8000) -> None:
    """Start the HTTP API."""
    import uvicorn

    if host.lower() not in LOOPBACK and not Settings().studio_password.get_secret_value():
        typer.echo("Set CC_STUDIO_PASSWORD before binding to a network interface.", err=True)
        raise typer.Exit(1)
    uvicorn.run("content_creator.api:app", host=host, port=port, reload=False, proxy_headers=False)


if __name__ == "__main__":
    app()
