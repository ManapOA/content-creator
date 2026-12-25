"""Local usage estimates. Store counters and prices, never API payloads or credentials."""

import hashlib
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta

from .config import ASTRA_MODEL, SPEECH_MODEL, Settings

_NANOS = 1_000_000_000  # Preserve sub-cent charges when summing many small requests.
# USD per generated second, https://fal.ai/models/minimax/h3-max/image-to-video/api
VIDEO_RATES = {"480p": 0.05, "768p": 0.08, "1080p": 0.16}
SPEECH_PER_THOUSAND = 0.08


class UsageLimitError(RuntimeError):
    """The monthly local estimate has reached the configured limit."""


@contextmanager
def _connect(settings: Settings) -> Iterator[sqlite3.Connection]:
    settings.database_path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(settings.database_path)) as con, con:
        con.row_factory = sqlite3.Row
        con.executescript("""
            CREATE TABLE IF NOT EXISTS usage_events (
                created_at TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL,
                kind TEXT NOT NULL, role TEXT NOT NULL, task_hash TEXT,
                input_tokens INTEGER NOT NULL, output_tokens INTEGER NOT NULL,
                cached_tokens INTEGER NOT NULL, images INTEGER NOT NULL,
                video_seconds INTEGER NOT NULL, characters INTEGER NOT NULL, usd_nanos INTEGER,
                UNIQUE(provider, task_hash)
            );
            CREATE INDEX IF NOT EXISTS ix_usage_time ON usage_events(created_at);
        """)
        yield con


def _record(
    settings: Settings, provider: str, model: str, kind: str, usd: float | None, *,
    role: str = "", task_id: str = "", input_tokens: int = 0, output_tokens: int = 0,
    cached_tokens: int = 0, images: int = 0, video_seconds: int = 0, characters: int = 0,
) -> None:
    # A queue result may be retrieved again after a failed download or checkpoint.
    fingerprint = hashlib.sha256(task_id.encode()).hexdigest() if task_id else None
    with _connect(settings) as con:
        con.execute("""
            INSERT INTO usage_events (
                created_at, provider, model, kind, role, task_hash, input_tokens, output_tokens,
                cached_tokens, images, video_seconds, characters, usd_nanos
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(provider, task_hash) DO NOTHING
        """, (datetime.now(UTC).isoformat(), provider, model, kind, role, fingerprint,
              input_tokens, output_tokens, cached_tokens, images, video_seconds, characters,
              None if usd is None else round(usd * _NANOS)))


def _counter(value: object) -> int | None:
    # Only persist numeric counters, even from an unfamiliar provider response.
    return value if type(value) is int and 0 <= value < 2**63 else None


def record_tokens(settings: Settings, kind: str, role: str, counts: dict) -> None:
    details = counts.get("input_tokens_details") or {}
    incoming = _counter(counts.get("input_tokens"))
    outgoing = _counter(counts.get("output_tokens"))
    cached = min(_counter(details.get("cached_tokens")) or 0, incoming or 0)
    usd = None
    if incoming is not None and outgoing is not None:
        # USD per million Astra tokens, December 2026.
        base, read, output = (16, 0.80, 60) if incoming > 272_000 else (8, 0.40, 40)
        cost = (incoming - cached) * base + cached * read + outgoing * output
        # Writes are part of input. Add the premium for 30 min or 12 h retention.
        writes = details.get("cache_write_tokens_details") or {}
        long = _counter(writes.get("ttl_12h_tokens")) or 0
        short = _counter(writes.get("ttl_30m_tokens"))
        if short is None:
            short = max(0, (_counter(details.get("cache_write_tokens")) or 0) - long)
        cost += (0.25 * short + 1.50 * long) * base
        usd = cost / 1_000_000
    _record(settings, "openai", ASTRA_MODEL, kind, usd, role=role, input_tokens=incoming or 0,
            output_tokens=outgoing or 0, cached_tokens=cached)


def record_speech(settings: Settings, characters: int, model: str = SPEECH_MODEL) -> None:
    _record(settings, "elevenlabs", model, "speech", SPEECH_PER_THOUSAND * characters / 1000,
            characters=characters)


def record_image(settings: Settings, task_id: str, counts: dict | None = None) -> None:
    counts = counts or {}
    details = counts.get("input_tokens_details") or {}
    text = _counter(details.get("text_tokens"))
    image = _counter(details.get("image_tokens"))
    output = _counter(counts.get("output_tokens"))
    usd = None
    if text is not None and image is not None and output is not None:
        usd = (text * 2.30 + image * 1.50 + output * 3.80) / 1_000_000
    _record(settings, "fal", "minimax/h3-image", "image", usd, task_id=task_id,
            images=_counter(counts.get("generated_images")) or 1,
            input_tokens=_counter(counts.get("input_tokens")) or 0, output_tokens=output or 0)


def record_video(settings: Settings, task_id: str, seconds: int, resolution: str) -> None:
    rate = VIDEO_RATES.get(resolution.lower())
    _record(settings, "fal", "minimax/h3-max", "video", seconds * rate if rate else None,
            task_id=task_id, video_seconds=seconds)


def _month_start() -> str:
    local = datetime.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return local.astimezone(UTC).isoformat()


def monthly_spend(settings: Settings) -> tuple[float, int]:
    with _connect(settings) as con:
        spent, unpriced = con.execute(
            """SELECT COALESCE(SUM(usd_nanos), 0), COUNT(*) - COUNT(usd_nanos)
               FROM usage_events WHERE created_at >= ?""", (_month_start(),)
        ).fetchone()
    return spent / _NANOS, unpriced


def check_budget(settings: Settings) -> None:
    if settings.monthly_budget_kzt:
        spent, _ = monthly_spend(settings)
        if spent * settings.usd_kzt >= settings.monthly_budget_kzt:
            raise UsageLimitError("Достигнут месячный лимит расходов. Проверьте бюджет в админке.")


_SUMS = """
    COUNT(*) requests, COUNT(*) - COUNT(usd_nanos) unpriced, SUM(usd_nanos) usd_nanos,
    SUM(input_tokens) input_tokens, SUM(output_tokens) output_tokens,
    SUM(cached_tokens) cached_tokens, SUM(images) images, SUM(kind='video') videos,
    SUM(video_seconds) video_seconds, SUM(characters) characters
"""


def summary(settings: Settings, days: int) -> dict:
    since = (datetime.now(UTC) - timedelta(days=days)).isoformat() if days else ""

    def stats(row: sqlite3.Row) -> dict:
        result = {key: value if value is not None else 0 for key, value in dict(row).items()}
        result["total_tokens"] = result["input_tokens"] + result["output_tokens"]
        result["usd"] = result.pop("usd_nanos") / _NANOS
        result["kzt"] = round(result["usd"] * settings.usd_kzt, 6)
        return result

    with _connect(settings) as con:
        con.execute("BEGIN")  # All sections reflect the same snapshot during a render.
        totals = f"SELECT {_SUMS} FROM usage_events WHERE created_at >= ?"
        models = con.execute(f"""
            SELECT provider, model, {_SUMS} FROM usage_events WHERE created_at >= ?
            GROUP BY provider, model ORDER BY usd_nanos DESC, provider, model
        """, (since,))
        recent = con.execute("""
            SELECT created_at, provider, model, kind, role, 1 requests, usd_nanos IS NULL unpriced,
                   usd_nanos, input_tokens, output_tokens, cached_tokens, images,
                   kind='video' videos, video_seconds, characters
            FROM usage_events WHERE created_at >= ? ORDER BY created_at DESC, rowid DESC LIMIT 50
        """, (since,))
        return {
            "days": days, "usd_kzt": settings.usd_kzt,
            "monthly_budget_kzt": settings.monthly_budget_kzt,
            "month": stats(con.execute(totals, (_month_start(),)).fetchone()),
            "totals": stats(con.execute(totals, (since,)).fetchone()),
            "models": [stats(row) for row in models], "recent": [stats(row) for row in recent],
        }
