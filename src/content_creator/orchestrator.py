from __future__ import annotations

from .agents import (
    ArchivistAgent,
    AudioAgent,
    DirectorAgent,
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
        self.archivist = ArchivistAgent(settings.scene_target_seconds, ai, settings.max_scenes)
        self.lorekeeper = LorekeeperAgent(self.repository, media, ai)
        self.focus_group = FocusGroupAgent(ai)
        narrator = settings.elevenlabs_narrator_voice_id or "mock-narrator"
        self.audio = AudioAgent(self.repository, media, narrator)
        self.director = DirectorAgent(media)
        self.quality = QualityAgent(ai if settings.vision_provider != "local" else None)
        self.editor = EditorAgent(media)

    def create_run(self, project_id: str, title: str, source_text: str) -> PipelineRun:
        return self.repository.save_run(PipelineRun(
            project_id=project_id, title=title, source_text=source_text
        ))

    def plan_run(self, run: PipelineRun, context: dict | None = None) -> PipelineRun:
        run.stage = Stage.STORYBOARD
        if context:
            clip_seconds = self.settings.video_clip_seconds
            capacity = min(self.settings.max_scenes, self.settings.max_video_seconds // clip_seconds)
            if not capacity:
                raise ValueError("The episode video budget cannot accommodate one shot")
            context = {**context, "clip_seconds": clip_seconds,
                       "maximum_scenes": capacity, "target_shots": min(12, capacity)}
        scenes = self.archivist.create_storyboard(run.source_text, context)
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
            self.lorekeeper.synchronize(run.id, run.project_id, run.scenes, create_art=False)
        run.plan_ready = True
        return self.repository.save_run(run)

    def execute(self, run_id: str) -> PipelineRun:
        run = self.repository.get_run(run_id)
        if not run:
            raise KeyError(f"Run {run_id} not found")
        if run.status == RunStatus.COMPLETED:
            return run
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
        if run.stage == Stage.AUDIO:
            if self.settings.enable_audio:
                for audio in self.audio.generate(
                    run.id, run.project_id, run.scenes, run.artifacts,
                ):
                    run.artifacts.append(audio)
                    self.repository.save_run(run)
            run.stage = Stage.VIDEO
            self.repository.save_run(run)

    def prepare_frames(self, run: PipelineRun) -> None:
        lore = self.repository.get_lore(run.project_id)
        for scene in run.scenes:
            existing = {a.kind: a for a in run.artifacts if a.scene_id == scene.id}
            references = [
                (entity.name, path) for entity in lore
                for name in [*scene.characters, scene.location] if entity.name == name
                for path in [next((item for item in entity.reference_assets
                                   if self.media.reference_available(item)), None)]
                if path is not None
            ]
            if "shot_frame" not in existing:
                run.active_shot_id, run.media_phase = scene.id, "keyframes"
                self.repository.save_run(run)
                first = self.media.shot_frame(run.id, scene, references)
                run.artifacts.append(first)
                self.repository.save_run(run)
            else:
                first = existing["shot_frame"]
            if (self.settings.video_provider == "fal" and scene.end_frame
                    and "shot_end" not in existing):
                run.active_shot_id, run.media_phase = scene.id, "keyframes"
                self.repository.save_run(run)
                last = self.media.shot_frame(
                    run.id, scene, [("start frame", first.path), *references], ending=True,
                )
                run.artifacts.append(last)
                self.repository.save_run(run)

    def preview_run(self, run: PipelineRun) -> None:
        if any(a.kind == "animatic" for a in run.artifacts):
            return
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

    def generate_clip(self, run: PipelineRun, scene: Scene, attempt: int,
                      reference: str | None, ending: str | None, *,
                      manual: bool = False) -> Artifact:
        existing = next((a for a in run.artifacts if a.kind == "video_clip"
                         and a.scene_id == scene.id and a.metadata.get("attempt") == attempt), None)
        if existing:
            return existing
        durable = isinstance(self.media, LiveMediaProvider) and self.settings.video_provider == "fal"
        record = next((a for a in run.fal_clip_attempts
                       if a.scene_id == scene.id and a.attempt == attempt), None)
        if record and not durable:
            raise ValueError("Restore the fal profile to resume this video request")
        if record is None:
            seconds = self.settings.video_clip_seconds
            field = "manual_video_seconds" if manual else "generated_seconds"
            limit = self.settings.max_manual_video_seconds if manual else self.settings.max_video_seconds
            charged = getattr(run, field) + seconds
            if charged > limit:
                raise RuntimeError("Video budget limit reached")
            setattr(run, field, charged)
            if durable:
                record = FalClipAttempt(
                    scene_id=scene.id, attempt=attempt, manual=manual, seconds=seconds,
                    resolution=self.settings.fal_resolution.upper(), visual_prompt=scene.visual_prompt,
                )
                run.fal_clip_attempts.append(record)
            self.repository.save_run(run)
        if record:
            try:
                clip = self.media.video_clip(
                    run.id, scene.model_copy(update={"visual_prompt": record.visual_prompt}),
                    attempt, reference, ending, fal_attempt=record,
                    checkpoint=lambda: self.repository.save_run(run),
                )
            except FalTaskFailed:
                record.state = "failed"
                self.repository.save_run(run)
                raise
            clip.metadata["submitted_visual_prompt"] = record.visual_prompt
            return clip
        return self.director.generate(run.id, scene, attempt, reference, ending)

    def render_shots(self, run: PipelineRun) -> None:
        if run.season_id:
            self.prepare_frames(run)
        lore = self.repository.get_lore(run.project_id)
        for scene in run.scenes:
            clips = [a for a in run.artifacts if a.kind == "video_clip" and a.scene_id == scene.id]
            if any(clip.metadata.get("qc") == "accepted" for clip in clips):
                continue
            references = [
                (entity.name, path) for entity in lore
                if entity.name in [*scene.characters, scene.location]
                for path in entity.reference_assets[:1]
            ]
            keyframe = next((a for a in run.artifacts if a.kind == "shot_frame"
                             and a.scene_id == scene.id), None)
            reference = keyframe.path if keyframe else (references[0][1] if references else None)
            ending = next((a for a in run.artifacts if a.kind == "shot_end"
                           and a.scene_id == scene.id), None)

            for attempt in range(1, self.settings.max_qc_retries + 2):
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
                issues = self.quality.inspect(scene, clip)
                clip.metadata["qc"] = "rejected" if issues else "accepted"
                if issues:
                    clip.metadata["issues"] = [issue.model_dump() for issue in issues]
                    scene.visual_prompt += "; fix: " + "; ".join(issue.message for issue in issues)
                self.repository.save_run(run)
                if not issues:
                    break
            else:
                raise RuntimeError(f"Scene {scene.id} failed quality control")
