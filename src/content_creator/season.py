from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Literal

import httpx
from pydantic import BaseModel, Field, field_validator

from .casting import LANGUAGES, Language, cast
from .errors import public_pipeline_error
from .models import Artifact, DialogueLine, PipelineRun, RunStatus, new_id
from .styles import AnimationStyle

if TYPE_CHECKING:
    from .orchestrator import PipelineOrchestrator


class CreateSeasonRequest(BaseModel):
    library_from: str = Field(default="", max_length=100)
    language: Language = "source"
    animation_style: AnimationStyle = AnimationStyle.AUTO
    title: str = Field(min_length=1, max_length=200)
    source_text: str = Field(min_length=1, max_length=120_000)
    episode_count: int = Field(default=3, ge=1, le=12)

    @field_validator("title", "source_text", mode="before")
    @classmethod
    def strip_text(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class RegenerateShotRequest(BaseModel):
    note: str = Field(default="", max_length=700)


class EditShotRequest(BaseModel):
    narration: str = Field(max_length=5000)
    visual_prompt: str = Field(min_length=1, max_length=4000)
    end_frame: str = Field(max_length=4000)
    dialogue_text: str = Field(max_length=5000)


class EpisodeOutline(BaseModel):
    title: str
    purpose: str
    closing_state: str
    last_source_block: int | None = None


class SeasonOutline(BaseModel):
    art_direction: str = ""
    bible: str
    episodes: list[EpisodeOutline]


class Season(BaseModel):
    library_from: str = ""
    library_id: str = ""
    art_direction: str = ""
    language: Language = "source"
    translation_progress: list[str] = Field(default_factory=list)
    cast_warning: str = ""
    animation_style: AnimationStyle = AnimationStyle.AUTO
    id: str = Field(default_factory=lambda: new_id("season"))
    mode: Literal["mock", "live", "mixed"] | None = None
    title: str
    source_text: str
    episode_count: int
    status: str = "pending"
    bible: str = ""
    outline: list[EpisodeOutline] = Field(default_factory=list)
    planned_sources: list[str] = Field(default_factory=list)
    episode_ids: list[str] = Field(default_factory=list)
    error: str | None = None


class Translation(BaseModel):
    text: str = Field(min_length=1)


def translation_chunks(text: str, limit: int = 8000) -> Iterator[str]:
    while len(text) > limit:
        cut = text.rfind("\n", limit // 2, limit)
        if cut < 0:
            cut = text.rfind(" ", limit // 2, limit)
        cut = cut + 1 if cut >= 0 else limit
        yield text[:cut]
        text = text[cut:]
    if text.strip():
        yield text


_EPISODE_SEPARATOR = re.compile(r"(?m)^[ \t]*---[ \t]*\r?$")
_CHAPTER_START = re.compile(r"(?im)^(?=(?:глава|chapter|часть|part)\s+\S)")


def episode_sources(text: str, count: int) -> list[str]:
    if _EPISODE_SEPARATOR.search(text):
        parts = [part.strip() for part in _EPISODE_SEPARATOR.split(text)]
        if len(parts) != count or not all(parts):
            raise ValueError("Separate the requested number of nonempty episodes with lines containing ---")
        return parts
    chapter_parts = _CHAPTER_START.split(text)
    chapter_parts = [part.strip() for part in chapter_parts if part.strip()]
    if len(chapter_parts) == count:
        return chapter_parts

    parts = re.split(r"\n\s*\n|(?<=[.!?…])\s+", text.strip())
    parts = [part.strip() for part in parts if part.strip()]
    if len(parts) < count:
        raise ValueError(f"Provide at least {count} sentences or separate paragraphs")
    return [
        "\n\n".join(parts[index * len(parts) // count:(index + 1) * len(parts) // count])
        for index in range(count)
    ]


def _mock_outline(sources: list[str]) -> list[EpisodeOutline]:
    return [
        EpisodeOutline(title=f"Episode {index}", purpose=source[:240], closing_state=source[-240:])
        for index, source in enumerate(sources, 1)
    ]


class SeasonPipeline:
    def __init__(self, pipeline: PipelineOrchestrator):
        self.pipeline = pipeline
        self.repository = pipeline.repository

    def _legacy_mode(self, season: Season) -> Literal["mock", "live", "mixed"] | None:
        # Check every episode before resuming. A later episode can hold the only
        # evidence of a pending paid job, or a different generation mode.
        modes: set[Literal["mock", "live"]] = set()
        for run in self.repository.episode_runs(season.episode_ids):
            try:
                mode = self.pipeline.run_mode(run)
            except ValueError:
                return "mixed"
            if mode:
                modes.add(mode)
        if len(modes) > 1:
            return "mixed"
        if modes:
            return modes.pop()
        if season.bible:
            return "live"
        if season.planned_sources and season.outline:
            return "mock" if season.outline == _mock_outline(season.planned_sources) else "live"
        return None

    def require_mode(self, season: Season) -> None:
        if season.mode == "mixed":
            raise ValueError("В сезоне есть тестовые и реальные файлы. Доступен только просмотр.")
        if season.mode is not None and season.mode != self.pipeline.settings.mode:
            raise ValueError(f"Чтобы продолжить сезон, запустите студию с CC_MODE={season.mode}")

    def get(self, season_id: str, *, for_update: bool = False) -> Season | None:
        payload = self.repository.get_season(season_id)
        if not payload:
            return None
        season = Season.model_validate_json(payload)
        if season.mode is None:
            season.mode = self._legacy_mode(season)
        if for_update:
            self.require_mode(season)
            season.mode = self.pipeline.settings.mode
        return season

    def save(self, season: Season) -> Season:
        self.repository.save_season(season.id, season.model_dump_json())
        return season

    def create(self, request: CreateSeasonRequest) -> Season:
        episode_sources(request.source_text, request.episode_count)
        season = Season(mode=self.pipeline.settings.mode, **request.model_dump())
        season.library_id = season.id
        if request.library_from:
            parent = self.get(request.library_from)
            if not parent or parent.mode != season.mode or parent.status not in {
                "planned", "preview_ready", "completed",
            }:
                raise ValueError("Выберите готовую библиотеку в текущем режиме студии.")
            season.library_id = parent.library_id or parent.id
            season.animation_style = parent.animation_style
            season.art_direction = parent.art_direction
            # Snapshot assignments, sharing only the immutable files on disk.
            for entity in self.repository.get_lore(parent.id):
                self.repository.upsert_lore(entity.model_copy(update={
                    "id": new_id("lore"), "project_id": season.id, "inherited_from": parent.id,
                }))
        return self.save(season)

    def library_context(self, season: Season) -> list[dict]:
        return [e.model_dump(include={"kind", "name", "visual_anchor", "wardrobe", "expressions"})
                for e in self.repository.get_lore(season.id) if e.kind != "narrator"]

    def translate(self, season: Season, sources: list[str]) -> list[str]:
        ai = self.pipeline.archivist.ai
        if not ai or season.language == "source":
            return sources
        result = []
        parts = season.translation_progress
        index = 0
        for source in sources:
            start = index
            for chunk in translation_chunks(source):
                if index == len(parts):
                    translation = ai.structured(
                        role="Literary translator",
                        instructions=(
                            f"Translate the entire excerpt into {LANGUAGES[season.language]} "
                            f"({season.language}). Do not summarize, omit or add events. "
                            "Preserve paragraphs, dialogue, tone and consistent names. "
                            "Use previous_translation only as context. Return only the translated excerpt."
                        ),
                        payload={"excerpt": chunk, "previous_translation": parts[-1][-800:] if parts else ""},
                        output_type=Translation,
                    )
                    if not translation.text.strip():
                        raise ValueError("Empty translation")
                    parts.append(translation.text.strip())
                    self.save(season)
                index += 1
            result.append("\n".join(parts[start:index]))
        return result

    def plan(self, season_id: str) -> Season:
        season = self.get(season_id, for_update=True)
        if season is None:
            raise KeyError(season_id)
        if season.status in {"planned", "previewing", "preview_failed", "preview_ready", "rendering", "render_failed", "completed"}:
            return season
        season.status, season.error = "planning", None
        self.save(season)
        try:
            if self.pipeline.archivist.max_scenes < 1:
                raise ValueError("Video budget limit cannot accommodate one shot")
            sources = season.planned_sources or episode_sources(season.source_text, season.episode_count)
            ai = self.pipeline.archivist.ai
            if not season.outline:
                if ai:
                    sources = self.translate(season, sources)
                    blocks = [part.strip() for part in re.split(r"\n\s*\n", season.source_text)
                              if part.strip()]
                    has_boundaries = (_EPISODE_SEPARATOR.search(season.source_text)
                                      or _CHAPTER_START.search(season.source_text))
                    use_blocks = (season.language == "source" and not has_boundaries
                                  and season.episode_count <= len(blocks) <= 200)
                    outline = ai.structured(
                        role="Series showrunner",
                        instructions=(
                            "Adapt this work faithfully into a continuous mini-series. Write a "
                            "shared canon for characters, places, chronology and visual style. "
                            "Follow animation_style when provided. Describe a single consistent "
                            "art_direction in English (medium, palette, line work, lighting). "
                            "Use exact library names and identity traits for matching characters "
                            "and places, but never add unrelated library items to the story. Give "
                            "one outline in source order per supplied episode excerpt, including "
                            "the actual closing state of characters, wardrobe, props and locations. "
                            "Preserve names and source language. Do not invent events. "
                            "If source_blocks is provided, use their numbered order to choose "
                            "dramatic episode endings. Return each last_source_block as its 1-based "
                            "index, strictly increasing and ending at the final supplied block. "
                            "If episode_sources is provided instead, keep those exact divisions."
                        ),
                        payload={
                            "language": LANGUAGES[season.language],
                            "animation_style": season.art_direction or season.animation_style.prompt,
                            "library": self.library_context(season),
                            "title": season.title, "episode_count": season.episode_count,
                            **({"source_blocks": dict(enumerate(blocks, 1))} if use_blocks
                               else {"episode_sources": sources}),
                        },
                        output_type=SeasonOutline,
                    )
                    if len(outline.episodes) != len(sources):
                        raise ValueError("Season plan must contain one outline for each source excerpt")
                    if use_blocks:
                        sources = []
                        start = 0
                        for entry in outline.episodes:
                            end = entry.last_source_block
                            if end is None or not start < end <= len(blocks):
                                raise ValueError("Invalid episode boundaries. Use explicit --- separators.")
                            sources.append("\n\n".join(blocks[start:end]))
                            start = end
                        if start != len(blocks):
                            raise ValueError("Invalid episode boundaries. Use explicit --- separators.")
                    season.bible, season.outline = outline.bible, outline.episodes
                    if not season.art_direction:
                        season.art_direction = outline.art_direction
                else:
                    season.outline = _mock_outline(sources)
                season.planned_sources = sources
                season.translation_progress.clear()
                season.episode_ids = [new_id("run") for _ in sources]
                self.save(season)

            for index, (source, episode, run_id) in enumerate(
                zip(sources, season.outline, season.episode_ids, strict=True)
            ):
                run = self.repository.get_run(run_id)
                if not run:
                    run = self.repository.save_run(PipelineRun(
                        id=run_id, season_id=season.id, project_id=season.id,
                        library_id=season.library_id or season.id,
                        mode=self.pipeline.settings.mode,
                        title=episode.title, source_text=source,
                        language=season.language,
                        style_prompt=". ".join(filter(None, [season.animation_style.prompt,
                                                             season.art_direction])),
                    ))
                if not run.plan_ready:
                    previous = season.outline[index - 1].closing_state if index else ""
                    self.pipeline.plan_run(run, {
                        "language": LANGUAGES[season.language],
                        "animation_style": run.style_prompt,
                        "library": self.library_context(season),
                        "series_bible": season.bible, "episode_number": index + 1,
                        "purpose": episode.purpose, "opening_state": previous,
                        "closing_state": episode.closing_state,
                    })
            try:
                self.prepare_voices(season)
            except (ValueError, httpx.HTTPError) as error:
                # Keep the script downloadable even if the voice catalog is unavailable.
                season.cast_warning = public_pipeline_error(error)
            season.status = "planned"
        except Exception as error:
            season.status, season.error = "plan_failed", public_pipeline_error(error)
            self.save(season)
            raise
        return self.save(season)

    def prepare_voices(self, season: Season) -> None:
        settings = self.pipeline.settings
        if settings.enable_audio and settings.enable_video:
            runs = self.repository.episode_runs(season.episode_ids)
            speakers = [line.character for run in runs for scene in run.scenes for line in scene.dialogue]
            try:
                cast(self.repository, settings, season.id, speakers, season.language)
            except Exception as error:
                if season.status != "planning":
                    season.cast_warning = public_pipeline_error(error)
                    self.save(season)
                raise
            season.cast_warning = ""

    def edit_shot(self, season_id: str, run_id: str, shot_id: str,
                  edit: EditShotRequest) -> PipelineRun:
        season = self.get(season_id, for_update=True)
        run = self.repository.get_run(run_id)
        if season is None or run_id not in season.episode_ids or run is None:
            raise KeyError(run_id)
        if season.status != "planned":
            raise ValueError("Редактировать планы можно до подготовки аниматика или видео")
        shot = next((shot for shot in run.scenes if shot.id == shot_id), None)
        if shot is None:
            raise KeyError(shot_id)
        narration, visual, ending = (edit.narration.strip(), edit.visual_prompt.strip(),
                                     edit.end_frame.strip())
        if not visual:
            raise ValueError("Описание кадра обязательно")
        if shot is run.scenes[-1] and shot.end_frame and not ending:
            raise ValueError("Сохраните описание финального кадра")
        dialogue = []
        for line in filter(str.strip, edit.dialogue_text.splitlines()):
            speaker, _, speech = line.partition(":")
            if not speaker.strip() or not speech.strip():
                raise ValueError("Запишите реплики в формате «Имя: текст»")
            if speaker.strip() not in shot.characters:
                raise ValueError("Используйте имя персонажа из этого плана")
            dialogue.append(DialogueLine(character=speaker.strip(), text=speech.strip()))
        shot.narration, shot.visual_prompt, shot.end_frame = narration, visual, ending
        shot.dialogue = dialogue
        return self.repository.save_run(run)

    def preview(self, season_id: str) -> Season:
        season = self.get(season_id, for_update=True)
        if season is None:
            raise KeyError(season_id)
        if season.status == "preview_ready":
            return season
        if season.status not in {"planned", "previewing", "preview_failed"}:
            raise ValueError("Plan the season before creating an animatic")
        if not self.pipeline.settings.enable_video:
            raise ValueError("Enable video to prepare storyboard images")
        self.prepare_voices(season)
        season.status, season.error = "previewing", None
        self.save(season)
        try:
            for run_id in season.episode_ids:
                run = self.repository.get_run(run_id)
                if run is None:
                    raise KeyError(run_id)
                self.pipeline.preview_run(run)
            season.status = "preview_ready"
        except Exception as error:
            season.status, season.error = "preview_failed", public_pipeline_error(error)
            self.save(season)
            raise
        return self.save(season)

    def render(self, season_id: str) -> Season:
        season = self.get(season_id, for_update=True)
        if season is None:
            raise KeyError(season_id)
        if season.status == "completed":
            return season
        if season.status not in {"planned", "preview_ready", "rendering", "render_failed"}:
            raise ValueError("Plan the season before rendering")
        if not self.pipeline.settings.enable_video:
            raise ValueError("Enable video to render the season")
        self.prepare_voices(season)
        season.status, season.error = "rendering", None
        self.save(season)
        try:
            for run_id in season.episode_ids:
                self.pipeline.execute(run_id)
            season.status = "completed"
        except Exception as error:
            season.status, season.error = "render_failed", public_pipeline_error(error)
            self.save(season)
            raise
        return self.save(season)

    def reviewable_episode(
        self, season_id: str, run_id: str, *, for_update: bool = False,
    ) -> PipelineRun:
        season = self.get(season_id, for_update=for_update)
        if season is None or run_id not in season.episode_ids:
            raise KeyError(run_id)
        run = self.repository.get_run(run_id)
        if run is None:
            raise KeyError(run_id)
        if run.status != RunStatus.COMPLETED or not any(
            artifact.kind == "final_video" for artifact in run.artifacts
        ):
            raise ValueError("Готовый эпизод ещё не собран")
        return run

    def approve(self, season_id: str, run_id: str) -> PipelineRun:
        run = self.reviewable_episode(season_id, run_id, for_update=True)
        if run.approved:
            return run
        if any(
            self.pipeline.pending_manual_attempt(run, shot.id) is not None for shot in run.scenes
        ):
            raise ValueError("Завершите незаконченный дубль перед утверждением эпизода")
        if any(
            artifact.kind == "video_clip" and artifact.metadata.get("qc") == "candidate"
            for artifact in run.artifacts
        ):
            raise ValueError("Выберите дубль или оставьте текущий перед утверждением эпизода")
        run.approved = True
        return self.repository.save_run(run)

    def check_regeneration(self, run: PipelineRun, shot_id: str) -> None:
        if not any(shot.id == shot_id for shot in run.scenes):
            raise KeyError(shot_id)
        if run.approved:
            raise ValueError("Эпизод уже утверждён")
        settings = self.pipeline.settings
        if not settings.enable_video:
            raise ValueError("Генерация видео отключена")
        if self.pipeline.pending_manual_attempt(run, shot_id) is not None:
            return
        if run.manual_video_seconds + settings.video_clip_seconds > settings.max_manual_video_seconds:
            raise ValueError("Лимит ручных перегенераций на эпизод исчерпан")

    def check_take_selection(self, run: PipelineRun, shot_id: str, attempt: int) -> Artifact:
        if run.approved:
            raise ValueError("Эпизод уже утверждён")
        clip = next((
            artifact for artifact in run.artifacts
            if artifact.kind == "video_clip" and artifact.scene_id == shot_id
            and artifact.metadata.get("attempt") == attempt
        ), None)
        if clip is None or not any(shot.id == shot_id for shot in run.scenes):
            raise KeyError((shot_id, attempt))
        if clip.metadata.get("qc") not in {"candidate", "accepted", "replaced"}:
            raise ValueError("Этот дубль недоступен для монтажа")
        return clip

    def discard_take(
        self, season_id: str, run_id: str, shot_id: str, attempt: int,
    ) -> PipelineRun:
        run = self.reviewable_episode(season_id, run_id, for_update=True)
        clip = self.check_take_selection(run, shot_id, attempt)
        status = clip.metadata["qc"]
        if status == "replaced":
            return run
        if status != "candidate":
            raise ValueError("Отклонить можно только дубль, который ещё не выбран")
        clip.metadata["qc"] = "replaced"
        run.error = None
        return self.repository.save_run(run)

    @contextmanager
    def _review_activity(
        self, run: PipelineRun, shot_id: str, phase: str,
    ) -> Iterator[None]:
        run.error = None
        run.active_shot_id, run.media_phase = shot_id, phase
        self.repository.save_run(run)
        try:
            yield
        except Exception as error:
            run.error = public_pipeline_error(error)
            raise
        finally:
            run.active_shot_id, run.media_phase = None, None
            self.repository.save_run(run)

    def regenerate(self, season_id: str, run_id: str, shot_id: str, note: str) -> PipelineRun:
        run = self.reviewable_episode(season_id, run_id, for_update=True)
        self.check_regeneration(run, shot_id)
        shot = next(shot for shot in run.scenes if shot.id == shot_id)
        frames = {
            artifact.kind: artifact.path for artifact in run.artifacts
            if artifact.scene_id == shot_id and artifact.kind in {"shot_frame", "shot_end"}
        }
        attempt = self.pipeline.next_manual_attempt(run, shot_id)
        prompt = shot.visual_prompt
        if note.strip():
            prompt += f"\nDirector's correction: {note.strip()}"
        revised = shot.model_copy(update={"visual_prompt": prompt})

        with self._review_activity(run, shot_id, "regenerating"):
            clip = self.pipeline.generate_clip(
                run, revised, attempt, frames.get("shot_frame"), frames.get("shot_end"),
                manual=True,
            )
            clip.metadata["qc"] = "processing"
            if clip not in run.artifacts:
                run.artifacts.append(clip)
            run.media_phase = "quality"
            self.repository.save_run(run)
            submitted = clip.metadata.get("submitted_visual_prompt", clip.metadata.get("prompt", prompt))
            submitted_scene = shot.model_copy(update={"visual_prompt": submitted})
            issues = self.pipeline.quality.inspect(submitted_scene, clip, self.pipeline.references(run, shot))
            if issues:
                clip.metadata.update(qc="rejected", issues=[issue.model_dump() for issue in issues])
                raise RuntimeError("Новый дубль не прошёл проверку. Текущий монтаж доступен.")
            clip.metadata["qc"] = "candidate"
        return run

    def select_take(
        self, season_id: str, run_id: str, shot_id: str, attempt: int,
    ) -> PipelineRun:
        run = self.reviewable_episode(season_id, run_id, for_update=True)
        chosen = self.check_take_selection(run, shot_id, attempt)
        if chosen.metadata.get("qc") == "accepted":
            return run
        editorial = [
            artifact for artifact in run.artifacts
            if artifact.kind != "final_video"
            and not (artifact.kind == "video_clip" and artifact.scene_id == shot_id)
        ]
        selected = chosen.model_copy(update={"metadata": {**chosen.metadata, "qc": "accepted"}})
        with self._review_activity(run, shot_id, "montage"):
            final = self.pipeline.editor.render(
                run.id, run.scenes, [*editorial, selected], output_name=new_id("episode"),
            )
            for clip in run.artifacts:
                if clip.kind == "video_clip" and clip.scene_id == shot_id:
                    if clip is chosen:
                        clip.metadata["qc"] = "accepted"
                    elif clip.metadata.get("qc") in {"accepted", "candidate"}:
                        clip.metadata["qc"] = "replaced"
            run.artifacts = [artifact for artifact in run.artifacts if artifact.kind != "final_video"]
            run.artifacts.append(final)
        return run
