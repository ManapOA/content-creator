from __future__ import annotations

import re
from collections.abc import Iterable, Iterator

from pydantic import BaseModel, ConfigDict, Field

from . import prompts
from .ai import OpenAIRoleEngine
from .casting import cast, speech_model
from .config import SPEECH_MODEL
from .models import (
    Artifact,
    DialogueLine,
    FocusReview,
    LoreCandidate,
    LoreEntity,
    LoreResult,
    QualityIssue,
    QualityResult,
    Scene,
    StoryboardResult,
    new_id,
)
from .providers import LiveMediaProvider, MockMediaProvider
from .storage import Repository


class ArchivistAgent:
    """Splits source material into coherent, bounded scenes."""

    def __init__(self, target_seconds: int = 70, ai: OpenAIRoleEngine | None = None, max_scenes: int = 12):
        self.target_seconds = target_seconds
        self.ai = ai
        self.max_scenes = max_scenes

    def create_storyboard(self, text: str, context: dict | None = None, *,
                          frame_size: str = "720:1280") -> list[Scene]:
        series = context or {}
        limit = min(self.max_scenes, series.get("maximum_scenes", self.max_scenes))
        if not text.strip():
            raise ValueError("Storyboard source cannot be empty")
        if limit < 1:
            raise ValueError("The storyboard budget must allow at least one shot")

        if self.ai:
            instructions = prompts.EPISODE_ARCHIVIST if context else prompts.ARCHIVIST
            instructions += f" Compose all shots for a {frame_size} pixel frame (width:height)."
            payload = {**series, "source_text": text,
                       "target_scene_seconds": series.get("clip_seconds", self.target_seconds),
                       "maximum_scenes": limit}
            role = "Агент 1 — мастер-архивариус"
            for draft in range(2):
                result = self.ai.structured(
                    role=role,
                    instructions=instructions,
                    payload=payload,
                    output_type=StoryboardResult,
                )
                problem = self._storyboard_problem(
                    result.scenes, limit, require_end_frame=bool(series.get("closing_state")),
                )
                if not problem:
                    return [
                        scene.model_copy(update={"ordinal": index, "id": new_id("scene")})
                        for index, scene in enumerate(result.scenes, 1)
                    ]
                if draft:
                    raise ValueError(f"Storyboard failed after one correction: {problem}")
                instructions += prompts.REPAIR_STORYBOARD
                payload = {**payload, "validation_error": problem}

        blocks = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
        if len(blocks) > limit:
            groups = [
                blocks[index * len(blocks) // limit:(index + 1) * len(blocks) // limit]
                for index in range(limit)
            ]
            blocks = ["\n\n".join(group) for group in groups]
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
    def _storyboard_problem(scenes: list[Scene], limit: int, require_end_frame: bool) -> str | None:
        if not scenes:
            return "Storyboard contains no shots"
        if len(scenes) > limit:
            return f"Storyboard returned {len(scenes)} shots with a maximum of {limit}"
        if any(not scene.visual_prompt.strip() for scene in scenes):
            return "Every shot needs a visual prompt"
        if require_end_frame and not scenes[-1].end_frame.strip():
            return "The last shot needs an end frame showing the episode closing state"
        return None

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

    def synchronize(self, run_id: str, project_id: str, scenes: Iterable[Scene],
                    create_art: bool = True, discover: bool = True,
                    style_prompt: str = "") -> list[Artifact]:
        existing_items = [e for e in self.repository.get_lore(project_id) if e.kind != "narrator"]
        existing = {(e.name, e.kind): e for e in existing_items}
        artifacts: list[Artifact] = []
        scene_list = list(scenes)
        candidates: list[LoreEntity | LoreCandidate] = []
        if not discover:
            names = {name for scene in scene_list for name in [*scene.characters, scene.location]}
            candidates = [entity for entity in existing_items if entity.name in names]
        elif self.ai:
            candidates.extend(self.ai.structured(
                role="Агент 3 — хранитель лора", instructions=prompts.LOREKEEPER,
                payload={"existing_lore": [x.model_dump(include={
                    "name", "kind", "description", "visual_anchor",
                }) for x in existing_items],
                         "scenes": [x.model_dump() for x in scene_list]}, output_type=LoreResult,
            ).entities)
        else:
            names = sorted({name for scene in scene_list for name in scene.characters})
            candidates = [LoreCandidate(
                name=name, kind="character",
                description=f"Персонаж {name}; описание требует уточнения моделью анализа.",
                visual_anchor=f"character sheet, consistent face, {name}, neutral background")
                for name in names]
        if discover:
            # A missing model entry must not drop a recurring speaker or location.
            known = {(c.name, c.kind) for c in candidates}
            for scene in scene_list:
                for name, kind in [*((n, "character") for n in scene.characters),
                                   (scene.location, "location")]:
                    if name and name != "unknown" and (name, kind) not in known:
                        candidates.append(LoreCandidate(name=name, kind=kind, description=name,
                                                        visual_anchor=f"{kind}: {name}"))
                        known.add((name, kind))
        processed = set()
        for candidate in candidates:
            if candidate.kind not in {"character", "location"}:
                continue
            if (candidate.name, candidate.kind) in processed:
                continue
            processed.add((candidate.name, candidate.kind))
            entity = existing.get((candidate.name, candidate.kind)) or LoreEntity(
                project_id=project_id,
                name=candidate.name, kind=candidate.kind, description=candidate.description,
                visual_anchor=(f"{style_prompt}. {candidate.visual_anchor}"
                               if style_prompt else candidate.visual_anchor),
                voice_description=candidate.voice_description,
                wardrobe=candidate.wardrobe, expressions=candidate.expressions,
            )
            entity = self.repository.upsert_lore(entity)
            if create_art and not any(
                self.media.reference_available(path) for path in entity.reference_assets
            ):
                art = self.media.concept_art(run_id, entity)
                entity.reference_assets = [art.path]
                self.repository.upsert_lore(entity)
                artifacts.append(art)
        return artifacts


class ShotReview(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    hook: str
    sound_prompt: str


class EpisodeFocusReview(BaseModel):
    score: int = Field(ge=1, le=10)
    verdict: str
    revised_scenes: list[ShotReview]
    closing_state_preserved: bool


class FocusGroupAgent:
    def __init__(self, ai: OpenAIRoleEngine | None = None):
        self.ai = ai

    def review_and_rewrite(self, scenes: list[Scene], context: dict | None = None) -> list[Scene]:
        if self.ai:
            instructions = prompts.EPISODE_FOCUS_GROUP if context else prompts.FOCUS_GROUP
            review = self.ai.structured(
                role="Агент 9 — фокус-группа", instructions=instructions,
                payload={"scenes": [scene.model_dump() for scene in scenes],
                         "series_context": context},
                output_type=EpisodeFocusReview if context else FocusReview,
            )
            if isinstance(review, EpisodeFocusReview):
                if context and context.get("closing_state") and not review.closing_state_preserved:
                    raise ValueError(
                        f"Storyboard review found a closing-state mismatch: {review.verdict}"
                    )
                if [s.id for s in review.revised_scenes] != [s.id for s in scenes]:
                    return scenes
                return [
                    original.model_copy(update={"hook": update.hook.strip() or original.hook,
                                                "sound_prompt": update.sound_prompt.strip()
                                                or original.sound_prompt})
                    for original, update in zip(scenes, review.revised_scenes, strict=True)
                ]
            revised = review.revised_scenes
            if [scene.id for scene in revised] != [scene.id for scene in scenes]:
                return scenes
            if any(not scene.visual_prompt.strip() for scene in revised):
                return scenes
            return revised
        if context:
            return scenes
        for scene in scenes:
            # Cheap guardrail before expensive media generation.
            if scene.duration_seconds > 75 and not scene.dialogue:
                scene.visual_prompt += ", dynamic camera movement, clear visual beat every 4 seconds"
                scene.duration_seconds = 70
                scene.revision += 1
        return scenes


class AudioAgent:
    def __init__(self, repository: Repository, media: MockMediaProvider | LiveMediaProvider):
        self.repository = repository
        self.media = media

    def generate(self, run_id: str, project_id: str, scenes: list[Scene],
                 existing: list[Artifact] | None = None, language: str = "source") -> Iterator[Artifact]:
        speakers = [line.character for scene in scenes for line in scene.dialogue]
        if not speakers and not any(scene.narration for scene in scenes):
            return
        narrator = cast(self.repository, self.media.settings, project_id, speakers, language)
        lore = {e.name: e for e in self.repository.get_lore(project_id) if e.kind == "character"}
        recordings = [a for a in existing or [] if a.kind == "dialogue_audio"]
        saved = {(a.scene_id, a.metadata.get("line_index")) for a in recordings}
        reusable = {
            (a.scene_id, a.metadata.get("character"), a.metadata.get("text"),
             a.metadata.get("voice_id")): a
            for a in recordings if a.metadata.get("model", SPEECH_MODEL) == speech_model(language)
        }
        for scene in scenes:
            lines = [(line.character, line.text) for line in scene.dialogue]
            if scene.narration:
                lines.insert(0, ("Рассказчик", scene.narration))
            for index, (character, text) in enumerate(lines):
                if (scene.id, index) in saved:
                    continue
                is_narration = index == 0 and bool(scene.narration)
                voice_id = narrator if is_narration else lore[character].voice_id
                if not voice_id:
                    raise ValueError("Озвучка: не назначен голос персонажа.")
                key = (scene.id, character, text, voice_id)
                if previous := reusable.get(key):
                    audio = previous.model_copy(update={
                        "metadata": {**previous.metadata, "reused": True, "character_cost": "0"},
                    })
                else:
                    audio = self.media.speech(run_id, scene, character, text, voice_id, language)
                    audio.metadata["narration"] = is_narration
                    reusable[key] = audio
                audio.metadata["line_index"] = index
                yield audio


class QualityAgent:
    def __init__(self, ai: OpenAIRoleEngine | None = None):
        self.ai = ai

    def inspect(self, scene: Scene, clip: Artifact,
                references: list[tuple[str, str]] | None = None) -> list[QualityIssue]:
        if not self.ai:
            return [] if scene.visual_prompt.strip() else [QualityIssue(
                code="empty_visual", message="Пустой визуальный промпт")]
        preview = clip.metadata.get("preview_paths") or clip.metadata.get("preview_path")
        if not preview:
            return [QualityIssue(code="no_preview", message="Нет URL для Vision-проверки")]
        refs = references or []
        frames = [preview] if isinstance(preview, str) else preview
        result = self.ai.structured(
            role="Агент 8 — контролёр качества", instructions=prompts.QUALITY + """
            The first images are labeled reference sheets in reference_order, followed by
            ordered video frames. Compare the frames to the sheets and to each other.
            Reject identity drift, face swaps, unexplained hair/clothing or location changes.
            Allow changes in pose, expression, perspective and story-directed outfit changes.
            Do not interpret a reference sheet layout as part of the video.""",
            payload={"scene": scene.model_dump(), "reference_order": [name for name, _ in refs]},
            output_type=QualityResult, vision_url=[path for _, path in refs] + frames,
        )
        return [] if result.accepted else (result.issues or [QualityIssue(
            code="rejected", message="The visual reviewer rejected this shot"
        )])


class EditorAgent:
    def __init__(self, media: MockMediaProvider | LiveMediaProvider):
        self.media = media

    def render(self, run_id: str, scenes: list[Scene], artifacts: list[Artifact],
               output_name: str = "final_video") -> Artifact:
        return self.media.render(run_id, scenes, artifacts, output_name)
