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
from .models import PipelineRun, RunStatus, Stage
from .providers import build_media_provider
from .storage import Repository


class PipelineOrchestrator:
    """Coordinates agents and persists after each boundary for safe restarts."""

    def __init__(self, settings: Settings, repository: Repository | None = None):
        settings.ensure_directories()
        self.settings = settings
        self.repository = repository or Repository(settings.database_path)
        media = build_media_provider(settings)
        ai = OpenAIRoleEngine(settings) if settings.mode == "live" else None
        self.archivist = ArchivistAgent(settings.scene_target_seconds, ai, settings.max_scenes)
        self.lorekeeper = LorekeeperAgent(self.repository, media, ai)
        self.focus_group = FocusGroupAgent(ai)
        narrator = settings.elevenlabs_narrator_voice_id or "mock-narrator"
        self.audio = AudioAgent(self.repository, media, narrator)
        self.director = DirectorAgent(media)
        self.quality = QualityAgent(ai)
        self.editor = EditorAgent(media)

    def create_run(self, project_id: str, title: str, source_text: str) -> PipelineRun:
        return self.repository.save_run(PipelineRun(
            project_id=project_id, title=title, source_text=source_text
        ))

    def execute(self, run_id: str) -> PipelineRun:
        run = self.repository.get_run(run_id)
        if not run:
            raise KeyError(f"Run {run_id} not found")
        if run.status == RunStatus.COMPLETED:
            return run

        run.status = RunStatus.RUNNING
        self.repository.save_run(run)
        try:
            run.stage = Stage.STORYBOARD
            run.scenes = self.archivist.create_storyboard(run.source_text)
            self.repository.save_run(run)

            run.stage = Stage.LORE
            run.artifacts.extend(self.lorekeeper.synchronize(run.id, run.project_id, run.scenes))
            self.repository.save_run(run)

            run.stage = Stage.FOCUS_GROUP
            run.scenes = self.focus_group.review_and_rewrite(run.scenes)
            self.repository.save_run(run)

            run.stage = Stage.AUDIO
            if self.settings.enable_audio:
                run.artifacts.extend(self.audio.generate(run.id, run.project_id, run.scenes))
            self.repository.save_run(run)

            run.stage = Stage.VIDEO
            if not self.settings.enable_video:
                run.stage = Stage.COMPLETE
                run.status = RunStatus.COMPLETED
                return self.repository.save_run(run)
            generated_seconds = 0
            for scene in run.scenes:
                accepted = False
                for attempt in range(1, self.settings.max_qc_retries + 2):
                    if generated_seconds + self.settings.video_clip_seconds > self.settings.max_video_seconds:
                        raise RuntimeError("Video budget limit reached (CC_MAX_VIDEO_SECONDS)")
                    references = [a.metadata.get("source_url") or a.path for a in run.artifacts
                                  if a.kind == "concept_art"]
                    if not references:
                        references = [path for entity in self.repository.get_lore(run.project_id)
                                      if entity.name in scene.characters
                                      for path in entity.reference_assets]
                    clip = self.director.generate(run.id, scene, attempt,
                                                  references[0] if references else None)
                    generated_seconds += self.settings.video_clip_seconds
                    run.artifacts.append(clip)
                    run.stage = Stage.QUALITY
                    issues = self.quality.inspect(scene, clip)
                    if not issues:
                        clip.metadata["qc"] = "accepted"
                        accepted = True
                        break
                    clip.metadata["qc"] = "rejected"
                    clip.metadata["issues"] = [i.model_dump() for i in issues]
                    scene.visual_prompt += "; fix: " + "; ".join(i.message for i in issues)
                    run.stage = Stage.VIDEO
                    self.repository.save_run(run)
                if not accepted:
                    raise RuntimeError(f"Scene {scene.id} failed quality control")
            self.repository.save_run(run)

            run.stage = Stage.EDIT
            run.artifacts.append(self.editor.render(run.id, run.scenes, run.artifacts))
            run.stage = Stage.COMPLETE
            run.status = RunStatus.COMPLETED
            return self.repository.save_run(run)
        except Exception as exc:
            run.status = RunStatus.FAILED
            run.error = f"{type(exc).__name__}: {exc}"
            self.repository.save_run(run)
            raise
