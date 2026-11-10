"""
services/cue_service.py
=======================
Los cues del tema que está en un deck. Con un tema de la librería se guardan solos; uno
en línea todavía no tiene dónde guardarlos, y duran mientras esté cargado.
"""

from typing import Optional

from domain.cues import AUTO, Cue, HOT, HOT_SLOTS, MANUAL, MEMORY

# Marcar otra memoria a esta distancia sería marcar el mismo lugar.
_SAME_PLACE_SECONDS = 0.05


class TrackCues:
    def __init__(self, track_id: Optional[str] = None, repository=None):
        self.track_id = str(track_id) if track_id else None
        self.repository = repository if self.track_id else None
        self._cues: list = list(repository.for_track(self.track_id)) if self.repository else []

    @property
    def persistent(self) -> bool:
        return self.repository is not None

    def all(self) -> list:
        return list(self._cues)

    def hot(self, slot: int) -> Optional[Cue]:
        return next((c for c in self._cues if c.kind == HOT and c.slot == slot), None)

    def memories(self) -> list:
        return sorted((c for c in self._cues if c.kind == MEMORY), key=lambda c: c.position)

    def has_automatic(self) -> bool:
        return any(c.origin == AUTO for c in self._cues)

    def set_hot(self, slot: int, position: float, label: str = "", origin: str = MANUAL) -> Cue:
        if not 0 <= slot < HOT_SLOTS:
            raise ValueError(f"Hot cue fuera de rango: {slot}")
        cue = self.repository.set_hot(self.track_id, slot, position, label, origin) if self.repository \
            else Cue(HOT, position, slot, None, label, origin)
        self._cues = [c for c in self._cues if not (c.kind == HOT and c.slot == slot)] + [cue]
        return cue

    def clear_hot(self, slot: int) -> None:
        cue = self.hot(slot)
        if cue is not None:
            self._remove(cue)

    def add_memory(self, position: float, label: str = "", origin: str = MANUAL) -> Optional[Cue]:
        """None si ya hay una en ese lugar."""
        if any(abs(c.position - position) < _SAME_PLACE_SECONDS for c in self.memories()):
            return None
        cue = self.repository.add_memory(self.track_id, position, label, origin) if self.repository \
            else Cue(MEMORY, position, None, None, label, origin)
        self._cues.append(cue)
        return cue

    def apply_suggestions(self, suggestions) -> tuple:
        """Marca lo que propuso el análisis, sin tocar lo del usuario. Vuelve a empezar
        de cero con lo automático. Devuelve (agregados, salteados por estar ocupados)."""
        self.clear_automatic()
        added = skipped = 0
        for suggestion in suggestions:
            if suggestion.kind == HOT:
                if self.hot(suggestion.slot) is not None:
                    skipped += 1
                    continue
                self.set_hot(suggestion.slot, suggestion.position, suggestion.label, AUTO)
                added += 1
            elif self.add_memory(suggestion.position, suggestion.label, AUTO):
                added += 1
            else:
                skipped += 1
        return added, skipped

    def clear_automatic(self) -> None:
        if self.repository:
            self.repository.delete_automatic(self.track_id)
        self._cues = [c for c in self._cues if c.origin != AUTO]

    def remove_memory(self, cue: Cue) -> None:
        self._remove(cue)

    def _remove(self, cue: Cue) -> None:
        if self.repository and cue.id is not None:
            self.repository.delete(cue.id)
        self._cues = [c for c in self._cues if c is not cue and c != cue]

    def next_memory(self, seconds: float) -> Optional[Cue]:
        return next((c for c in self.memories() if c.position > seconds + _SAME_PLACE_SECONDS), None)

    def previous_memory(self, seconds: float) -> Optional[Cue]:
        earlier = [c for c in self.memories() if c.position < seconds - _SAME_PLACE_SECONDS]
        return earlier[-1] if earlier else None

    def entry_point(self) -> Optional[float]:
        """Dónde entra el tema: la primera memoria, si marcaste alguna."""
        memories = self.memories()
        return memories[0].position if memories else None

    def exit_point(self) -> Optional[float]:
        """Dónde empezar a sacarlo: la última memoria, si hay más de una."""
        memories = self.memories()
        return memories[-1].position if len(memories) > 1 else None
