"""
services/tracklist_service.py
=============================
Pegás el enlace de un set y devuelve los temas que sonaron. Sin Qt ni estado de la
interfaz: la red se inyecta, así que todo se prueba sin conexión.

De dónde sale el tracklist, en este orden (se usa la primera que alcanza):

1. **1001Tracklists**, si el enlace es de ahí. Es la base más completa y trae sello y
   el minuto de cada tema. A veces pide verificar que sos una persona (Cloudflare):
   eso no se saltea; se avisa y se ofrece abrirlo en el navegador y pegar el texto.
2. **Capítulos de YouTube**: muchos sets los tienen, y cada capítulo es un tema.
3. **La descripción** del video, de SoundCloud o de Mixcloud, si trae la lista.
4. **Los comentarios destacados** de YouTube: es muy común que alguien la escriba ahí.
5. **Una búsqueda en 1001Tracklists** con el título del set. Si hay uno que coincide
   bien se carga solo; si no, se muestran los parecidos para elegir.

Si nada de eso da resultado, queda el último recurso: identificar el audio
escuchándolo (``services/set_recognition_service.py``).

Mixcloud esconde el tracklist de su API pública (la lista viene vacía) y su web está
detrás de Cloudflare, así que de Mixcloud se usa sólo la descripción.
"""

import html
import logging
import re
import threading
import unicodedata
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Callable, Iterable, Optional

logger = logging.getLogger(__name__)

# De dónde salió el tracklist. La pantalla muestra el texto.
FROM_1001 = "1001tracklists"
FROM_CHAPTERS = "chapters"
FROM_DESCRIPTION = "description"
FROM_COMMENTS = "comments"
FROM_SEARCH = "1001tracklists_search"
FROM_PASTED = "pasted"
FROM_LISTENING = "listening"

SOURCE_LABELS = {
    FROM_1001: "1001Tracklists",
    FROM_CHAPTERS: "los capítulos del video",
    FROM_DESCRIPTION: "la descripción",
    FROM_COMMENTS: "un comentario del video",
    FROM_SEARCH: "1001Tracklists (búsqueda por título)",
    FROM_PASTED: "el texto que pegaste",
    FROM_LISTENING: "escuchando el audio (Shazam)",
}

# Con menos temas que esto, un texto no es un tracklist: es la descripción de un tema.
MIN_TRACKS = 3
# En los comentarios hay de todo: se pide algo más para no tomar una charla por lista.
MIN_TRACKS_IN_COMMENTS = 5
COMMENTS_TO_READ = 60
# Qué tan parecido tiene que ser el título de 1001Tracklists para cargarlo sin preguntar.
AUTO_PICK_SIMILARITY = 0.6

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)
TL_BASE = "https://www.1001tracklists.com"


class TracklistBlockedError(RuntimeError):
    """1001Tracklists pidió verificar que es una persona. No se intenta saltear."""


# ------------------------------------------------------------------------------
# Modelo
# ------------------------------------------------------------------------------

_ID_WORDS = {"id", "?", "??", "???", "unknown", "desconocido", "tba", "unreleased id"}


@dataclass(frozen=True)
class TracklistEntry:
    position: int
    artist: str
    title: str
    start: Optional[int] = None      # segundos desde el comienzo del set
    label: str = ""

    @property
    def is_id(self) -> bool:
        """Un tema sin identificar ("ID - ID"): no hay nada que buscar."""
        return self.title.strip().casefold() in _ID_WORDS

    @property
    def name(self) -> str:
        return f"{self.artist} - {self.title}" if self.artist else self.title

    @property
    def search_query(self) -> str:
        return " ".join(f"{self.artist} {self.title}".split())


@dataclass
class Tracklist:
    url: str
    title: str = ""
    uploader: str = ""
    duration: Optional[int] = None
    source: str = ""                 # una de las FROM_*; "" si no se encontró
    entries: list = field(default_factory=list)
    # 1001Tracklists: (título, enlace) parecidos, cuando ninguno coincidía bien
    candidates: list = field(default_factory=list)
    # Por qué no hay lista, o qué conviene hacer, en una frase para la pantalla
    note: str = ""
    # Se puede escuchar el audio (para identificarlo con Shazam)
    listenable: bool = False

    @property
    def found(self) -> bool:
        return bool(self.entries)

    def as_text(self) -> str:
        """Para copiar: una línea por tema, con el minuto si se conoce."""
        lines = []
        for entry in self.entries:
            time = f"[{format_time(entry.start)}] " if entry.start is not None else ""
            label = f" [{entry.label}]" if entry.label else ""
            lines.append(f"{entry.position:02d}. {time}{entry.name}{label}")
        return "\n".join(lines)


def format_time(seconds: Optional[int]) -> str:
    if seconds is None:
        return ""
    hours, rest = divmod(int(seconds), 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def parse_time(text: str) -> Optional[int]:
    parts = [int(p) for p in text.split(":")]
    seconds = 0
    for part in parts:
        seconds = seconds * 60 + part
    return seconds


# ------------------------------------------------------------------------------
# Texto libre: descripciones, comentarios, capítulos y lo que se pega a mano
# ------------------------------------------------------------------------------

_TIME = r"(?:\d{1,2}:)?\d{1,2}:\d{2}"
_TIME_AT_START = re.compile(rf"^[\[(]?(?P<t>{_TIME})[\])]?(?:\s*[-–—|:.]+)?\s+")
_TIME_AT_END = re.compile(rf"\s*[-–—|]?\s*[\[(]?(?P<t>{_TIME})[\])]?$")
_NUMBER = re.compile(r"^(?:#?\d{1,3}\s*[.):\]]|\[\d{1,3}\]|\d{1,3}\s+[-–—](?=\s))\s*")
_BULLET = re.compile(r"^(?:[•*►▶·○●♪♫]|[-–—](?=\s))\s*")
_MASHUP = re.compile(r"^(?:w/|with)\s+", re.IGNORECASE)
_SEPARATOR = re.compile(r"\s+[-–—]\s+|\s+[-–—](?=[A-Z0-9])|(?<=[a-z0-9)])[-–—]\s+")
_LABEL = re.compile(r"\s*\[([^\]]{2,40})\]\s*$")
_VERSION_WORDS = re.compile(r"\b(remix|mix|edit|bootleg|vip|dub|rework|flip|version|cut|live)\b", re.I)
_URL = re.compile(r"https?://|www\.|\.com\b|\.ly/", re.IGNORECASE)
_EMAIL = re.compile(r"\S+@\S+\.\w+")
_HEADER = re.compile(r"^(?:track\s*-?\s*list|set\s*list|playlist|tracks?)\b\s*:?\s*$", re.IGNORECASE)
_WHITESPACE = re.compile(r"\s+")


def _clean(text: str) -> str:
    text = _WHITESPACE.sub(" ", text or "").strip()
    return text.strip(" \"'“”‘’")


def parse_line(line: str, position: int, time_alone_is_enough: bool = False) -> Optional[TracklistEntry]:
    """Una línea de tracklist, o None si no lo es.

    Entiende las formas en que se escriben a mano: "01. Artista - Tema",
    "[00:00] Artista - Tema", "1) 12:30 Artista – Tema [SELLO]", "Artista - Tema 1:02:03".
    Sin guión entre artista y tema sólo vale si trae el minuto (un capítulo "Intro").
    """
    text = _clean(line)
    if not text or len(text) > 200 or _URL.search(text) or _EMAIL.search(text):
        return None
    if _HEADER.match(text):
        return None
    text = _BULLET.sub("", text)
    text = _MASHUP.sub("", text)

    numbered = False
    match = _NUMBER.match(text)
    if match and not _TIME_AT_START.match(text):
        numbered = True
        text = text[match.end():]

    start = None
    match = _TIME_AT_START.match(text)
    if match:
        start = parse_time(match.group("t"))
        text = text[match.end():]
        # "00:00 01. Artista - Tema"
        match = _NUMBER.match(text)
        if match:
            numbered = True
            text = text[match.end():]
    else:
        match = _TIME_AT_END.search(text)
        if match and match.start() > 0:
            start = parse_time(match.group("t"))
            text = text[:match.start()]
    text = _BULLET.sub("", _clean(text))

    label = ""
    match = _LABEL.search(text)
    if match and not _VERSION_WORDS.search(match.group(1)):
        label = match.group(1).strip()
        text = text[:match.start()]

    parts = _SEPARATOR.split(text, maxsplit=1)
    if len(parts) == 2:
        artist, title = _clean(parts[0]), _clean(parts[1])
    elif start is not None or numbered or time_alone_is_enough:
        artist, title = "", _clean(text)
    else:
        return None
    if not title or len(title) > 120 or len(artist) > 120:
        return None
    if not artist and not (start is not None or time_alone_is_enough):
        return None
    if not re.search(r"[^\W\d_]", title):
        return None  # sólo números o signos: no es un nombre
    return TracklistEntry(position, artist, title, start, label)


def parse_text(text: str, minimum: int = MIN_TRACKS) -> list:
    """Todos los temas que haya en un texto, en orden. Lista vacía si no parece un
    tracklist: menos de ``minimum`` temas, o temas sueltos en medio de prosa."""
    entries = []
    for line in (text or "").splitlines():
        entry = parse_line(line, len(entries) + 1)
        if entry is None:
            continue
        if entries and entry.name.casefold() == entries[-1].name.casefold():
            continue  # la misma línea repetida
        entries.append(entry)
    if len(entries) < minimum:
        return []
    # Una lista de verdad tiene orden: minutos que no retroceden, o al menos varias
    # líneas seguidas. Si los minutos van para atrás, se los descarta (no se inventan).
    times = [e.start for e in entries if e.start is not None]
    if times and any(b < a for a, b in zip(times, times[1:])):
        entries = [TracklistEntry(e.position, e.artist, e.title, None, e.label) for e in entries]
    return entries


def entries_from_chapters(chapters: Optional[Iterable]) -> list:
    chapters = list(chapters or [])
    if len(chapters) < MIN_TRACKS:
        return []
    entries = []
    for chapter in chapters:
        title = chapter.get("title") or ""
        start = chapter.get("start_time")
        entry = parse_line(title, len(entries) + 1, time_alone_is_enough=True)
        if entry is None:
            continue
        if start is not None:
            entry = TracklistEntry(entry.position, entry.artist, entry.title, int(start), entry.label)
        entries.append(entry)
    # Capítulos tipo "Intro / Parte 1 / Parte 2" no son temas: sin ningún guión no sirve.
    if sum(1 for e in entries if e.artist) < max(MIN_TRACKS, len(entries) // 2):
        return []
    return entries


def best_comment(comments: Optional[Iterable]) -> list:
    """El comentario que más temas tiene, si alcanza."""
    best = []
    for comment in comments or []:
        entries = parse_text(comment.get("text") or "", MIN_TRACKS_IN_COMMENTS)
        if len(entries) > len(best):
            best = entries
    return best


# ------------------------------------------------------------------------------
# 1001Tracklists
# ------------------------------------------------------------------------------

_TL_ITEM = re.compile(r'<div[^>]+class="[^"]*\btlpItem\b[^"]*"[^>]*>')
_TL_META = re.compile(r'<meta\s+itemprop="(?P<k>name|byArtist|publisher)"\s+content="(?P<v>[^"]*)"')
_TL_CUE = re.compile(r'_cue_seconds"[^>]*value="(\d+)"')
_TL_NUMBER = re.compile(r'_tracknumber_value"[^>]*>\s*([^<]*?)\s*<')
_TL_VALUE = re.compile(r'<span class="trackValue[^"]*"[^>]*>(.*?)</span>\s*(?:<span title="copy|</div>)', re.S)
_OG_TITLE = re.compile(r'<meta\s+property="og:title"\s+content="([^"]*)"')
_TAGS = re.compile(r"<[^>]+>")
_TL_LINK = re.compile(r'<a[^>]+href="(?P<href>/tracklist/[^"#]+)"[^>]*>(?P<text>.*?)</a>', re.S)


def is_1001_url(url: str) -> bool:
    host = urllib.parse.urlparse(url or "").netloc.lower()
    return host.endswith("1001tracklists.com")


def _text(fragment: str) -> str:
    return _clean(html.unescape(_TAGS.sub("", html.unescape(fragment or ""))))


def parse_1001_page(page: str) -> tuple:
    """(título, temas) de una página de tracklist de 1001Tracklists."""
    chunks = _TL_ITEM.split(page or "")[1:]
    if not chunks and "challenges.cloudflare.com" in (page or ""):
        raise TracklistBlockedError("1001Tracklists pidió verificar que sos una persona.")
    title_match = _OG_TITLE.search(page or "")
    title = _text(title_match.group(1)) if title_match else ""

    entries = []
    for chunk in chunks:
        metas = {m.group("k"): _text(m.group("v")) for m in _TL_META.finditer(chunk)}
        name = metas.get("name", "")
        artist = metas.get("byArtist", "")
        if not name:
            value = _TL_VALUE.search(chunk)
            name = _text(value.group(1)) if value else ""
        if not name:
            continue
        if artist and name.startswith(f"{artist} - "):
            title_text = name[len(artist) + 3:]
        else:
            parsed = parse_line(name, 0)
            artist, title_text = (parsed.artist, parsed.title) if parsed else (artist, name)
        cue = _TL_CUE.search(chunk)
        start = int(cue.group(1)) if cue else None
        entries.append(TracklistEntry(len(entries) + 1, artist, title_text, start,
                                      metas.get("publisher", "")))
    # 1001Tracklists pone 0 cuando no sabe el minuto: si no hay ninguno, no hay minutos.
    if not any(e.start for e in entries):
        entries = [TracklistEntry(e.position, e.artist, e.title, None, e.label) for e in entries]
    return title, entries


def parse_1001_search(page: str) -> list:
    """(título, enlace) de los tracklists de una página de resultados, sin repetir."""
    seen, results = set(), []
    for match in _TL_LINK.finditer(page or ""):
        url = urllib.parse.urljoin(TL_BASE, match.group("href"))
        text = _text(match.group("text"))
        if url in seen or not text:
            continue
        seen.add(url)
        results.append((text, url))
    return results


# ------------------------------------------------------------------------------
# Parecido entre títulos
# ------------------------------------------------------------------------------

_SET_NOISE = re.compile(
    r"\b(full|set|dj|live|mix|stream|video|official|hd|4k|at|from|the|en|vivo|in)\b",
    re.IGNORECASE,
)
_YEAR_OR_DATE = re.compile(r"\b\d{4}(?:-\d{2}-\d{2})?\b")


def _words(text: str) -> set:
    text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().casefold()
    return {w for w in re.findall(r"[^\W_]+", _SET_NOISE.sub(" ", text)) if len(w) > 1}


def similarity(a: str, b: str) -> float:
    """Qué tanto se parecen dos títulos de sets: palabras en común sobre las del más corto."""
    wa, wb = _words(a), _words(b)
    if not wa or not wb:
        return 0.0
    return len(wa & wb) / min(len(wa), len(wb))


def search_terms(title: str) -> str:
    """Qué buscar en 1001Tracklists a partir del título del video."""
    text = re.sub(r"[\[(][^\])]*[\])]", " ", title or "")   # (Full Set), [4K]...
    text = text.replace("|", " ").replace("@", " ")
    text = _YEAR_OR_DATE.sub(" ", text)
    return " ".join(text.split())[:80]


# ------------------------------------------------------------------------------
# Acceso real a la red
# ------------------------------------------------------------------------------

def http_get(url: str, data: Optional[dict] = None, timeout: float = 20.0) -> str:
    body = urllib.parse.urlencode(data).encode() if data is not None else None
    request = urllib.request.Request(url, data=body, headers={
        "User-Agent": USER_AGENT,
        "Accept-Language": "en-US,en;q=0.9,es;q=0.8",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    })
    with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310 — sólo https
        charset = response.headers.get_content_charset() or "utf-8"
        return response.read().decode(charset, "replace")


def _ytdlp_info(url: str, comments: bool = False) -> dict:
    """Título, descripción, capítulos (y comentarios) sin bajar el audio."""
    import yt_dlp  # noqa: PLC0415
    from core.ytdlp_runtime import ytdlp_options  # noqa: PLC0415
    from services.cookie_service import cookie_service  # noqa: PLC0415

    options = ytdlp_options(quiet=True, no_warnings=True, skip_download=True, noplaylist=True,
                            socket_timeout=20, ignore_no_formats_error=True)
    cookie_file = cookie_service.get_cookie_file()
    if cookie_file:
        options["cookiefile"] = cookie_file
    if comments:
        options["getcomments"] = True
        options["extractor_args"] = {"youtube": {
            "max_comments": [str(COMMENTS_TO_READ), str(COMMENTS_TO_READ), "0", "0"],
            "comment_sort": ["top"],
        }}
    with yt_dlp.YoutubeDL(options) as ydl:
        # process=False no resuelve formatos: es bastante más rápido. Los comentarios
        # sí necesitan el procesamiento completo.
        info = ydl.extract_info(url, download=False, process=comments)
    if info and info.get("_type") == "playlist":
        entries = [e for e in info.get("entries") or [] if e]
        info = entries[0] if entries else info
    return info or {}


# ------------------------------------------------------------------------------
# El servicio
# ------------------------------------------------------------------------------

Progress = Callable[[str], None]


class TracklistService:
    """Arma el tracklist de un set. Recuerda cada enlace durante la sesión."""

    def __init__(self, info: Callable = _ytdlp_info, get: Callable = http_get):
        self._info = info
        self._get = get
        self._cache: dict = {}
        self._lock = threading.Lock()

    def cached(self, url: str) -> Optional[Tracklist]:
        with self._lock:
            return self._cache.get(url.strip())

    def analyze(self, url: str, progress: Optional[Progress] = None, force: bool = False) -> Tracklist:
        """Bloquea. Lanza sólo si el enlace no se pudo leer; un set sin lista no es error
        (vuelve con ``found`` en falso y una nota)."""
        url = (url or "").strip()
        if not force:
            known = self.cached(url)
            if known is not None:
                return known
        say = progress or (lambda _text: None)
        result = self._from_1001(url, say) if is_1001_url(url) else self._from_media(url, say)
        if result.found:
            with self._lock:
                self._cache[url] = result
        return result

    def from_text(self, text: str, title: str = "", url: str = "") -> Tracklist:
        """Lo que el usuario pegó a mano, por ejemplo copiado de 1001Tracklists."""
        entries = parse_text(text, minimum=1)
        note = "" if entries else (
            "No encontré temas en el texto. Cada tema tiene que ir en su línea, "
            "como \"Artista - Tema\"."
        )
        return Tracklist(url, title, source=FROM_PASTED if entries else "", entries=entries, note=note)

    # --- fuentes -------------------------------------------------------------------

    def _from_1001(self, url: str, say: Progress) -> Tracklist:
        say("Leyendo 1001Tracklists…")
        try:
            title, entries = parse_1001_page(self._get(url))
        except TracklistBlockedError:
            return Tracklist(url, note=(
                "1001Tracklists pidió verificar que sos una persona, y eso no lo hago por vos. "
                "Abrilo en el navegador, copiá la lista y pegala con \"Pegar tracklist\"."
            ))
        note = "" if entries else "La página de 1001Tracklists no tiene temas cargados."
        return Tracklist(url, title, source=FROM_1001 if entries else "", entries=entries, note=note)

    def _from_media(self, url: str, say: Progress) -> Tracklist:
        say("Leyendo el enlace…")
        info = self._info(url)
        result = Tracklist(
            url=info.get("webpage_url") or url,
            title=info.get("title") or "",
            uploader=info.get("uploader") or info.get("channel") or "",
            duration=int(info["duration"]) if info.get("duration") else None,
            listenable=True,
        )

        entries = entries_from_chapters(info.get("chapters"))
        if entries:
            return self._found(result, FROM_CHAPTERS, entries)

        entries = parse_text(info.get("description") or "")
        if entries:
            return self._found(result, FROM_DESCRIPTION, entries)

        if "youtube" in (info.get("extractor_key") or info.get("extractor") or "").lower():
            say("Buscando el tracklist en los comentarios…")
            try:
                entries = best_comment(self._info(url, comments=True).get("comments"))
            except Exception as exc:  # noqa: BLE001 — sin comentarios se sigue con lo demás
                logger.info("No se pudieron leer los comentarios de %s: %s", url, exc)
                entries = []
            if entries:
                return self._found(result, FROM_COMMENTS, entries)

        return self._search_1001(result, say)

    def _search_1001(self, result: Tracklist, say: Progress) -> Tracklist:
        terms = search_terms(result.title)
        if not terms:
            result.note = "El set no trae tracklist y no tiene título para buscarlo."
            return result
        say("Buscando el set en 1001Tracklists…")
        try:
            page = self._get(f"{TL_BASE}/search/result.php",
                             {"main_search": terms, "search_selection": "9"})
            candidates = parse_1001_search(page)[:8]
        except Exception as exc:  # noqa: BLE001 — la búsqueda es un extra
            logger.info("Falló la búsqueda en 1001Tracklists: %s", exc)
            candidates = []

        ranked = sorted(candidates, key=lambda c: similarity(result.title, c[0]), reverse=True)
        if ranked and similarity(result.title, ranked[0][0]) >= AUTO_PICK_SIMILARITY:
            say("Leyendo 1001Tracklists…")
            try:
                title, entries = parse_1001_page(self._get(ranked[0][1]))
            except Exception as exc:  # noqa: BLE001 — queda como candidato para abrir a mano
                logger.info("No se pudo leer %s: %s", ranked[0][1], exc)
                entries = []
            if entries:
                result.candidates = ranked[1:]
                result.note = f"Encontrado en 1001Tracklists como \"{title or ranked[0][0]}\"."
                return self._found(result, FROM_SEARCH, entries)

        result.candidates = ranked
        if ranked:
            result.note = (
                "El set no trae tracklist. Estos de 1001Tracklists se parecen: abrí el que "
                "corresponda, copiá la lista y pegala, o identificá los temas escuchando el audio."
            )
        else:
            result.note = (
                "El set no trae tracklist en la descripción, los capítulos ni los comentarios. "
                "Podés identificar los temas escuchando el audio."
            )
        return result

    @staticmethod
    def _found(result: Tracklist, source: str, entries: list) -> Tracklist:
        result.source = source
        result.entries = entries
        return result


# ------------------------------------------------------------------------------
# Cruce con la librería y búsqueda de cada tema para escucharlo o bajarlo
# ------------------------------------------------------------------------------

def library_index(rows: Iterable) -> dict:
    """{clave de canción: fila} de la librería, para cruzar rápido muchas entradas."""
    from services.recommendation_service import song_key  # noqa: PLC0415
    index = {}
    for row in rows:
        artist = row.get("artist")
        key = song_key("" if artist == "—" else artist, row.get("title"))
        if key:
            index.setdefault(key, row)
    return index


def find_in_library(entry: TracklistEntry, index: dict) -> Optional[dict]:
    """La fila de la librería que es este tema, o None. Igual nombre sin importar cómo
    está escrito; también vale si en la librería el título dice algo más ("Original
    Mix", el sello) mientras artista y tema estén enteros."""
    if entry.is_id or not entry.artist:
        return None
    from services.recommendation_service import song_key  # noqa: PLC0415
    key = song_key(entry.artist, entry.title)
    if len(key) < 2:
        return None
    if key in index:
        return index[key]
    for other, row in index.items():
        if key <= other and len(other) - len(key) <= 2:
            return row
    return None


def find_online(entry: TracklistEntry, fetch: Optional[Callable] = None):
    """El primer resultado de YouTube para el tema (una ``Recommendation``), o None."""
    from services.recommendation_service import (  # noqa: PLC0415
        YOUTUBE, _entry_to_recommendation, fetch_entries,
    )
    fetch = fetch or fetch_entries
    found = fetch(f"ytsearch3:{entry.search_query}", 3)
    for item in found:
        recommendation = _entry_to_recommendation(item, YOUTUBE)
        # Que no sea otro set entero: si dura más de 15 minutos, se sigue con el próximo.
        if recommendation and (recommendation.duration or 0) <= 15 * 60:
            return recommendation
    return None
