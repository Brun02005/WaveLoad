"""Persistencia de hot cues y memorias sobre SQLite."""

from datetime import datetime, timezone
from typing import Iterable

from domain.cues import Cue, HOT, MEMORY


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class SqliteCueRepository:
    def __init__(self, db=None):
        if db is None:
            from infrastructure.database import get_db_manager  # noqa: PLC0415
            db = get_db_manager()
        self.db = db

    def for_track(self, track_id: str) -> list:
        return self.for_tracks([track_id]).get(str(track_id), [])

    def for_tracks(self, track_ids: Iterable[str]) -> dict:
        """``{track_id: [Cue]}``, sólo de los que tienen alguno."""
        ids = [str(i) for i in track_ids]
        result: dict = {}
        with self.db.get_connection() as conn:
            # De a tandas: SQLite limita cuántos parámetros acepta una consulta.
            for start in range(0, len(ids), 500):
                chunk = ids[start:start + 500]
                marks = ",".join("?" * len(chunk))
                rows = conn.execute(
                    "SELECT id, track_id, kind, slot, position FROM track_cues"
                    f" WHERE track_id IN ({marks}) ORDER BY position",
                    chunk,
                ).fetchall()
                for cue_id, track_id, kind, slot, position in rows:
                    result.setdefault(track_id, []).append(Cue(kind, position, slot, cue_id))
        return result

    def set_hot(self, track_id: str, slot: int, position: float) -> Cue:
        with self.db.get_connection() as conn:
            conn.execute(
                "INSERT INTO track_cues (track_id, kind, slot, position, created_at)"
                " VALUES (?, ?, ?, ?, ?)"
                " ON CONFLICT(track_id, kind, slot) DO UPDATE SET position = excluded.position",
                (str(track_id), HOT, slot, position, _now()),
            )
            cue_id = conn.execute(
                "SELECT id FROM track_cues WHERE track_id = ? AND kind = ? AND slot = ?",
                (str(track_id), HOT, slot),
            ).fetchone()[0]
        return Cue(HOT, position, slot, cue_id)

    def add_memory(self, track_id: str, position: float) -> Cue:
        with self.db.get_connection() as conn:
            cursor = conn.execute(
                "INSERT INTO track_cues (track_id, kind, slot, position, created_at)"
                " VALUES (?, ?, NULL, ?, ?)",
                (str(track_id), MEMORY, position, _now()),
            )
            return Cue(MEMORY, position, None, cursor.lastrowid)

    def delete(self, cue_id: int) -> None:
        with self.db.get_connection() as conn:
            conn.execute("DELETE FROM track_cues WHERE id = ?", (cue_id,))
