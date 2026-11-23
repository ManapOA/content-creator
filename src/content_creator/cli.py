from pathlib import Path
from typing import Annotated

import typer

from .access import LOOPBACK
from .config import Settings
from .models import Scene, new_id
from .orchestrator import PipelineOrchestrator
from .providers import LiveMediaProvider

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
    final = next((a for a in result.artifacts if a.kind == "final_video"), None)
    typer.echo(f"Completed: {result.id}")
    for artifact in [final] if final else result.artifacts:
        typer.echo(f"{artifact.kind}: {artifact.path}")


@app.command("test-minimax")
def test_minimax(
    image: Annotated[Path, typer.Argument(exists=True, file_okay=True, dir_okay=False)],
    prompt: Annotated[str, typer.Option("--prompt")],
    live: Annotated[bool, typer.Option("--live", help="Submit one billable fal request.")] = False,
) -> None:
    """Animate a local image in one five-second MiniMax H3 Max request."""
    settings = Settings(video_provider="fal", image_provider="fal", vision_provider="local",
                        video_clip_seconds=5)
    if image.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp"} or not prompt.strip():
        raise typer.BadParameter("Use a PNG, JPEG or WebP and provide a non-empty prompt")
    if not live:
        typer.echo(f"Dry run: one 5-second MiniMax H3 Max clip at {settings.fal_resolution}.")
        typer.echo("Pass --live to submit. Only FAL_KEY and FFmpeg are required.")
        return
    if not settings.fal_key.strip() or not settings.resolved_ffmpeg():
        typer.echo("Set FAL_KEY and check FFmpeg before the live test.", err=True)
        raise typer.Exit(1)
    media = LiveMediaProvider(settings)
    clip = media.video_clip(
        new_id("minimax_test"),
        Scene(ordinal=1, title="MiniMax test", narration="", visual_prompt=prompt),
        attempt=1, reference=str(image.resolve()),
    )
    typer.echo(f"Saved: {Path(clip.path).resolve()}")


@app.command("serve")
def serve(host: str = "127.0.0.1", port: int = 8000) -> None:
    """Start the HTTP API."""
    import uvicorn

    if host.lower() not in LOOPBACK and not Settings().studio_password.get_secret_value():
        typer.echo("Set CC_STUDIO_PASSWORD before binding to a network interface.", err=True)
        raise typer.Exit(1)
    uvicorn.run("content_creator.api:app", host=host, port=port, reload=False)


if __name__ == "__main__":
    app()
