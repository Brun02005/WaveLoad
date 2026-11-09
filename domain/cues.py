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

MANUAL = "manual"
AUTO = "auto"

LABEL_ENTRY = "Entrada"
LABEL_BEFORE_DROP = "Antes del drop"
LABEL_DROP = "Drop"
LABEL_BREAKDOWN = "Quiebre"
LABEL_SECOND_DROP = "Segundo drop"
LABEL_EXIT = "Salida"

# Siempre los mismos botones: en cualquier tema, el 2 es el drop y el 8 la salida.
SLOT_ENTRY = 0
SLOT_DROP = 1
SLOT_BREAKDOWN = 2
SLOT_SECOND_DROP = 3
SLOT_EXIT = 7

# Para qué sirve cada punto. Se muestra al pasar por el cue: enseña mientras se usa.
LABEL_PURPOSE = {
    LABEL_ENTRY: "El primer compás que suena. Desde acá entra el tema cuando mezclás.",
    LABEL_BEFORE_DROP: "16 compases antes del drop: si arrancás acá, el drop cae cuando ya salió el otro tema.",
    LABEL_DROP: "Donde vuelven el bombo y el bajo con toda la energía.",
    LABEL_BREAKDOWN: "Se van los graves. Buen lugar para bajar la energía o meter otro tema encima.",
    LABEL_SECOND_DROP: "La segunda subida fuerte del tema.",
    LABEL_EXIT: "Desde acá conviene empezar a sacarlo y entrar con el próximo.",
}


@dataclass(frozen=True)
class Cue:
    kind: str
    position: float
    slot: Optional[int] = None    # 0..7, sólo los hot cues
    id: Optional[int] = None      # None si no está guardado
    label: str = ""
    origin: str = MANUAL
