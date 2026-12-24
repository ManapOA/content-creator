import shutil
from pathlib import Path
from typing import Literal, TypedDict

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ASTRA_MODEL = "gpt-6.3-astra"
SPEECH_MODEL = "eleven_multilingual_v2"


class Diagnostics(TypedDict):
    mode: str
    models: dict[str, str]
    ready: bool
    checks: dict[str, bool]
    missing: list[str]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="CC_", env_file=".env", env_file_encoding="utf-8-sig",
        extra="ignore", hide_input_in_errors=True,
    )

    database_path: Path = Path("data/content_creator.db")
    asset_dir: Path = Path("data/assets")
    mode: Literal["mock", "live"] = "mock"
    container_admin: bool = False
    studio_password: SecretStr = SecretStr("")
    max_qc_retries: int = Field(default=0, ge=0)
    scene_target_seconds: int = Field(default=70, ge=1)
    max_scenes: int = Field(default=2, ge=1)
    max_video_seconds: int = Field(default=10, ge=0)
    max_manual_video_seconds: int = Field(default=10, ge=0)
    usd_kzt: float = Field(default=467.52, gt=0, allow_inf_nan=False)
    monthly_budget_kzt: float = Field(default=0, ge=0, allow_inf_nan=False)
    enable_video: bool = True
    enable_audio: bool = True

    openai_api_key: str = Field(
        default="", repr=False, validation_alias=AliasChoices("OPENAI_API_KEY", "CC_OPENAI_API_KEY"),
    )
    fal_key: str = Field(default="", repr=False, validation_alias="FAL_KEY")
    fal_resolution: Literal["480p", "768p", "1080p"] = "768p"
    elevenlabs_api_key: str = Field(
        default="", repr=False,
        validation_alias=AliasChoices("ELEVENLABS_API_KEY", "CC_ELEVENLABS_API_KEY"),
    )
    elevenlabs_narrator_voice_id: str = Field(
        default="", validation_alias=AliasChoices(
            "ELEVENLABS_NARRATOR_VOICE_ID", "CC_ELEVENLABS_NARRATOR_VOICE_ID",
        ),
    )
    video_ratio: str = "720:1280"
    video_clip_seconds: int = Field(default=5, ge=1, le=15)
    ffmpeg_binary: str = "auto"

    @field_validator("openai_api_key", "fal_key", "elevenlabs_api_key", "elevenlabs_narrator_voice_id")
    @classmethod
    def strip_credentials(cls, value: str) -> str:
        return value.strip()

    @field_validator("studio_password")
    @classmethod
    def validate_studio_password(cls, password: SecretStr) -> SecretStr:
        value = password.get_secret_value()
        if value and (len(value.strip()) < 16 or len(value) > 512):
            raise ValueError("CC_STUDIO_PASSWORD must contain 16 to 512 characters")
        return password

    def ensure_directories(self) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.asset_dir.mkdir(parents=True, exist_ok=True)

    def diagnostics(self) -> Diagnostics:
        checks = {"OPENAI_API_KEY": bool(self.openai_api_key)}
        models = {"text": f"openai/{ASTRA_MODEL}"}
        if self.enable_video:
            models.update(vision=models["text"], image="fal/minimax/h3-image",
                          video="fal/minimax/h3-max")
            checks["FAL_KEY"] = bool(self.fal_key)
            checks["ffmpeg"] = bool(self.resolved_ffmpeg())
        if self.enable_audio:
            models["audio"] = f"elevenlabs/{SPEECH_MODEL}"
            checks["ELEVENLABS_API_KEY"] = bool(self.elevenlabs_api_key)
            checks["ELEVENLABS_NARRATOR_VOICE_ID"] = bool(self.elevenlabs_narrator_voice_id)
        missing = [name for name, configured in checks.items() if not configured]
        return {"mode": self.mode, "models": models, "ready": self.mode == "mock" or not missing,
                "checks": checks, "missing": missing}

    def validate_live(self) -> None:
        if self.mode != "live":
            return
        missing = self.diagnostics()["missing"]
        if missing:
            raise ValueError("Live mode is not configured: " + ", ".join(missing))

    def resolved_ffmpeg(self) -> str | None:
        if self.ffmpeg_binary != "auto":
            return shutil.which(self.ffmpeg_binary) or (
                self.ffmpeg_binary if Path(self.ffmpeg_binary).is_file() else None
            )
        try:
            import imageio_ffmpeg

            return imageio_ffmpeg.get_ffmpeg_exe()
        except (OSError, RuntimeError):
            return shutil.which("ffmpeg")
