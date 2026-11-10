"""
services/recommendation_service.py
==================================
A partir de una canción, busca temas nuevos en internet. Sin Qt ni estado de la
interfaz: las búsquedas se inyectan, y las reales usan yt-dlp sin descargar nada.

Cada fuente da algo distinto, y la pantalla lo dice así:

* **YouTube** tiene una lista de reproducción automática por tema ("radio"): son
  recomendaciones de verdad, armadas por YouTube.
* **SoundCloud** no ofrece relacionados sin una cuenta de sus API, así que se hace
  una búsqueda por artista y título: trae edits, remixes y más del artista.

Spotify no está porque cerró recomendaciones y datos de audio a las apps nuevas, y
de todos modos no deja bajar audio. Un enlace de Spotify pegado en Descargas sigue
funcionando (ver ``services/spotify_resolver.py``).
"""

import logging
import re
import threading
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Callable, Iterable, Optional

import yt_dlp
from core.ytdlp_runtime import ytdlp_options

logger = logging.getLogger(__name__)

YOUTUBE = "youtube"
SOUNDCLOUD = "soundcloud"

# Fuera de este rango no es un tema para mezclar: previews de 30 s y sets de horas.
MIN_SECONDS = 60
MAX_SECONDS = 15 * 60

YOUTUBE_FETCH = 30
# Pocas por fuente: con 15 de YouTube, SoundCloud quedaba fuera de la vista.
YOUTUBE_KEEP = 10
SOUNDCLOUD_FETCH = 20
SOUNDCLOUD_KEEP = 10

_YOUTUBE_ID = re.compile(r"(?:[?&]v=|youtu\.be/|/shorts/)([\w-]{11})")
_TOPIC = re.compile(r"\s*-\s*topic\s*$", re.IGNORECASE)
# Lo que los títulos agregan sin que cambie de qué canción se trata. "Dub Remix" o
# "Club Mix" no están acá a propósito: esas sí son otra versión.
_NOISE = re.compile(
    r"\b(official|oficial|music|video|videoclip|audio|lyrics?|letra|visuali[sz]er|"
    r"hd|hq|4k|topic|feat|ft|original mix|klickaud)\b",
    re.IGNORECASE,
)
_SEARCH_NOISE = re.compile(
    r"[(\[][^)\]]*\b(official|oficial|video|audio|lyrics?|letra|visuali[sz]er)\b[^)\]]*[)\]]"
    r"|_klickaud",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Seed:
    """La canción de la que se parte."""
    title: str
    artist: str = ""
    source_url: str = ""

    @classmethod
    def from_row(cls, row: dict) -> "Seed":
        artist = row.get("artist") or ""
        return cls(row.get("title") or "", "" if artist == "—" else artist,
                   row.get("source_url") or "")


@dataclass(frozen=True)
class Recommendation:
    url: str
    title: str
    artist: str
    source: str
    duration: Optional[int] = None


def youtube_id(url: Optional[str]) -> Optional[str]:
    match = _YOUTUBE_ID.search(url or "")
    return match.group(1) if match else None


def clean_artist(name: Optional[str]) -> str:
    return _TOPIC.sub("", name or "").strip()


def search_query(seed: Seed) -> str:
    """Qué escribir en un buscador para encontrar esta canción."""
    title = " ".join(_SEARCH_NOISE.sub(" ", seed.title).split())
    # "Artista - Tema" ya nombra al artista, y el que subió el archivo muchas veces
    # es un canal cualquiera que sólo ensucia la búsqueda.
    if " - " in title:
        return title
    return " ".join(f"{clean_artist(seed.artist)} {title}".split())


def song_key(artist: Optional[str], title: Optional[str]) -> frozenset:
    """Identifica una canción sin importar cómo esté escrita: "Artista - Tema
    (Official Video)" y "Tema" del canal "Artista - Topic" dan lo mismo, y un remix
    no da lo mismo que el original."""
    text = _NOISE.sub(" ", f"{artist or ''} {title or ''}")
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().casefold()
    return frozenset(re.findall(r"[^\W_]+", text))


def fits_a_set(duration) -> bool:
    return duration is None or MIN_SECONDS <= duration <= MAX_SECONDS


def _entry_to_recommendation(entry: dict, source: str) -> Optional[Recommendation]:
    url = entry.get("webpage_url") or entry.get("url")
    title = (entry.get("title") or "").strip()
    if not url or not title:
        return None
    duration = entry.get("duration")
    artist = clean_artist(entry.get("uploader") or entry.get("channel"))
    return Recommendation(url, title, artist, source, int(duration) if duration else None)


# ------------------------------------------------------------------------------
# Acceso real a las fuentes
# ------------------------------------------------------------------------------

_BASE_OPTIONS = {
    "quiet": True, "no_warnings": True, "skip_download": True, "socket_timeout": 15,
}


def fetch_entries(url: str, limit: int) -> list:
    """Lista sin entrar a cada resultado: es lo que hace rápida a la búsqueda."""
    options = ytdlp_options(**_BASE_OPTIONS, extract_flat=True, playlistend=limit)
    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(url, download=False)
    return [e for e in (info or {}).get("entries") or [] if e]


def is_playable(url: str) -> bool:
    """Si se puede escuchar y bajar. En SoundCloud buena parte de los temas de sello
    tiene DRM, y eso sólo se sabe al pedir el tema: esos no se ofrecen."""
    options = ytdlp_options(**_BASE_OPTIONS, format="bestaudio/best")
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:  # noqa: BLE001 — cualquier fallo quiere decir "no se ofrece"
        logger.debug("Descartado %s: %s", url, exc)
        return False
    if "preview" in str((info or {}).get("format_id") or ""):
        return False  # los 30 s de muestra de SoundCloud Go+
    return bool(info) and fits_a_set(info.get("duration"))


def related_on_youtube(seed: Seed, fetch: Callable = fetch_entries) -> list:
    video = youtube_id(seed.source_url)
    if not video:
        # Importada de una carpeta, o bajada de otro lado: se la busca primero.
        found = fetch(f"ytsearch1:{search_query(seed)}", 1)
        video = found[0].get("id") if found else None
        if not video:
            return []

    radios = (
        f"https://music.youtube.com/watch?v={video}&list=RDAMVM{video}",
        f"https://www.youtube.com/watch?v={video}&list=RD{video}",
    )
    entries, error = [], None
    for radio in radios:
        try:
            entries = fetch(radio, YOUTUBE_FETCH)
        except Exception as exc:  # noqa: BLE001 — se prueba con la otra
            error = exc
            continue
        if entries:
            break
    if not entries and error is not None:
        raise error

    results = (_entry_to_recommendation(e, YOUTUBE) for e in entries if e.get("id") != video)
    return [r for r in results if r and fits_a_set(r.duration)]


def versions_on_soundcloud(seed: Seed, fetch: Callable = fetch_entries,
                           playable: Callable = is_playable) -> list:
    entries = fetch(f"scsearch{SOUNDCLOUD_FETCH}:{search_query(seed)}", SOUNDCLOUD_FETCH)
    results = (_entry_to_recommendation(e, SOUNDCLOUD) for e in entries)
    candidates = [r for r in results if r and fits_a_set(r.duration)]
    with ThreadPoolExecutor(max_workers=6) as pool:
        verdicts = list(pool.map(lambda r: playable(r.url), candidates))
    return [r for r, ok in zip(candidates, verdicts) if ok]


# ------------------------------------------------------------------------------
# Lo que se muestra
# ------------------------------------------------------------------------------

def not_owned(results: Iterable, seed: Seed, library_rows: Iterable, limit: int) -> list:
    """Saca lo que ya está en la librería, la propia canción y las repetidas,
    respetando el orden de la fuente: el primero es el más relacionado."""
    results = list(results)
    urls, videos, keys = set(), set(), {song_key(seed.artist, seed.title)}
    for row in library_rows:
        url = row.get("source_url") or ""
        urls.add(url)
        video = youtube_id(url)
        if video:
            videos.add(video)
        keys.add(song_key(row.get("artist"), row.get("title")))

    kept = []
    for result in results:
        key = song_key(result.artist, result.title)
        if result.url in urls or youtube_id(result.url) in videos or key in keys:
            continue
        keys.add(key)
        kept.append(result)
    return kept[:limit]


class RecommendationService:
    """Recuerda cada búsqueda durante la sesión: volver a una canción ya vista es
    inmediato y no le pega de nuevo a YouTube."""

    LIMITS = {YOUTUBE: YOUTUBE_KEEP, SOUNDCLOUD: SOUNDCLOUD_KEEP}

    def __init__(self, sources: Optional[dict] = None):
        self.sources = sources or {YOUTUBE: related_on_youtube, SOUNDCLOUD: versions_on_soundcloud}
        self._cache: dict = {}
        self._lock = threading.Lock()

    def search(self, source: str, seed: Seed, force: bool = False) -> list:
        """Lanza si la fuente falla; un fallo no queda recordado."""
        key = (source, seed.source_url or search_query(seed))
        if not force:
            with self._lock:
                if key in self._cache:
                    return self._cache[key]
        results = self.sources[source](seed)
        with self._lock:
            self._cache[key] = results
        return results
