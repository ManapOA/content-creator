"""Local studio configuration. Changes are staged in .env until the next start."""

import codecs
import hmac
import io
import os
import re
import secrets
import tempfile
import threading
from pathlib import Path
from typing import Any

from dotenv.parser import Binding, parse_stream

from .config import Settings

API_KEYS = frozenset({"OPENAI_API_KEY", "ELEVENLABS_API_KEY", "FAL_KEY"})
PUBLIC_FIELDS = frozenset({
    "CC_MODE", "CC_ENABLE_AUDIO", "CC_ENABLE_VIDEO",
    "CC_MAX_QC_RETRIES", "CC_MAX_SCENES", "CC_MAX_VIDEO_SECONDS",
    "CC_MAX_MANUAL_VIDEO_SECONDS", "CC_VIDEO_CLIP_SECONDS", "CC_FAL_RESOLUTION", "CC_VIDEO_RATIO",
    "ELEVENLABS_NARRATOR_VOICE_ID", "CC_USD_KZT", "CC_MONTHLY_BUDGET_KZT",
})
_NAMES = {name.lower(): name for name in PUBLIC_FIELDS | API_KEYS}
_NAMES.update({"cc_" + name.lower(): name for name in (
    "OPENAI_API_KEY", "ELEVENLABS_API_KEY", "ELEVENLABS_NARRATOR_VOICE_ID",
)})
_LOCK = threading.Lock()
_REVISION_KEY = secrets.token_bytes(32)


class AdminSettingsError(ValueError):
    def __init__(self, message: str, status_code: int = 422):
        self.status_code = status_code
        super().__init__(message)


def _revision(raw: bytes) -> str:
    # An unkeyed file digest would allow guessing a missing secret offline.
    return hmac.digest(_REVISION_KEY, raw, "sha256").hex()


def _overridden() -> set[str]:
    return {_NAMES[key.lower()] for key in os.environ if key.lower() in _NAMES}


def _attr(name: str) -> str:
    return name.removeprefix("CC_").lower()


def _read(path: Path) -> bytes:
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return b""
    except OSError:
        raise AdminSettingsError("Не удалось прочитать .env.", 500) from None


def _parse(raw: bytes) -> list[Binding]:
    try:
        bindings = list(parse_stream(io.StringIO(raw.decode("utf-8-sig"))))
    except UnicodeError:
        raise AdminSettingsError("Сохраните .env в кодировке UTF-8.") from None
    for binding in bindings:
        if binding.error:
            raise AdminSettingsError(f"Проверьте строку {binding.original.line} в .env.")
        # A forgotten closing quote could absorb following secret assignments.
        name = _NAMES.get((binding.key or "").lower())
        if name and binding.value is not None:
            _validate(name, binding.value)
        # python-dotenv expands references even inside single quotes. Never expose
        # another variable via a public setting or an explicitly revealed key.
        if "${" in (binding.value or ""):
            raise AdminSettingsError("Для работы с панелью уберите подстановки переменных из .env.")
    return bindings


def _validate(name: str, value: str) -> str:
    if name not in PUBLIC_FIELDS | API_KEYS or not isinstance(value, str):
        raise AdminSettingsError("Недопустимое поле настроек.")
    if not value.isprintable() or "${" in value or len(value) > 4096:
        raise AdminSettingsError(f"Недопустимое значение {name}.")
    value = value.strip()
    if name == "ELEVENLABS_NARRATOR_VOICE_ID" and not re.fullmatch(r"[\w-]{0,100}", value, re.ASCII):
        raise AdminSettingsError("Проверьте идентификатор голоса ElevenLabs.")
    return value


def _replace(binding: Binding, value: str) -> str:
    """Replace just the value, preserving export, aliases, spacing and comments."""
    line = binding.original.string
    start = re.match(r"\s*(?:export\s+)?'?\w+'?(?:[^\S\r\n]*=[^\S\r\n]*)?", line)
    if not start:
        raise AdminSettingsError(f"Проверьте строку {binding.original.line} в .env.")
    prefix, tail = start.group(), line[start.end():]
    if binding.value is None:
        prefix += "="
    elif tail.startswith(("'", '"')):
        quoted = re.match(r"""(?:'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*")""", tail, re.DOTALL)
        if not quoted:
            raise AdminSettingsError(f"Проверьте строку {binding.original.line} в .env.")
        tail = tail[quoted.end():]
    else:
        tail = tail[len(binding.value):]
    return prefix + value + (" " if tail.startswith("#") else "") + tail


def _edit(raw: bytes, changes: dict[str, str]) -> bytes:
    overrides = _overridden()
    values = {}
    for name, value in changes.items():
        if name == "CC_VIDEO_RATIO" and value not in (
            "720:1280", "1080:1920", "1280:720", "1920:1080", "720:720", "1080:1080",
        ):
            raise AdminSettingsError("Выберите формат и размер готового видео.")
        value = _validate(name, value)
        if name in overrides:
            raise AdminSettingsError(f"{name} задана в окружении процесса.", 409)
        values[name] = "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"
    lines = []
    updated = set()
    for binding in _parse(raw):
        name = _NAMES.get((binding.key or "").lower())
        if name and name in values:
            lines.append(_replace(binding, values[name]))
            updated.add(name)
        else:
            lines.append(binding.original.string)
    text = "".join(lines)
    newline = "\r\n" if b"\r\n" in raw else "\n"
    for name, value in values.items():
        if name not in updated:
            if text and not text.endswith(("\r", "\n")):
                text += newline
            text += f"{name}={value}{newline}"
    return text.encode("utf-8-sig" if raw.startswith(codecs.BOM_UTF8) else "utf-8")


def _snapshot(path: Path, active: Settings) -> dict:
    raw = _read(path)
    _parse(raw)
    try:
        # _env_file is a BaseSettings constructor option, not a model field.
        options: dict[str, Any] = {"_env_file": path}
        saved = Settings(**options)
        diagnostics = saved.diagnostics()
    except (ValueError, OSError):
        raise AdminSettingsError("Проверьте значения настроек в .env.") from None
    if raw != _read(path):
        raise AdminSettingsError("Файл .env изменился. Обновите страницу.", 409)
    values = {}
    for name in sorted(PUBLIC_FIELDS):
        value = getattr(saved, _attr(name))
        text = str(value).lower() if isinstance(value, bool) else str(value)
        values[name] = _validate(name, text)
    return {
        "revision": _revision(raw),
        "values": values,
        "keys": {name: {"configured": bool(getattr(saved, _attr(name)))}
                 for name in sorted(API_KEYS)},
        "overridden": sorted(_overridden()),
        "pending": any(getattr(saved, _attr(name)) != getattr(active, _attr(name))
                       for name in PUBLIC_FIELDS | API_KEYS),
        "missing": diagnostics["missing"],
        "models": diagnostics["models"],
    }


class AdminSettings:
    def __init__(self, path: Path):
        self.path = path

    def snapshot(self, active: Settings) -> dict:
        with _LOCK:
            return _snapshot(self.path, active)

    def reveal(self, name: str) -> str:
        if name not in API_KEYS:
            raise AdminSettingsError("Неизвестный ключ.")
        if name in _overridden():
            raise AdminSettingsError("Ключ задан в окружении процесса.", 409)
        with _LOCK:
            # Only literal file entries may be revealed. Never consult Settings
            # for their values, as those may also come from process variables.
            entries = {b.key.lower(): b.value for b in _parse(_read(self.path)) if b.key}
            for alias, canonical in _NAMES.items():
                if canonical == name and entries.get(alias) is not None:
                    return (entries[alias] or "").strip()
        return ""

    def save(self, active: Settings, revision: str, changes: dict[str, str]) -> dict:
        with _LOCK:
            raw = _read(self.path)
            if _revision(raw) != revision:
                raise AdminSettingsError("Файл .env изменился. Обновите страницу.", 409)
            updated = _edit(raw, changes)
            if raw == updated:
                return _snapshot(self.path, active)
            try:
                fd, temp_name = tempfile.mkstemp(dir=self.path.parent, prefix=".env.")
                path = Path(temp_name)
                try:
                    with os.fdopen(fd, "wb") as temp:
                        temp.write(updated)
                    preview = _snapshot(path, active)
                    if preview["values"]["CC_MODE"] == "live" and preview["missing"]:
                        missing = ", ".join(preview["missing"])
                        raise AdminSettingsError(f"Для live не хватает {missing}.", 409)
                    if raw != _read(self.path):
                        raise AdminSettingsError("Файл .env изменился. Обновите страницу.", 409)
                    if self.path.is_symlink():
                        raise AdminSettingsError("Нельзя заменить символьную ссылку на .env.", 409)
                    os.replace(path, self.path)
                    return preview
                finally:
                    path.unlink(missing_ok=True)
            except OSError:
                raise AdminSettingsError("Не удалось записать .env.", 500) from None
