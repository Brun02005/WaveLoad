"""
domain/cues.py
==============
Puntos marcados en un tema. Un hot cue ocupa uno de ocho botones y sirve para saltar
mientras suena; una memoria marca un lugar para volver, sin límite de cantidad.

La posición va en segundos del tema original: no cambia si después se toca más rápido.
"""

from dataclasses import dataclass
from typing import Optional

HOT = "hot"
MEMORY = "memory"
HOT_SLOTS = 8


@dataclass(frozen=True)
class Cue:
    kind: str
    position: float
    slot: Optional[int] = None    # 0..7, sólo los hot cues
    id: Optional[int] = None      # None si no está guardado
