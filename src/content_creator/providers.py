from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import subprocess
from pathlib import Path

import httpx

from .config import Settings
from .models import Artifact, LoreEntity, Scene


class AssetStore:
    def __init__(self, root: Path):
        self.root = root

    def directory(self, run_id: str) -> Path:
        result = self.root / run_id
        result.mkdir(parents=True, exist_ok=True)
        return result

    def json(self, run_id: str, filename: str, payload: dict) -> str:
        path = self.directory(run_id) / filename
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        return str(path)

    def download(self, run_id: str, url: str, filename: str) -> str:
        path = self.directory(run_id) / filename
        with httpx.stream("GET", url, timeout=120, follow_redirects=True) as response:
            response.raise_for_status()
            with path.open("wb") as handle:
                for chunk in response.iter_bytes():
                    handle.write(chunk)
        return str(path)


class MockMediaProvider:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.assets = AssetStore(settings.asset_dir)

    def concept_art(self, run_id: str, entity: LoreEntity) -> Artifact:
        path = self.assets.json(run_id, f"concept_{entity.id}.json", {
            "provider": "mock-image", "entity": entity.name, "prompt": entity.visual_anchor,
            "views": ["front", "three-quarter", "profile"],
        })
        return Artifact(kind="concept_art", path=path, metadata={"lore_id": entity.id})

    def speech(self, run_id: str, scene: Scene, character: str, text: str, voice_id: str) -> Artifact:
        digest = hashlib.sha1(f"{character}:{text}".encode()).hexdigest()[:10]
        path = self.assets.json(run_id, f"audio_{scene.id}_{digest}.json", {
            "provider": "mock-audio", "character": character, "voice_id": voice_id, "text": text,
        })
        return Artifact(kind="dialogue_audio", path=path, scene_id=scene.id,
                        metadata={"character": character, "voice_id": voice_id})

    def video_clip(self, run_id: str, scene: Scene, attempt: int, reference: str | None = None) -> Artifact:
        path = self.assets.json(run_id, f"video_{scene.id}_v{attempt}.json", {
            "provider": "mock-video", "prompt": scene.visual_prompt,
            "duration_seconds": self.settings.video_clip_seconds, "attempt": attempt,
            "characters": scene.characters, "reference": reference,
        })
        return Artifact(kind="video_clip", path=path, scene_id=scene.id,
                        metadata={"attempt": attempt, "prompt": scene.visual_prompt})

    def render(self, run_id: str, scenes: list[Scene], artifacts: list[Artifact]) -> Artifact:
        path = self.assets.json(run_id, "final_video.json", {
            "provider": "mock-editor", "scene_order": [s.id for s in scenes],
            "inputs": [a.path for a in artifacts if a.kind in {"video_clip", "dialogue_audio"}],
        })
        return Artifact(kind="final_video", path=path, metadata={"mock": True})


class LiveMediaProvider:
    def __init__(self, settings: Settings):
        from runwayml import RunwayML

        self.settings = settings
        self.assets = AssetStore(settings.asset_dir)
        self.runway = RunwayML(api_key=settings.runwayml_api_secret)
        self.ffmpeg = settings.resolved_ffmpeg()
        if not self.ffmpeg:
            raise RuntimeError("FFmpeg is not available")

    def concept_art(self, run_id: str, entity: LoreEntity) -> Artifact:
        task = self.runway.text_to_image.create(
            model=self.settings.runway_image_model,
            prompt_text=("Reference sheet, consistent design, front and three-quarter view, "
                         f"plain background. {entity.visual_anchor}"),
            ratio=self.settings.video_ratio,
        ).wait_for_task_output(timeout=600)
        url = task.output[0]
        path = self.assets.download(run_id, url, f"concept_{entity.id}.png")
        return Artifact(kind="concept_art", path=path,
                        metadata={"lore_id": entity.id, "source_url": url, "task_id": task.id})

    def speech(self, run_id: str, scene: Scene, character: str, text: str, voice_id: str) -> Artifact:
        digest = hashlib.sha1(f"{character}:{text}".encode()).hexdigest()[:10]
        path = self.assets.directory(run_id) / f"audio_{scene.id}_{digest}.mp3"
        response = httpx.post(
            f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}",
            params={"output_format": "mp3_44100_128"},
            headers={"xi-api-key": self.settings.elevenlabs_api_key},
            json={"text": text, "model_id": self.settings.elevenlabs_model}, timeout=120,
        )
        response.raise_for_status()
        path.write_bytes(response.content)
        return Artifact(kind="dialogue_audio", path=str(path), scene_id=scene.id, metadata={
            "character": character, "voice_id": voice_id,
            "character_cost": response.headers.get("character-cost"),
        })

    def video_clip(self, run_id: str, scene: Scene, attempt: int, reference: str | None = None) -> Artifact:
        prompt_image = reference
        if reference and not reference.startswith(("http://", "https://", "data:")) and Path(reference).is_file():
            mime = mimetypes.guess_type(reference)[0] or "image/png"
            encoded = base64.b64encode(Path(reference).read_bytes()).decode("ascii")
            prompt_image = f"data:{mime};base64,{encoded}"
        kwargs = {"model": self.settings.runway_video_model, "prompt_text": scene.visual_prompt,
                  "ratio": self.settings.video_ratio, "duration": self.settings.video_clip_seconds}
        if not prompt_image:
            keyframe = self.runway.text_to_image.create(
                model=self.settings.runway_image_model, prompt_text=scene.visual_prompt,
                ratio=self.settings.video_ratio,
            ).wait_for_task_output(timeout=600)
            prompt_image = keyframe.output[0]
        kwargs["prompt_image"] = prompt_image
        task = self.runway.image_to_video.create(**kwargs).wait_for_task_output(timeout=900)
        url = task.output[0]
        path = self.assets.download(run_id, url, f"video_{scene.id}_v{attempt}.mp4")
        preview = self.assets.directory(run_id) / f"preview_{scene.id}_v{attempt}.jpg"
        frame = subprocess.run(
            [self.ffmpeg, "-y", "-ss", "1", "-i", path, "-frames:v", "1",
             str(preview)], capture_output=True, text=True, timeout=120, check=False,
        )
        if frame.returncode:
            raise RuntimeError("FFmpeg preview failed: " + frame.stderr[-1000:])
        return Artifact(kind="video_clip", path=path, scene_id=scene.id, metadata={
            "attempt": attempt, "prompt": scene.visual_prompt, "source_url": url,
            "preview_path": str(preview), "task_id": task.id,
        })

    def render(self, run_id: str, scenes: list[Scene], artifacts: list[Artifact]) -> Artifact:
        accepted = [a for a in artifacts if a.kind == "video_clip" and a.metadata.get("qc") == "accepted"]
        if not accepted:
            raise RuntimeError("No accepted video clips to render")
        directory = self.assets.directory(run_id)
        concat = directory / "video.concat.txt"
        concat.write_text("\n".join(f"file '{Path(a.path).resolve().as_posix()}'" for a in accepted), encoding="utf-8")
        silent_video = directory / "video_only.mp4"
        process = subprocess.run(
            [self.ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", str(concat),
             "-c", "copy", str(silent_video)], capture_output=True, text=True, timeout=600, check=False,
        )
        if process.returncode:
            raise RuntimeError("FFmpeg failed: " + process.stderr[-1000:])
        audio = [a for a in artifacts if a.kind == "dialogue_audio" and Path(a.path).is_file()]
        output = directory / "final_video.mp4"
        if audio:
            audio_concat = directory / "audio.concat.txt"
            audio_concat.write_text("\n".join(
                f"file '{Path(a.path).resolve().as_posix()}'" for a in audio), encoding="utf-8")
            joined_audio = directory / "joined_audio.m4a"
            audio_process = subprocess.run(
                [self.ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i",
                 str(audio_concat), "-c:a", "aac", str(joined_audio)], capture_output=True,
                text=True, timeout=600, check=False,
            )
            if audio_process.returncode:
                raise RuntimeError("FFmpeg audio failed: " + audio_process.stderr[-1000:])
            mux_process = subprocess.run(
                [self.ffmpeg, "-y", "-i", str(silent_video), "-i", str(joined_audio),
                 "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-shortest",
                 str(output)], capture_output=True, text=True, timeout=600, check=False,
            )
            if mux_process.returncode:
                raise RuntimeError("FFmpeg mux failed: " + mux_process.stderr[-1000:])
        else:
            silent_video.replace(output)
        return Artifact(kind="final_video", path=str(output), metadata={
            "clips": len(accepted), "audio_tracks": len(audio),
        })


def build_media_provider(settings: Settings) -> MockMediaProvider | LiveMediaProvider:
    if settings.mode == "mock":
        return MockMediaProvider(settings)
    if settings.mode == "live":
        settings.validate_live()
        return LiveMediaProvider(settings)
    raise ValueError("CC_MODE must be 'mock' or 'live'")
