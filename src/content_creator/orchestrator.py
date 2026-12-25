from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Literal

from .agents import (
    ArchivistAgent,
    AudioAgent,
    EditorAgent,
    FocusGroupAgent,
    LorekeeperAgent,
    QualityAgent,
)
from .ai import OpenAIRoleEngine
from .config import Settings
from .errors import public_pipeline_error
from .models import Artifact, FalClipAttempt, FalQueueJob, PipelineRun, RunStatus, Scene, Stage
from .providers import FalTaskFailed, LiveMediaProvider, build_media_provider
from .storage import Repository


class PipelineOrchestrator:
    """Coordinates agents and persists after each boundary for safe restarts."""

    def __init__(self, settings: Settings, repository: Repository | None = None):
        settings.ensure_directories()
        self.settings = settings
        self.repository = repository or Repository(settings.database_path)
        media = build_media_provider(settings)
        ai = OpenAIRoleEngine(settings) if settings.mode == "live" else None
        self.media = media
        capacity = settings.max_scenes
        if settings.enable_video:
            capacity = min(capacity, settings.max_video_seconds // settings.video_clip_seconds)
        self.archivist = ArchivistAgent(settings.scene_target_seconds, ai, capacity)
        self.lorekeeper = LorekeeperAgent(self.repository, media, ai)
        self.focus_group = FocusGroupAgent(ai)
        self.audio = AudioAgent(self.repository, media)
        self.quality = QualityAgent(ai)
        self.editor = EditorAgent(media)

    def create_run(self, project_id: str, title: str, source_text: str) -> PipelineRun:
        return self.repository.save_run(PipelineRun(
            project_id=project_id, title=title, source_text=source_text, mode=self.settings.mode,
        ))

    def run_mode(self, run: PipelineRun) -> Literal["mock", "live"] | None:
        """Infer the mode of pre-migration runs without opening any media files."""
        if run.mode is not None:
            return run.mode
        mock = any(a.path.lower().endswith(".json") for a in run.artifacts)
        live = any(not a.path.lower().endswith(".json") for a in run.artifacts)
        journals = (self.settings.asset_dir / run.id).glob(".*.fal.json")
        if live or run.fal_clip_attempts or any(journals):
            if mock:
                raise ValueError("Режим запуска неоднозначен. Найдены материалы mock и live.")
            return "live"
        return "mock" if mock else None

    def check_mode(self, run: PipelineRun) -> None:
        mode = self.run_mode(run)
        if mode is not None and mode != self.settings.mode:
            raise ValueError(f"Режим запуска — {mode}. Для продолжения установите CC_MODE={mode}.")
        if not self.settings.enable_video and (run.generated_seconds or run.fal_clip_attempts):
            raise ValueError(
                "Режим запуска изменён. Для завершения видео установите CC_ENABLE_VIDEO=true."
            )
        run.mode = self.settings.mode

    def plan_run(self, run: PipelineRun, context: dict | None = None) -> PipelineRun:
        self.check_mode(run)
        run.stage = Stage.STORYBOARD
        capacity = self.archivist.max_scenes
        if capacity < 1:
            raise ValueError("Video budget limit cannot accommodate one shot")
        if context:
            clip_seconds = self.settings.video_clip_seconds
            context = {**context, "clip_seconds": clip_seconds,
                       "maximum_scenes": capacity, "target_shots": min(12, capacity)}
        scenes = self.archivist.create_storyboard(
            run.source_text, context, frame_size=self.settings.video_ratio,
        )
        run.stage = Stage.FOCUS_GROUP
        run.scenes = self.focus_group.review_and_rewrite(scenes, context)
        if context:
            if len(run.scenes) > context["maximum_scenes"]:
                raise ValueError("Storyboard exceeds the episode video budget")
            if [shot.id for shot in run.scenes] != [shot.id for shot in scenes]:
                run.scenes = scenes
            for index, scene in enumerate(run.scenes, 1):
                scene.ordinal = index
                scene.duration_seconds = self.settings.video_clip_seconds
        if not run.scenes:
            raise ValueError("Storyboard contains no shots")
        if len({scene.id for scene in run.scenes}) != len(run.scenes):
            raise ValueError("Storyboard contains duplicate shot IDs")
        if run.season_id:
            for shot in run.scenes:
                shot.characters = list(dict.fromkeys([*shot.characters, *(d.character for d in shot.dialogue)]))
            self.lorekeeper.synchronize(run.id, run.project_id, run.scenes, create_art=False,
                                        style_prompt=run.style_prompt)
        run.plan_ready = True
        return self.repository.save_run(run)

    def execute(self, run_id: str) -> PipelineRun:
        run = self.repository.get_run(run_id)
        if not run:
            raise KeyError(f"Run {run_id} not found")
        if run.status == RunStatus.COMPLETED:
            return run
        self.check_mode(run)
        if run.season_id:
            season = self.repository.get_season(run.season_id)
            from .season import Season
            if not season or Season.model_validate_json(season).status != "rendering":
                raise ValueError("Render this episode through its season")

        run.status, run.error = RunStatus.RUNNING, None
        run.active_shot_id, run.media_phase = None, None
        self.repository.save_run(run)
        try:
            if not run.plan_ready:
                self.plan_run(run)
            if self.settings.enable_video:
                self._recover_submitted_clips(run)
                self._check_video_budget(run)
            self.prepare_media(run)
            if self.settings.enable_video:
                self.render_shots(run)
                run.stage = Stage.EDIT
                run.active_shot_id, run.media_phase = None, "montage"
                self.repository.save_run(run)
                run.artifacts.append(self.editor.render(run.id, run.scenes, run.artifacts))
            run.stage = Stage.COMPLETE
            run.active_shot_id, run.media_phase = None, None
            run.status = RunStatus.COMPLETED
            return self.repository.save_run(run)
        except Exception as exc:
            run.status = RunStatus.FAILED
            run.error = public_pipeline_error(exc)
            self.repository.save_run(run)
            raise

    def prepare_media(self, run: PipelineRun) -> None:
        if run.stage in {Stage.FOCUS_GROUP, Stage.LORE}:
            run.stage = Stage.LORE
            run.artifacts.extend(self.lorekeeper.synchronize(
                run.id, run.project_id, run.scenes, create_art=self.settings.enable_video,
                discover=not run.season_id,
            ))
            run.stage = Stage.AUDIO
            self.repository.save_run(run)
        # A silent preview can be followed by a render with speech enabled.
        # AudioAgent skips lines already saved, including after an interrupted render.
        if self.settings.enable_audio:
            for audio in self.audio.generate(
                run.id, run.project_id, run.scenes, run.artifacts, run.language,
            ):
                run.artifacts.append(audio)
                self.repository.save_run(run)
        if run.stage == Stage.AUDIO:
            run.stage = Stage.VIDEO
            self.repository.save_run(run)

    @staticmethod
    def styled_scene(run: PipelineRun, scene: Scene) -> Scene:
        if not run.style_prompt:
            return scene
        return scene.model_copy(update={
            key: f"{run.style_prompt}. {value}"
            for key in ("visual_prompt", "end_frame") if (value := getattr(scene, key))
        })

    def references(self, run: PipelineRun, scene: Scene) -> list[tuple[str, str]]:
        lore = {(e.kind, e.name): e for e in self.repository.get_lore(run.project_id)}
        result = []
        for kind, name in [*(("character", n) for n in dict.fromkeys(scene.characters)),
                           ("location", scene.location)]:
            entity = lore.get((kind, name))
            if not entity:
                continue
            path = next((p for p in entity.reference_assets if self.media.reference_available(p)), None)
            if path:
                result.append((f"{kind}: {name}", path))
        return result[:16]

    def frame(self, run: PipelineRun, scene: Scene, refs: list[tuple[str, str]],
              ending: bool = False) -> Artifact:
        """Only identical inputs in a related series may share a finished image."""
        kind = "shot_end" if ending else "shot_frame"
        library = run.library_id or run.project_id
        inputs = ["h3-image-v1", run.mode, kind, self.settings.video_ratio,
                  scene.end_frame if ending else scene.visual_prompt, scene.camera, scene.continuity]
        fingerprint = hashlib.sha256(json.dumps(inputs, ensure_ascii=False).encode())
        for name, path in refs[:16]:
            with Path(path).open("rb") as image:
                fingerprint.update(name.encode())
                fingerprint.update(hashlib.file_digest(image, "sha256").digest())
        key = fingerprint.hexdigest()
        cached = self.repository.cached_frame(library, key)
        journal = self.settings.asset_dir / run.id / f".{kind}_{scene.id}.fal.json"
        if cached and not journal.exists() and self.media.reference_available(cached):
            return Artifact(kind=kind, scene_id=scene.id, path=cached, metadata={"reused": True})
        image = self.media.shot_frame(run.id, scene, refs[:16], ending=ending)
        self.repository.remember_frame(library, key, image.path)
        return image

    def prepare_frames(self, run: PipelineRun) -> None:
        for scene in run.scenes:
            scene = self.styled_scene(run, scene)
            existing = {a.kind: a for a in run.artifacts if a.scene_id == scene.id}
            if "shot_frame" in existing and (not scene.end_frame or "shot_end" in existing):
                continue
            references = self.references(run, scene)
            if "shot_frame" not in existing:
                run.active_shot_id, run.media_phase = scene.id, "keyframes"
                self.repository.save_run(run)
                first = self.frame(run, scene, references)
                run.artifacts.append(first)
                self.repository.save_run(run)
            else:
                first = existing["shot_frame"]
            if scene.end_frame and "shot_end" not in existing:
                run.active_shot_id, run.media_phase = scene.id, "keyframes"
                self.repository.save_run(run)
                last = self.frame(
                    run, scene, [("start frame", first.path), *references], ending=True,
                )
                run.artifacts.append(last)
                self.repository.save_run(run)

    def preview_run(self, run: PipelineRun) -> None:
        if any(a.kind == "animatic" for a in run.artifacts):
            return
        self.check_mode(run)
        self._check_video_budget(run)
        self.prepare_media(run)
        self.prepare_frames(run)
        run.active_shot_id, run.media_phase = None, "montage"
        self.repository.save_run(run)
        run.artifacts.append(self.media.animatic(run.id, run.scenes, run.artifacts))
        run.media_phase = None
        self.repository.save_run(run)

    def pending_manual_attempt(self, run: PipelineRun, shot_id: str) -> int | None:
        clips = [a for a in run.artifacts if a.kind == "video_clip" and a.scene_id == shot_id]
        processed = {a.metadata.get("attempt") for a in clips}
        for clip in clips:
            if clip.metadata.get("qc") == "processing":
                return clip.metadata["attempt"]
        return next((a.attempt for a in reversed(run.fal_clip_attempts)
                     if a.manual and a.scene_id == shot_id and a.state != "failed"
                     and a.attempt not in processed), None)

    def uncertain_fal_jobs(self, run: PipelineRun) -> list[dict]:
        jobs = [{"id": f"video:{a.scene_id}:{a.attempt}", "label": f"Клип {a.scene_id}"}
                for a in run.fal_clip_attempts if a.state == "submitting"]
        directory = self.settings.asset_dir / run.id
        for journal in sorted(directory.glob(".*.fal.json")):
            record = FalClipAttempt.model_validate_json(journal.read_text(encoding="utf-8"))
            if record.state == "submitting":
                jobs.append({"id": f"image:{record.scene_id}", "label": record.scene_id})
        return jobs

    def reconcile_fal(self, run: PipelineRun, job_id: str, request_id: str | None) -> None:
        try:
            if job_id.startswith("video:"):
                _, scene_id, attempt = job_id.split(":")
                record = next(a for a in run.fal_clip_attempts
                              if a.scene_id == scene_id and a.attempt == int(attempt))
                journal = None
                endpoint = "minimax/h3-max"
            else:
                name = job_id.removeprefix("image:")
                journal = next(p for p in (self.settings.asset_dir / run.id).glob(".*.fal.json")
                               if p.name == f".{name}.fal.json")
                record = FalClipAttempt.model_validate_json(journal.read_text(encoding="utf-8"))
                endpoint = "minimax/h3-image"
        except (StopIteration, ValueError) as error:
            raise KeyError(job_id) from error
        if record.state != "submitting":
            raise ValueError("Эта попытка уже обработана")
        if request_id:
            url = f"https://queue.fal.run/{endpoint}/requests/{request_id}"
            record.queue_job = FalQueueJob(
                request_id=request_id, response_url=url, status_url=f"{url}/status",
            )
            record.state = "submitted"
        else:
            if journal is None:
                field = "manual_video_seconds" if record.manual else "generated_seconds"
                limit = (self.settings.max_manual_video_seconds if record.manual
                         else self.settings.max_video_seconds)
                # Reuse the original reservation only after the operator confirms that no job exists.
                if getattr(run, field) > limit:
                    raise ValueError("Лимит видео уже исчерпан")
            record.state = "reserved"
        if journal is not None:
            scratch = journal.with_suffix(".tmp")
            scratch.write_text(record.model_dump_json(), encoding="utf-8")
            scratch.replace(journal)
        self.repository.save_run(run)

    def next_manual_attempt(self, run: PipelineRun, shot_id: str) -> int:
        pending = self.pending_manual_attempt(run, shot_id)
        if pending is not None:
            return pending
        attempts = [a.metadata.get("attempt", 0) for a in run.artifacts
                    if a.kind == "video_clip" and a.scene_id == shot_id]
        attempts.extend(a.attempt for a in run.fal_clip_attempts if a.scene_id == shot_id)
        return max(attempts, default=0) + 1

    def _recover_submitted_clips(self, run: PipelineRun) -> None:
        """Save previously paid results before checking the budget for new work."""
        saved = {(a.scene_id, a.metadata.get("attempt")) for a in run.artifacts
                 if a.kind == "video_clip"}
        for record in run.fal_clip_attempts:
            if record.manual or record.state != "submitted" or (
                record.scene_id, record.attempt
            ) in saved:
                continue
            scene = next(s for s in run.scenes if s.id == record.scene_id)
            run.active_shot_id, run.media_phase = scene.id, "generating"
            self.repository.save_run(run)
            clip = self.generate_clip(run, scene, record.attempt, None, None)
            run.artifacts.append(clip)
            self.repository.save_run(run)

    def _check_video_budget(self, run: PipelineRun) -> None:
        """Leave room for all shots, including after a QC rejection or a settings change."""
        clips = {(a.scene_id, a.metadata.get("attempt")): a for a in run.artifacts
                 if a.kind == "video_clip"}
        # Both accepted clips and clips awaiting QC have already been charged.
        covered = {a.scene_id for a in clips.values() if a.metadata.get("qc") in {None, "accepted"}}
        covered.update(a.scene_id for a in run.fal_clip_attempts
                       if not a.manual and a.state != "failed"
                       and (a.scene_id, a.attempt) not in clips)
        needed = sum(scene.id not in covered for scene in run.scenes)
        minimum = run.generated_seconds + needed * self.settings.video_clip_seconds
        if needed and minimum > self.settings.max_video_seconds:
            raise RuntimeError(
                f"Video budget limit reached. This run needs at least {minimum} seconds "
                f"(CC_MAX_VIDEO_SECONDS={self.settings.max_video_seconds})."
            )

    def generate_clip(self, run: PipelineRun, scene: Scene, attempt: int,
                      reference: str | None, ending: str | None, *,
                      manual: bool = False) -> Artifact:
        existing = next((a for a in run.artifacts if a.kind == "video_clip"
                         and a.scene_id == scene.id and a.metadata.get("attempt") == attempt), None)
        if existing:
            return existing
        scene = self.styled_scene(run, scene)
        fal = self.media if isinstance(self.media, LiveMediaProvider) else None
        record = next((a for a in run.fal_clip_attempts
                       if a.scene_id == scene.id and a.attempt == attempt), None)
        if record and fal is None:
            raise ValueError("Для продолжения заказа fal включите LIVE.")
        if record and record.state == "submitted" and not record.queue_job:
            raise RuntimeError("fal submission is unconfirmed. Missing queue job ID.")
        field = "manual_video_seconds" if manual else "generated_seconds"
        limit = self.settings.max_manual_video_seconds if manual else self.settings.max_video_seconds
        # A reserved attempt still needs a paid POST. Polling an existing task is safe.
        if record and record.state == "reserved" and getattr(run, field) > limit:
            raise RuntimeError("Video budget limit reached")
        if record is None:
            if not manual:
                self._check_video_budget(run)
            seconds = self.settings.video_clip_seconds
            charged = getattr(run, field) + seconds
            if charged > limit:
                raise RuntimeError("Video budget limit reached")
            setattr(run, field, charged)
            if fal:
                record = FalClipAttempt(
                    scene_id=scene.id, attempt=attempt, manual=manual, seconds=seconds,
                    resolution=self.settings.fal_resolution.upper(), visual_prompt=scene.visual_prompt,
                )
                run.fal_clip_attempts.append(record)
            self.repository.save_run(run)
        if record and fal:
            def checkpoint() -> None:
                self.repository.save_run(run)

            try:
                clip = fal.video_clip(
                    run.id, scene.model_copy(update={"visual_prompt": record.visual_prompt}),
                    attempt, reference, ending, fal_attempt=record,
                    checkpoint=checkpoint,
                )
            except FalTaskFailed:
                record.state = "failed"
                self.repository.save_run(run)
                raise
            clip.metadata["submitted_visual_prompt"] = record.visual_prompt
            return clip
        return self.media.video_clip(run.id, scene, attempt, reference, ending)

    def render_shots(self, run: PipelineRun) -> None:
        if run.season_id:
            self.prepare_frames(run)
        for scene in run.scenes:
            clips = [a for a in run.artifacts if a.kind == "video_clip" and a.scene_id == scene.id]
            if any(clip.metadata.get("qc") == "accepted" for clip in clips):
                continue
            references = self.references(run, scene)
            keyframe = next((a for a in run.artifacts if a.kind == "shot_frame"
                             and a.scene_id == scene.id), None)
            reference = keyframe.path if keyframe else (references[0][1] if references else None)
            ending = next((a for a in run.artifacts if a.kind == "shot_end"
                           and a.scene_id == scene.id), None)

            # Finish QC on a saved take even if the operator lowered the retry limit.
            first = next((a.metadata["attempt"] for a in clips if not a.metadata.get("qc")), 1)
            last = max(first, self.settings.max_qc_retries + 1)
            for attempt in range(first, last + 1):
                clip = next((a for a in clips if a.metadata["attempt"] == attempt), None)
                if any(a.scene_id == scene.id and a.attempt == attempt and a.state == "failed"
                       for a in run.fal_clip_attempts):
                    continue
                if clip and clip.metadata.get("qc") == "rejected":
                    continue
                if clip is None:
                    run.stage = Stage.VIDEO
                    run.active_shot_id, run.media_phase = scene.id, "generating"
                    clip = self.generate_clip(
                        run, scene, attempt, reference, ending.path if ending else None,
                    )
                    run.artifacts.append(clip)
                    self.repository.save_run(run)
                run.stage = Stage.QUALITY
                run.active_shot_id, run.media_phase = scene.id, "quality"
                self.repository.save_run(run)
                issues = self.quality.inspect(self.styled_scene(run, scene), clip, references)
                clip.metadata["qc"] = "rejected" if issues else "accepted"
                if issues:
                    clip.metadata["issues"] = [issue.model_dump() for issue in issues]
                    scene.visual_prompt += "; fix: " + "; ".join(issue.message for issue in issues)
                self.repository.save_run(run)
                if not issues:
                    break
            else:
                raise RuntimeError(f"Scene {scene.id} failed quality control")
