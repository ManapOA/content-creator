from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, Field


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:12]}"


class RunStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class Stage(StrEnum):
    INGEST = "ingest"
    STORYBOARD = "storyboard"
    LORE = "lore"
    FOCUS_GROUP = "focus_group"
    AUDIO = "audio"
    VIDEO = "video"
    QUALITY = "quality"
    EDIT = "edit"
    COMPLETE = "complete"


class DialogueLine(BaseModel):
    character: str
    text: str
    emotion: str = "neutral"


class Scene(BaseModel):
    id: str = Field(default_factory=lambda: new_id("scene"))
    ordinal: int
    title: str
    narration: str
    visual_prompt: str
    duration_seconds: int = 60
    location: str = "unknown"
    time_of_day: str = "unspecified"
    characters: list[str] = Field(default_factory=list)
    dialogue: list[DialogueLine] = Field(default_factory=list)
    revision: int = 0
    hook: str = ""
    sound_prompt: str = ""
    shots: list[str] = Field(default_factory=list)
    camera: str = ""
    continuity: str = ""
    end_frame: str = ""


class LoreEntity(BaseModel):
    id: str = Field(default_factory=lambda: new_id("lore"))
    project_id: str
    name: str
    kind: str
    description: str
    visual_anchor: str
    wardrobe: str = ""
    expressions: str = ""
    inherited_from: str = ""
    voice_id: str | None = None
    voice_name: str = ""
    voice_description: str = ""
    reference_assets: list[str] = Field(default_factory=list)


class QualityIssue(BaseModel):
    code: str
    message: str
    severity: str = "error"


class StoryboardResult(BaseModel):
    scenes: list[Scene]


class LoreCandidate(BaseModel):
    name: str
    kind: str
    description: str
    visual_anchor: str
    voice_description: str = ""
    wardrobe: str = ""
    expressions: str = ""


class LoreResult(BaseModel):
    entities: list[LoreCandidate]


class FocusReview(BaseModel):
    score: int = Field(ge=1, le=10)
    verdict: str
    revised_scenes: list[Scene]


class QualityResult(BaseModel):
    accepted: bool
    issues: list[QualityIssue] = Field(default_factory=list)


class Artifact(BaseModel):
    kind: str
    path: str
    scene_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class FalQueueJob(BaseModel):
    request_id: str
    status_url: str
    response_url: str


class FalClipAttempt(BaseModel):
    scene_id: str
    attempt: int
    manual: bool
    seconds: int
    resolution: str
    visual_prompt: str
    state: Literal["reserved", "submitting", "submitted", "failed"] = "reserved"
    queue_job: FalQueueJob | None = None
    source_url: str | None = None


class PipelineRun(BaseModel):
    library_id: str = ""
    language: str = "source"
    style_prompt: str = ""
    id: str = Field(default_factory=lambda: new_id("run"))
    mode: Literal["mock", "live"] | None = None
    project_id: str
    title: str
    source_text: str
    status: RunStatus = RunStatus.PENDING
    stage: Stage = Stage.INGEST
    scenes: list[Scene] = Field(default_factory=list)
    artifacts: list[Artifact] = Field(default_factory=list)
    error: str | None = None
    season_id: str | None = None
    generated_seconds: int = 0
    plan_ready: bool = False
    approved: bool = False
    active_shot_id: str | None = None
    media_phase: str | None = None
    manual_video_seconds: int = 0
    fal_clip_attempts: list[FalClipAttempt] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class CreateRunRequest(BaseModel):
    project_id: str = Field(default="default", min_length=1, max_length=120)
    title: str = Field(min_length=1, max_length=200)
    source_text: str = Field(min_length=1, max_length=120_000)


class VoiceAssignment(BaseModel):
    voice_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,100}$")
