import shutil
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CC_", env_file=".env", extra="ignore")

    database_path: Path = Path("data/content_creator.db")
    asset_dir: Path = Path("data/assets")
    mode: str = "mock"
    studio_password: SecretStr = SecretStr("")
    max_qc_retries: int = 2
    scene_target_seconds: int = 70
    max_scenes: int = 12
    max_video_seconds: int = 60
    max_manual_video_seconds: int = Field(default=10, ge=0)
    enable_video: bool = True
    enable_audio: bool = True

    openai_api_key: str = Field(default="", validation_alias=AliasChoices("OPENAI_API_KEY", "CC_OPENAI_API_KEY"))
    text_provider: Literal["auto", "openai", "cerebras"] = "auto"
    vision_provider: Literal["auto", "openai", "gemini", "local"] = "auto"
    image_provider: Literal["runway", "fal"] = "runway"
    video_provider: Literal["runway", "fal"] = "runway"
    cerebras_api_key: str = Field("", validation_alias="CEREBRAS_API_KEY")
    cerebras_model: str = "gpt-oss-120b"
    gemini_api_key: str = Field("", validation_alias="GEMINI_API_KEY")
    gemini_model: str = "gemini-3.1-flash-lite"
    fal_key: str = Field("", validation_alias="FAL_KEY")
    fal_resolution: Literal["480p", "768p", "1080p"] = "768p"
    openai_model: str = "gpt-6.1-terra"
    openai_vision_model: str = "gpt-6.1-terra"
    elevenlabs_api_key: str = Field(default="", validation_alias=AliasChoices("ELEVENLABS_API_KEY", "CC_ELEVENLABS_API_KEY"))
    elevenlabs_narrator_voice_id: str = Field(default="", validation_alias=AliasChoices("ELEVENLABS_NARRATOR_VOICE_ID", "CC_ELEVENLABS_NARRATOR_VOICE_ID"))
    elevenlabs_model: str = "eleven_multilingual_v2"
    runwayml_api_secret: str = Field(default="", validation_alias=AliasChoices("RUNWAYML_API_SECRET", "CC_RUNWAYML_API_SECRET"))
    runway_image_model: str = "gen4_image"
    runway_video_model: str = "gen4_turbo"
    video_ratio: str = "720:1280"
    video_clip_seconds: int = Field(default=5, ge=1, le=15)
    ffmpeg_binary: str = "auto"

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

    @property
    def use_cerebras(self) -> bool:
        return self.text_provider == "cerebras" or (
            self.text_provider == "auto" and bool(self.cerebras_api_key)
        )

    @property
    def use_gemini(self) -> bool:
        return self.vision_provider == "gemini" or (
            self.vision_provider == "auto" and (bool(self.gemini_api_key) or self.use_cerebras)
        )

    def diagnostics(self) -> dict[str, object]:
        live = self.mode == "live"
        checks = {
            "OPENAI_API_KEY": bool(self.openai_api_key),
            "ELEVENLABS_API_KEY": bool(self.elevenlabs_api_key) if self.enable_audio else True,
            "ELEVENLABS_NARRATOR_VOICE_ID": bool(self.elevenlabs_narrator_voice_id)
            if self.enable_audio else True,

            "ffmpeg": bool(self.resolved_ffmpeg()) if self.enable_video else True,
        }
        if self.use_cerebras:
            checks["CEREBRAS_API_KEY"] = bool(self.cerebras_api_key)
        if self.enable_video and self.use_gemini:
            checks["GEMINI_API_KEY"] = bool(self.gemini_api_key)
        if self.use_cerebras and (self.use_gemini or self.vision_provider == "local" or not self.enable_video):
            checks.pop("OPENAI_API_KEY")
        if self.enable_video:
            providers = {self.image_provider, self.video_provider}
            if "fal" in providers:
                checks["FAL_KEY"] = bool(self.fal_key)
            if "runway" in providers:
                checks["RUNWAYML_API_SECRET"] = bool(self.runwayml_api_secret)
        missing = [name for name, configured in checks.items() if not configured]
        return {"mode": self.mode, "ready": not live or not missing,
                "checks": checks, "missing": missing}

    def validate_live(self) -> None:
        status = self.diagnostics()
        if self.mode != "live":
            return
        missing = [name for name, ok in status["checks"].items() if not ok]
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
