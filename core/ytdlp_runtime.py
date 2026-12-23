"""
core/ytdlp_runtime.py
=====================
Opciones de yt-dlp que dependen de la computadora.

YouTube resuelve con JavaScript los controles que separan a un navegador de un programa,
y yt-dlp los resuelve igual si encuentra un intérprete: deno, Node.js o bun. Sin ninguno
sigue funcionando, pero con menos formatos y más bloqueos ("Sign in to confirm you're not
a bot"). Se usa el que haya instalado; si no hay, la app anda como antes.
"""

import shutil
from functools import lru_cache

# El orden de preferencia de yt-dlp: deno viene habilitado por defecto.
_RUNTIMES = ("deno", "node", "bun")


@lru_cache(maxsize=1)
def js_runtime() -> tuple:
    """(nombre, ruta) del primer intérprete instalado, o () si no hay ninguno."""
    for name in _RUNTIMES:
        path = shutil.which(name)
        if path:
            return name, path
    return ()


def ytdlp_options(**options) -> dict:
    """Las opciones pedidas, más el intérprete de JavaScript si hay uno."""
    runtime = js_runtime()
    if runtime:
        options.setdefault("js_runtimes", {runtime[0]: {"path": runtime[1]}})
    return options
