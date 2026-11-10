"""Persistencia de hot cues y memorias sobre SQLite."""

from datetime import datetime, timezone
from typing import Iterable

from domain.cues import AUTO, Cue, HOT, MANUAL, MEMORY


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
                    "SELECT id, track_id, kind, slot, position, label, origin FROM track_cues"
                    f" WHERE track_id IN ({marks}) ORDER BY position",
                    chunk,
                ).fetchall()
                for cue_id, track_id, kind, slot, position, label, origin in rows:
                    result.setdefault(track_id, []).append(
                        Cue(kind, position, slot, cue_id, label, origin)
                    )
        return result

    def set_hot(self, track_id: str, slot: int, position: float, label: str = "",
                origin: str = MANUAL) -> Cue:
        with self.db.get_connection() as conn:
            conn.execute(
                "INSERT INTO track_cues (track_id, kind, slot, position, label, origin, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(track_id, kind, slot) DO UPDATE SET position = excluded.position,"
                " label = excluded.label, origin = excluded.origin",
                (str(track_id), HOT, slot, position, label, origin, _now()),
            )
            cue_id = conn.execute(
                "SELECT id FROM track_cues WHERE track_id = ? AND kind = ? AND slot = ?",
                (str(track_id), HOT, slot),
            ).fetchone()[0]
        return Cue(HOT, position, slot, cue_id, label, origin)

    def add_memory(self, track_id: str, position: float, label: str = "",
                   origin: str = MANUAL) -> Cue:
        with self.db.get_connection() as conn:
            cursor = conn.execute(
                "INSERT INTO track_cues (track_id, kind, slot, position, label, origin, created_at)"
                " VALUES (?, ?, NULL, ?, ?, ?, ?)",
                (str(track_id), MEMORY, position, label, origin, _now()),
            )
            return Cue(MEMORY, position, None, cursor.lastrowid, label, origin)

    def delete_automatic(self, track_id: str) -> None:
        with self.db.get_connection() as conn:
            conn.execute("DELETE FROM track_cues WHERE track_id = ? AND origin = ?",
                         (str(track_id), AUTO))

    def delete(self, cue_id: int) -> None:
        with self.db.get_connection() as conn:
            conn.execute("DELETE FROM track_cues WHERE id = ?", (cue_id,))
