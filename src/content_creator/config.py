import shutil
from pathlib import Path

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="CC_", env_file=".env", extra="ignore")

    database_path: Path = Path("data/content_creator.db")
    asset_dir: Path = Path("data/assets")
    mode: str = "mock"
    max_qc_retries: int = 2
    scene_target_seconds: int = 70
    max_scenes: int = 12
    max_video_seconds: int = 60
    enable_video: bool = True
    enable_audio: bool = True

    openai_api_key: str = Field(default="", validation_alias=AliasChoices("OPENAI_API_KEY", "CC_OPENAI_API_KEY"))
    openai_model: str = "gpt-5-mini"
    openai_vision_model: str = "gpt-5-mini"
    elevenlabs_api_key: str = Field(default="", validation_alias=AliasChoices("ELEVENLABS_API_KEY", "CC_ELEVENLABS_API_KEY"))
    elevenlabs_narrator_voice_id: str = Field(default="", validation_alias=AliasChoices("ELEVENLABS_NARRATOR_VOICE_ID", "CC_ELEVENLABS_NARRATOR_VOICE_ID"))
    elevenlabs_model: str = "eleven_multilingual_v2"
    runwayml_api_secret: str = Field(default="", validation_alias=AliasChoices("RUNWAYML_API_SECRET", "CC_RUNWAYML_API_SECRET"))
    runway_image_model: str = "gen4_image"
    runway_video_model: str = "gen4_turbo"
    video_ratio: str = "720:1280"
    video_clip_seconds: int = 5
    ffmpeg_binary: str = "auto"

    def ensure_directories(self) -> None:
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.asset_dir.mkdir(parents=True, exist_ok=True)

    def diagnostics(self) -> dict[str, object]:
        live = self.mode == "live"
        checks = {
            "OPENAI_API_KEY": bool(self.openai_api_key),
            "ELEVENLABS_API_KEY": bool(self.elevenlabs_api_key) if self.enable_audio else True,
            "ELEVENLABS_NARRATOR_VOICE_ID": bool(self.elevenlabs_narrator_voice_id)
            if self.enable_audio else True,
            "RUNWAYML_API_SECRET": bool(self.runwayml_api_secret) if self.enable_video else True,
            "ffmpeg": bool(self.resolved_ffmpeg()) if self.enable_video else True,
        }
        return {"mode": self.mode, "ready": not live or all(checks.values()), "checks": checks}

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
