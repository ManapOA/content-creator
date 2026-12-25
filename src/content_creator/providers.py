from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import subprocess
import time
from collections.abc import Callable
from pathlib import Path

import httpx

from . import usage
from .casting import speech_model
from .config import Settings
from .models import Artifact, FalClipAttempt, FalQueueJob, LoreEntity, Scene
from .montage import ffmpeg, render_episode


class FalTaskFailed(RuntimeError):
    """The queue has confirmed a terminal failure."""


def speech_filename(scene: Scene, model: str, voice: str, character: str, text: str) -> str:
    identity = json.dumps([model, voice, character, text]).encode()
    return f"audio_{scene.id}_{hashlib.sha256(identity).hexdigest()[:20]}"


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
        partial = path.with_suffix(path.suffix + ".part")
        try:
            with httpx.stream("GET", url, timeout=120, follow_redirects=True) as response:
                response.raise_for_status()
                with partial.open("wb") as handle:
                    for chunk in response.iter_bytes():
                        handle.write(chunk)
            partial.replace(path)
        finally:
            partial.unlink(missing_ok=True)
        return str(path)


class MockMediaProvider:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.assets = AssetStore(settings.asset_dir)

    def reference_available(self, path: str) -> bool:
        return Path(path).is_file() and (self.settings.mode == "mock" or Path(path).suffix != ".json")

    def concept_art(self, run_id: str, entity: LoreEntity) -> Artifact:
        path = self.assets.json(run_id, f"concept_{entity.id}.json", {
            "provider": "mock-image", "entity": entity.name, "prompt": entity.visual_anchor,
            "views": ["front", "three-quarter", "profile"],
        })
        return Artifact(kind="concept_art", path=path, metadata={"lore_id": entity.id})

    def speech(self, run_id: str, scene: Scene, character: str, text: str, voice_id: str,
               language: str = "source") -> Artifact:
        model = speech_model(language)
        name = speech_filename(scene, model, voice_id, character, text)
        metadata = {"character": character, "voice_id": voice_id, "text": text, "model": model}
        path = self.assets.json(run_id, name + ".json", {"provider": "mock-audio", **metadata})
        return Artifact(kind="dialogue_audio", path=path, scene_id=scene.id, metadata=metadata)

    def shot_frame(self, run_id: str, scene: Scene, references: list[tuple[str, str]],
                   ending: bool = False) -> Artifact:
        kind = "shot_end" if ending else "shot_frame"
        path = self.assets.json(run_id, f"{kind}_{scene.id}.json", {
            "prompt": scene.end_frame if ending else scene.visual_prompt, "references": references,
        })
        return Artifact(kind=kind, path=path, scene_id=scene.id)

    def video_clip(self, run_id: str, scene: Scene, attempt: int, reference: str | None = None,
                   end_reference: str | None = None) -> Artifact:
        path = self.assets.json(run_id, f"video_{scene.id}_v{attempt}.json", {
            "provider": "mock-video", "prompt": scene.visual_prompt,
            "duration_seconds": self.settings.video_clip_seconds, "attempt": attempt,
            "characters": scene.characters, "reference": reference, "end_reference": end_reference,
        })
        return Artifact(kind="video_clip", path=path, scene_id=scene.id,
                        metadata={"attempt": attempt, "prompt": scene.visual_prompt})

    def animatic(self, run_id: str, scenes: list[Scene], artifacts: list[Artifact]) -> Artifact:
        path = self.assets.json(run_id, "animatic.json", {
            "scene_order": [s.id for s in scenes],
            "inputs": [a.path for a in artifacts if a.kind in {"shot_frame", "dialogue_audio"}],
        })
        return Artifact(kind="animatic", path=path, metadata={"mock": True})

    def render(self, run_id: str, scenes: list[Scene], artifacts: list[Artifact],
               output_name: str = "final_video") -> Artifact:
        path = self.assets.json(run_id, output_name + ".json", {
            "provider": "mock-editor", "scene_order": [s.id for s in scenes],
            "inputs": [a.path for a in artifacts if a.kind == "dialogue_audio"
                       or (a.kind == "video_clip" and a.metadata.get("qc") == "accepted")],
        })
        return Artifact(kind="final_video", path=path, metadata={"mock": True})


class LiveMediaProvider:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.assets = AssetStore(settings.asset_dir)
        self._ffmpeg = settings.resolved_ffmpeg() if settings.enable_video else None
        if settings.enable_video and not self._ffmpeg:
            raise RuntimeError("FFmpeg is not available")

    @property
    def ffmpeg(self) -> str:
        if not self._ffmpeg:
            raise RuntimeError("Video is disabled")
        return self._ffmpeg

    def reference_available(self, path: str) -> bool:
        return Path(path).is_file() and (self.settings.mode == "mock" or Path(path).suffix != ".json")

    def concept_art(self, run_id: str, entity: LoreEntity) -> Artifact:
        if entity.kind == "character":
            prompt = (
                "Single character reference sheet, plain background. One full-body view and "
                "close-ups of the SAME face in front and three-quarter views, neutral and "
                "expressive. Identical facial structure, age, hair and clothing. No text. "
                f"{entity.visual_anchor}. Signature wardrobe: {entity.wardrobe}. "
                f"Expressions: {entity.expressions}"
            )
        else:
            prompt = f"Location master reference, wide view, consistent layout, no people. {entity.visual_anchor}"
        url, task_id = self.tracked_image(run_id, f"concept_{entity.id}", prompt, [])
        path = self.assets.download(run_id, url, f"concept_{entity.id}.png")
        return Artifact(kind="concept_art", path=path,
                        metadata={"lore_id": entity.id, "source_url": url, "task_id": task_id})

    def speech(self, run_id: str, scene: Scene, character: str, text: str, voice_id: str,
               language: str = "source") -> Artifact:
        model = speech_model(language)
        name = speech_filename(scene, model, voice_id, character, text)
        path = self.assets.directory(run_id) / (name + ".mp3")
        usage.check_budget(self.settings)
        response = httpx.post(
            f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}",
            params={"output_format": "mp3_44100_128"},
            headers={"xi-api-key": self.settings.elevenlabs_api_key},
            json={"text": text, "model_id": model, **({"language_code": "kk"} if language == "kk" else {})}, timeout=120,
        )
        response.raise_for_status()
        usage.record_speech(self.settings, len(text), model)
        path.write_bytes(response.content)
        return Artifact(kind="dialogue_audio", path=str(path), scene_id=scene.id, metadata={
            "character": character, "voice_id": voice_id, "text": text, "model": model,
            "character_cost": response.headers.get("character-cost"),
        })

    @staticmethod
    def image_uri(path: str) -> str:
        mime = mimetypes.guess_type(path)[0] or "image/png"
        data = base64.b64encode(Path(path).read_bytes()).decode("ascii")
        return f"data:{mime};base64,{data}"

    def shot_frame(self, run_id: str, scene: Scene, references: list[tuple[str, str]],
                   ending: bool = False) -> Artifact:
        references = [(name, path) for name, path in references if Path(path).is_file()
                      and Path(path).suffix.lower() in {".png", ".jpeg", ".jpg", ".webp"}][:16]
        prompt = scene.end_frame if ending else scene.visual_prompt
        prompt = (f"Single film frame, never a grid or reference sheet. Preserve each referenced "
                  f"identity, face and environment. {scene.camera}. {scene.continuity}. {prompt}")
        kind = "shot_end" if ending else "shot_frame"
        url, task_id = self.tracked_image(run_id, f"{kind}_{scene.id}", prompt, references)
        path = self.assets.download(run_id, url, f"{kind}_{scene.id}.png")
        return Artifact(kind=kind, path=path, scene_id=scene.id,
                        metadata={"task_id": task_id, "references": [name for name, _ in references]})

    def tracked_image(self, run_id: str, name: str, prompt: str,
                      references: list[tuple[str, str]]) -> tuple[str, str]:
        journal = self.assets.directory(run_id) / f".{name}.fal.json"
        record = (FalClipAttempt.model_validate_json(journal.read_text(encoding="utf-8"))
                  if journal.exists() else FalClipAttempt(
                      scene_id=name, attempt=1, manual=False, seconds=0,
                      resolution=self.settings.video_ratio, visual_prompt=prompt,
                  ))

        def checkpoint() -> None:
            scratch = journal.with_suffix(".tmp")
            scratch.write_text(record.model_dump_json(), encoding="utf-8")
            scratch.replace(journal)

        if record.source_url and record.queue_job:
            return record.source_url, record.queue_job.request_id
        try:
            return self.generate_image(record.visual_prompt, references,
                                       attempt=record, checkpoint=checkpoint)
        except FalTaskFailed:
            # The provider confirmed failure. A new operator request can start a fresh task.
            journal.unlink(missing_ok=True)
            raise

    def generate_image(self, prompt: str, references: list[tuple[str, str]], *,
                       attempt: FalClipAttempt | None = None,
                       checkpoint: Callable[[], None] | None = None) -> tuple[str, str]:
        width, height = map(int, self.settings.video_ratio.split(":"))
        payload = {"prompt": prompt, "image_size": {"width": width, "height": height},
                   "num_images": 1, "output_format": "png"}
        endpoint = "text-to-image"
        if references:
            endpoint = "edit"
            guidance = ", ".join(f"Image {index} is {name}"
                                 for index, (name, _) in enumerate(references, 1))
            payload.update(prompt=f"{guidance}. {prompt}",
                           image_urls=[self.image_uri(path) for _, path in references])
        if attempt is None:
            result, task_id = self.fal_request(f"minimax/h3-image/{endpoint}", payload)
        else:
            if checkpoint is None:
                raise ValueError("A tracked image requires a checkpoint")
            result, task_id = self.fal_request(
                f"minimax/h3-image/{endpoint}", payload, attempt=attempt, checkpoint=checkpoint,
            )
        usage.record_image(self.settings, task_id, result.get("usage"))
        if attempt and checkpoint:
            attempt.source_url = result["images"][0]["url"]
            checkpoint()
        return result["images"][0]["url"], task_id

    def fal_video(self, prompt: str, image: str | None, end_image: str | None,
                  *, attempt: FalClipAttempt | None = None,
                  checkpoint: Callable[[], None] | None = None) -> tuple[str, str]:
        if attempt and attempt.source_url and attempt.queue_job:
            return attempt.source_url, attempt.queue_job.request_id

        seconds = attempt.seconds if attempt else self.settings.video_clip_seconds
        resolution = attempt.resolution if attempt else self.settings.fal_resolution.upper()
        payload = {
            "prompt": prompt,
            "duration": seconds,
            "resolution": resolution,
            "image_url": image,
            "prompt_expansion_mode": "disabled",
        }
        if end_image:
            payload["end_image_url"] = end_image
        if attempt is not None:
            result, task_id = self.fal_request(
                "minimax/h3-max/image-to-video", payload, attempt=attempt, checkpoint=checkpoint,
            )
        else:
            result, task_id = self.fal_request("minimax/h3-max/image-to-video", payload)
        usage.record_video(self.settings, task_id, seconds, resolution)
        if attempt and checkpoint:
            attempt.source_url = result["video"]["url"]
            checkpoint()
        return result["video"]["url"], task_id

    def fal_request(self, endpoint: str, payload: dict, *,
                    attempt: FalClipAttempt | None = None,
                    checkpoint: Callable[[], None] | None = None) -> tuple[dict, str]:
        root = "https://queue.fal.run/"
        job = attempt.queue_job if attempt else None
        if job is None:
            if attempt and attempt.state in {"submitting", "submitted"}:
                raise RuntimeError(
                    "fal submission is unconfirmed. Check fal request history before retrying."
                )
            if attempt and checkpoint is None:
                raise ValueError("A tracked fal request requires a checkpoint")
            # A budget stop must leave a reservation retryable, never marked as sent.
            usage.check_budget(self.settings)
        with httpx.Client(headers={"Authorization": f"Key {self.settings.fal_key}"}, timeout=90) as client:
            if job is None:
                if attempt and checkpoint:
                    attempt.state = "submitting"
                    checkpoint()
                try:
                    response = client.post(root + endpoint, json=payload)
                    response.raise_for_status()
                except httpx.HTTPStatusError as exc:
                    # A client rejection was not queued. An upstream failure may follow
                    # successful submission, so retain the uncertain state in that case.
                    if attempt and checkpoint and exc.response.status_code in {
                        400, 401, 403, 404, 413, 415, 422, 429,
                    }:
                        attempt.state = "reserved"
                        checkpoint()
                    raise
                job = FalQueueJob.model_validate(response.json())
                if attempt and checkpoint:
                    attempt.queue_job = job
                    attempt.state = "submitted"
                    checkpoint()

            for dest in (job.status_url, job.response_url):
                url = httpx.URL(dest)
                if (url.scheme, url.host, url.port, url.userinfo) != ("https", "queue.fal.run", None, b""):
                    raise RuntimeError("Unexpected fal queue URL")
            deadline = time.monotonic() + 900
            while time.monotonic() < deadline:
                response = client.get(job.status_url)
                response.raise_for_status()
                state = response.json()
                if state["status"] == "COMPLETED":
                    if state.get("error") or state.get("error_type"):
                        raise FalTaskFailed(f"fal task {job.request_id} failed")
                    response = client.get(job.response_url)
                    response.raise_for_status()
                    return response.json(), job.request_id
                time.sleep(3)
        raise TimeoutError(f"fal task {job.request_id} is still pending")

    def video_clip(self, run_id: str, scene: Scene, attempt: int, reference: str | None = None,
                   end_reference: str | None = None, *, fal_attempt: FalClipAttempt | None = None,
                   checkpoint: Callable[[], None] | None = None) -> Artifact:
        image = None
        if fal_attempt is None or fal_attempt.state == "reserved":
            if not reference or not Path(reference).is_file():
                reference = self.shot_frame(run_id, scene, []).path
            image = self.image_uri(reference)
        prompt = " ".join(filter(None, [scene.visual_prompt, scene.camera,
                                        scene.continuity, scene.sound_prompt]))
        seconds = fal_attempt.seconds if fal_attempt else self.settings.video_clip_seconds
        url, task_id = self.fal_video(
            prompt, image, self.image_uri(end_reference) if image and end_reference else None,
            attempt=fal_attempt, checkpoint=checkpoint,
        )
        filename = f"video_{scene.id}_v{attempt}.mp4"
        existing = self.assets.directory(run_id) / filename
        path = str(existing) if fal_attempt and existing.is_file() else self.assets.download(
            run_id, url, filename,
        )
        # A few sample frames for visual review cannot establish that the whole clip decodes.
        ffmpeg(self.ffmpeg, "-xerror", "-i", path, "-map", "0:v:0", "-f", "null", "-")
        previews = []
        for index, position in enumerate((0, seconds * 0.4, seconds * 0.8)):
            preview = self.assets.directory(run_id) / f"preview_{scene.id}_{attempt}_{index}.jpg"
            preview.unlink(missing_ok=True)
            process = subprocess.run(
                [self.ffmpeg, "-y", "-ss", str(position), "-i", path, "-frames:v", "1", str(preview)],
                capture_output=True, encoding="utf-8", errors="replace", timeout=120, check=False,
            )
            if process.returncode or not preview.is_file():
                raise RuntimeError("FFmpeg preview failed: " + process.stderr[-600:])
            previews.append(str(preview))
        return Artifact(kind="video_clip", path=path, scene_id=scene.id, metadata={
            "duration_seconds": seconds, "attempt": attempt, "prompt": prompt, "source_url": url, "task_id": task_id,
            "preview_path": previews[0], "preview_paths": previews,
        })

    def animatic(self, run_id: str, scenes: list[Scene], artifacts: list[Artifact]) -> Artifact:
        directory = self.assets.directory(run_id)
        previews = directory / "preview"
        previews.mkdir(exist_ok=True)
        clips = []
        for index, frame in enumerate(a for a in artifacts if a.kind == "shot_frame"):
            clip = previews / f"still_{index}.mp4"
            ffmpeg(self.ffmpeg, "-loop", "1", "-i", frame.path,
                   "-t", str(self.settings.video_clip_seconds), "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2",
                   "-pix_fmt", "yuv420p", "-c:v", "libx264", str(clip))
            clips.append(Artifact(kind="video_clip", path=str(clip), scene_id=frame.scene_id,
                                  metadata={"qc": "accepted"}))
        output = render_episode(self.ffmpeg, previews, scenes,
                                [*clips, *(a for a in artifacts if a.kind == "dialogue_audio")],
                                self.settings.video_ratio, self.settings.video_clip_seconds)
        target = directory / "animatic.mp4"
        Path(output.path).replace(target)
        subtitles = output.metadata.get("web_subtitles")
        metadata = {"dialogue_overruns": output.metadata.get("dialogue_overruns", [])}
        if subtitles:
            name = "animatic.vtt"
            (previews / subtitles).replace(directory / name)
            metadata["web_subtitles"] = name
        return Artifact(kind="animatic", path=str(target), metadata=metadata)

    def render(self, run_id: str, scenes: list[Scene], artifacts: list[Artifact],
               output_name: str = "final_video") -> Artifact:
        return render_episode(self.ffmpeg, self.assets.directory(run_id), scenes, artifacts,
                              self.settings.video_ratio, self.settings.video_clip_seconds,
                              output_name + ".mp4")


def build_media_provider(settings: Settings) -> MockMediaProvider | LiveMediaProvider:
    if settings.mode == "mock":
        return MockMediaProvider(settings)
    if settings.mode == "live":
        settings.validate_live()
        return LiveMediaProvider(settings)
    raise ValueError("CC_MODE must be 'mock' or 'live'")
