import json
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

from .models import LoreEntity, PipelineRun


@contextmanager
def studio_lock(database: Path) -> Iterator[None]:
    """Hold a separate SQLite write lock for the lifetime of the worker."""
    path = database.resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(str(path) + ".lock", timeout=0)) as lock:
        try:
            lock.execute("BEGIN IMMEDIATE")
        except sqlite3.OperationalError as exc:
            if exc.sqlite_errorcode != sqlite3.SQLITE_BUSY:
                raise
            raise RuntimeError("Эта база уже открыта другой студией. Остановите её.") from exc
        yield


class Repository:
    """Small durable store. JSON payloads keep the MVP schema flexible."""

    def __init__(self, path: Path):
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        # SQLite's transaction context commits or rolls back, but leaves the file open.
        with closing(sqlite3.connect(self.path)) as con, con:
            con.row_factory = sqlite3.Row
            yield con

    def _init_schema(self) -> None:
        with self._connect() as con:
            con.executescript(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, status TEXT NOT NULL,
                    stage TEXT NOT NULL, payload TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS ix_runs_project ON runs(project_id);
                CREATE TABLE IF NOT EXISTS seasons (
                    id TEXT PRIMARY KEY, payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS frame_cache (
                    library_id TEXT NOT NULL, fingerprint TEXT NOT NULL, path TEXT NOT NULL,
                    PRIMARY KEY(library_id, fingerprint)
                );
                CREATE TABLE IF NOT EXISTS lore (
                    id TEXT PRIMARY KEY, project_id TEXT NOT NULL, name TEXT NOT NULL,
                    kind TEXT NOT NULL, payload TEXT NOT NULL,
                    UNIQUE(project_id, name, kind)
                );
                """
            )

    def cached_frame(self, library: str, fingerprint: str) -> str | None:
        with self._connect() as con:
            row = con.execute("SELECT path FROM frame_cache WHERE library_id=? AND fingerprint=?",
                              (library, fingerprint)).fetchone()
        return row["path"] if row else None

    def remember_frame(self, library: str, fingerprint: str, path: str) -> None:
        with self._connect() as con:
            con.execute("INSERT OR REPLACE INTO frame_cache VALUES (?,?,?)", (library, fingerprint, path))

    def save_run(self, run: PipelineRun) -> PipelineRun:
        run.updated_at = datetime.now(UTC)
        with self._connect() as con:
            con.execute(
                """INSERT INTO runs(id, project_id, status, stage, payload, updated_at)
                VALUES(?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET status=excluded.status, stage=excluded.stage,
                payload=excluded.payload, updated_at=excluded.updated_at""",
                (run.id, run.project_id, run.status, run.stage, run.model_dump_json(), run.updated_at.isoformat()),
            )
        return run

    def get_run(self, run_id: str) -> PipelineRun | None:
        with self._connect() as con:
            row = con.execute("SELECT payload FROM runs WHERE id = ?", (run_id,)).fetchone()
        return PipelineRun.model_validate_json(row["payload"]) if row else None

    def episode_runs(self, run_ids: list[str]) -> list[PipelineRun]:
        """Load one season in episode order. Missing runs are skipped during planning."""
        if not run_ids:
            return []
        with self._connect() as con:
            rows = con.execute(
                """SELECT r.payload FROM json_each(?) AS episode
                   JOIN runs AS r ON r.id = episode.value ORDER BY episode.key""",
                (json.dumps(run_ids),),
            ).fetchall()
        return [PipelineRun.model_validate_json(row["payload"]) for row in rows]

    def list_runs(self) -> list[PipelineRun]:
        with self._connect() as con:
            rows = con.execute("SELECT payload FROM runs ORDER BY updated_at DESC").fetchall()
        return [PipelineRun.model_validate_json(row["payload"]) for row in rows]

    def upsert_lore(self, entity: LoreEntity) -> LoreEntity:
        with self._connect() as con:
            existing = con.execute(
                "SELECT id FROM lore WHERE project_id=? AND name=? AND kind=?",
                (entity.project_id, entity.name, entity.kind),
            ).fetchone()
            if existing:
                entity.id = existing["id"]
            con.execute(
                """INSERT INTO lore(id, project_id, name, kind, payload) VALUES(?,?,?,?,?)
                ON CONFLICT(project_id,name,kind) DO UPDATE SET payload=excluded.payload""",
                (entity.id, entity.project_id, entity.name, entity.kind, entity.model_dump_json()),
            )
        return entity

    def get_lore(self, project_id: str) -> list[LoreEntity]:
        with self._connect() as con:
            rows = con.execute("SELECT payload FROM lore WHERE project_id=?", (project_id,)).fetchall()
        return [LoreEntity.model_validate_json(row["payload"]) for row in rows]

    def assign_voice(self, project_id: str, lore_id: str, voice_id: str) -> LoreEntity | None:
        with self._connect() as con:
            row = con.execute(
                "SELECT payload FROM lore WHERE project_id=? AND id=?", (project_id, lore_id)
            ).fetchone()
        if not row:
            return None
        entity = LoreEntity.model_validate_json(row["payload"])
        if entity.kind not in {"narrator", "character"}:
            raise ValueError("Голос можно назначить только персонажу или рассказчику.")
        if any(e.id != lore_id and e.voice_id == voice_id for e in self.get_lore(project_id)):
            raise ValueError("Этот голос уже назначен другой роли.")
        entity.voice_id = voice_id
        entity.voice_name = ""
        return self.upsert_lore(entity)

    def save_season(self, season_id: str, payload: str) -> None:
        with self._connect() as con:
            con.execute(
                "INSERT INTO seasons VALUES (?, ?) ON CONFLICT(id) "
                "DO UPDATE SET payload=excluded.payload", (season_id, payload),
            )

    def get_season(self, season_id: str) -> str | None:
        with self._connect() as con:
            row = con.execute("SELECT payload FROM seasons WHERE id=?", (season_id,)).fetchone()
        return row["payload"] if row else None

    def list_seasons(self) -> list[str]:
        with self._connect() as con:
            return [row["payload"] for row in con.execute("SELECT payload FROM seasons ORDER BY rowid DESC")]

    def studio_versions(self) -> list[tuple]:
        """Return small version coordinates without loading source text or scene payloads."""
        with self._connect() as con:
            rows = con.execute(
                """
                SELECT s.id, json_extract(s.payload, '$.status') AS status,
                       json_extract(s.payload, '$.error') AS error, shots.key AS episode_number,
                       shots.value AS run_id, r.updated_at
                  FROM seasons AS s
                  LEFT JOIN json_each(s.payload, '$.episode_ids') AS shots
                  LEFT JOIN runs AS r ON r.id = shots.value
                 ORDER BY s.rowid DESC, shots.key
                """
            ).fetchall()
        grouped: dict[str, list] = {}
        for row in rows:
            values = grouped.setdefault(row["id"], [row["status"], row["error"]])
            if row["run_id"]:
                values.append((row["run_id"], row["updated_at"]))
        return [(key, *version) for key, version in grouped.items()]
