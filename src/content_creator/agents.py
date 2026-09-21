from __future__ import annotations

import re
from collections.abc import Iterable

from . import prompts
from .ai import OpenAIRoleEngine
from .models import (
    Artifact,
    DialogueLine,
    FocusReview,
    LoreEntity,
    LoreResult,
    QualityIssue,
    QualityResult,
    Scene,
    StoryboardResult,
)
from .providers import LiveMediaProvider, MockMediaProvider
from .storage import Repository


class ArchivistAgent:
    """Splits source material into coherent, bounded scenes."""

    def __init__(self, target_seconds: int = 70, ai: OpenAIRoleEngine | None = None, max_scenes: int = 12):
        self.target_seconds = target_seconds
        self.ai = ai
        self.max_scenes = max_scenes

    def create_storyboard(self, text: str) -> list[Scene]:
        if self.ai:
            result = self.ai.structured(
                role="Агент 1 — мастер-архивариус", instructions=prompts.ARCHIVIST,
                payload={"source_text": text, "target_scene_seconds": self.target_seconds,
                         "maximum_scenes": self.max_scenes}, output_type=StoryboardResult,
            )
            scenes = result.scenes[:self.max_scenes]
            for index, scene in enumerate(scenes, 1):
                scene.ordinal = index
            return scenes
        blocks = [x.strip() for x in re.split(r"\n\s*\n", text) if x.strip()]
        if not blocks:
            blocks = [text.strip()]
        scenes: list[Scene] = []
        for index, block in enumerate(blocks, 1):
            words = block.split()
            duration = max(10, min(80, round(len(words) / 2.2)))
            dialogue = self._dialogue(block)
            characters = sorted({line.character for line in dialogue})
            scenes.append(Scene(
                ordinal=index,
                title=f"Сцена {index}",
                narration=block,
                visual_prompt=f"Cinematic story scene: {block[:500]}",
                duration_seconds=duration,
                characters=characters,
                dialogue=dialogue,
            ))
        return scenes

    @staticmethod
    def _dialogue(block: str) -> list[DialogueLine]:
        result = []
        for match in re.finditer(r"(?m)^([А-ЯA-ZЁ][\wА-Яа-яЁё -]{1,40}):\s*(.+)$", block):
            result.append(DialogueLine(character=match.group(1).strip(), text=match.group(2).strip()))
        return result


class LorekeeperAgent:
    def __init__(self, repository: Repository, media: MockMediaProvider | LiveMediaProvider,
                 ai: OpenAIRoleEngine | None = None):
        self.repository = repository
        self.media = media
        self.ai = ai

    def synchronize(self, run_id: str, project_id: str, scenes: Iterable[Scene]) -> list[Artifact]:
        existing_items = self.repository.get_lore(project_id)
        existing = {(e.name, e.kind): e for e in existing_items}
        artifacts: list[Artifact] = []
        scene_list = list(scenes)
        if self.ai:
            candidates = self.ai.structured(
                role="Агент 3 — хранитель лора", instructions=prompts.LOREKEEPER,
                payload={"existing_lore": [x.model_dump() for x in existing_items],
                         "scenes": [x.model_dump() for x in scene_list]}, output_type=LoreResult,
            ).entities
        else:
            names = sorted({name for scene in scene_list for name in scene.characters})
            candidates = [type("Candidate", (), {"name": name, "kind": "character",
                "description": f"Персонаж {name}; описание требует уточнения моделью анализа.",
                "visual_anchor": f"character sheet, consistent face, {name}, neutral background"})
                for name in names]
        for candidate in candidates:
            entity = existing.get((candidate.name, candidate.kind)) or LoreEntity(
                project_id=project_id,
                name=candidate.name, kind=candidate.kind, description=candidate.description,
                visual_anchor=candidate.visual_anchor,
                voice_id=f"mock-{re.sub(r'[^a-zа-я0-9]+', '-', candidate.name.lower())}",
            )
            entity = self.repository.upsert_lore(entity)
            if not entity.reference_assets:
                art = self.media.concept_art(run_id, entity)
                entity.reference_assets.append(art.path)
                self.repository.upsert_lore(entity)
                artifacts.append(art)
        return artifacts


class FocusGroupAgent:
    def __init__(self, ai: OpenAIRoleEngine | None = None):
        self.ai = ai

    def review_and_rewrite(self, scenes: list[Scene]) -> list[Scene]:
        if self.ai:
            return self.ai.structured(
                role="Агент 9 — фокус-группа", instructions=prompts.FOCUS_GROUP,
                payload={"scenes": [x.model_dump() for x in scenes]}, output_type=FocusReview,
            ).revised_scenes
        for scene in scenes:
            # Cheap guardrail before expensive media generation.
            if scene.duration_seconds > 75 and not scene.dialogue:
                scene.narration = scene.narration[:1200]
                scene.visual_prompt += ", dynamic camera movement, clear visual beat every 4 seconds"
                scene.duration_seconds = 70
                scene.revision += 1
        return scenes


class AudioAgent:
    def __init__(self, repository: Repository, media: MockMediaProvider | LiveMediaProvider,
                 narrator_voice_id: str = "mock-narrator"):
        self.repository = repository
        self.media = media
        self.narrator_voice_id = narrator_voice_id

    def generate(self, run_id: str, project_id: str, scenes: list[Scene]) -> list[Artifact]:
        lore = {e.name: e for e in self.repository.get_lore(project_id)}
        output = []
        for scene in scenes:
            if scene.narration:
                output.append(self.media.speech(run_id, scene, "Рассказчик", scene.narration,
                                                self.narrator_voice_id))
            for line in scene.dialogue:
                voice = lore.get(line.character)
                voice_id = voice.voice_id if voice and voice.voice_id else "mock-narrator"
                if voice_id.startswith("mock-"):
                    voice_id = self.narrator_voice_id
                output.append(self.media.speech(run_id, scene, line.character, line.text, voice_id))
        return output


class DirectorAgent:
    def __init__(self, media: MockMediaProvider | LiveMediaProvider):
        self.media = media

    def generate(self, run_id: str, scene: Scene, attempt: int, reference: str | None = None) -> Artifact:
        return self.media.video_clip(run_id, scene, attempt, reference)


class QualityAgent:
    def __init__(self, ai: OpenAIRoleEngine | None = None):
        self.ai = ai

    def inspect(self, scene: Scene, clip: Artifact) -> list[QualityIssue]:
        if not self.ai:
            return [] if scene.visual_prompt.strip() else [QualityIssue(
                code="empty_visual", message="Пустой визуальный промпт")]
        preview = clip.metadata.get("preview_path")
        if not preview:
            return [QualityIssue(code="no_preview", message="Нет URL для Vision-проверки")]
        result = self.ai.structured(
            role="Агент 8 — контролёр качества", instructions=prompts.QUALITY,
            payload={"scene": scene.model_dump()}, output_type=QualityResult, vision_url=preview,
        )
        return [] if result.accepted else result.issues


class EditorAgent:
    def __init__(self, media: MockMediaProvider | LiveMediaProvider):
        self.media = media

    def render(self, run_id: str, scenes: list[Scene], artifacts: list[Artifact]) -> Artifact:
        return self.media.render(run_id, scenes, artifacts)
