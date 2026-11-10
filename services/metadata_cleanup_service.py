"""
services/metadata_cleanup_service.py
====================================
Deja títulos y artistas como los escribiría una persona. Lo que viene de YouTube y de
las páginas de descarga trae ruido: "Maxx - Topic" como artista, "(Official Video)" en
el título, "_KLICKAUD" al final, o el artista metido dentro del título porque lo subió
un sello.

Conservador a propósito: corregir mal es peor que no corregir, porque el nombre se usa
para detectar duplicados y armar sets. Sólo propone, y el usuario elige qué aplicar.
"""

import re
from dataclasses import dataclass
from typing import Optional

from services.filename_cleaner_service import clean_name, looks_mangled

_TOPIC = re.compile(r"\s*-\s*topic\s*$", re.IGNORECASE)
_VEVO = re.compile(r"(?<=[a-z])VEVO$")
# Agregados que no son parte del nombre del tema. Remix, Extended Mix o Edit sí lo son.
_NOISE = re.compile(
    r"\s*[\(\[](?:official\s+)?(?:music\s+)?(?:video|videoclip|audio|lyrics?|lyric video|letra|"
    r"visuali[sz]er|hd|hq|4k|free\s*(?:download|dl)|out now|premiere)(?:\s+oficial)?[\)\]]",
    re.IGNORECASE,
)
_OFFICIAL = re.compile(r"\s*[\(\[]\s*(?:video|audio)\s+oficial\s*[\)\]]", re.IGNORECASE)
_PIPE_TAIL = re.compile(r"\s+\|\s+.*$")
_STARS_TAIL = re.compile(r"\s+\*\*.*$")   # "Suga (Extended Mix) ** Classic, House..."
# "Tema - German Remix": después del guion va la versión, no el título.
_VERSION_ONLY = re.compile(r"^[\w' ]{0,30}\b(?:remix|mix|edit|version|versión|dub|bootleg|rework)$",
                           re.IGNORECASE)
# "Tema - Remastered 2011": lo que va después del guion no es el título, así que el de
# antes tampoco es el artista.
_NOT_A_TITLE = re.compile(
    r"^(?:remaster(?:ed)?|radio edit|live|en vivo|version|versión|edit|mono|stereo|bonus|"
    r"acoustic|instrumental|official|oficial)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class MetadataFix:
    track_id: str
    old_title: str
    new_title: str
    old_artist: str
    new_artist: str
    reasons: tuple

    @property
    def changed(self) -> bool:
        return self.old_title != self.new_title or self.old_artist != self.new_artist


def clean_artist(artist: str) -> str:
    artist = _TOPIC.sub("", artist or "").strip()
    return _VEVO.sub("", artist).strip()


def clean_title(title: str) -> str:
    title = _NOISE.sub("", title or "")
    title = _OFFICIAL.sub("", title)
    title = _PIPE_TAIL.sub("", title)
    title = _STARS_TAIL.sub("", title)
    return re.sub(r"\s{2,}", " ", title).strip(" -_")


def propose(track_id: str, title: str, artist: Optional[str]) -> MetadataFix:
    old_title, old_artist = title or "", artist or ""
    reasons = []
    new_title, new_artist = old_title, old_artist

    if looks_mangled(new_title):
        parsed = clean_name(new_title)
        if parsed.changed:
            new_title = parsed.title
            reasons.append("nombre de archivo de una página de descargas")
            if parsed.artist and not clean_artist(new_artist):
                new_artist = parsed.artist

    cleaned_artist = clean_artist(new_artist)
    # Un canal "- Topic" lo arma YouTube Music con el artista real: el título ya es sólo
    # el título, y partirlo lo rompería ("How Deep Is Your Love - UK HOUSE").
    from_topic = bool(_TOPIC.search(new_artist))
    if cleaned_artist != new_artist:
        reasons.append("canal de YouTube en lugar del artista")
        new_artist = cleaned_artist

    cleaned_title = clean_title(new_title)
    if cleaned_title != new_title and cleaned_title:
        reasons.append("agregados como \"Official Video\"")
        new_title = cleaned_title

    # "Artista - Tema" dentro del título, subido por un canal que no es el artista.
    if " - " in new_title and not from_topic:
        left, _, right = new_title.partition(" - ")
        left, right = left.strip(), right.strip()
        same = left.casefold() == new_artist.casefold()
        # "Tema - UK HOUSE": en mayúsculas y corto, después de un título normal, es una
        # etiqueta de estilo, no el título. Sin esto, limpiar dos veces cambiaba otra vez.
        is_tag = right.isupper() and len(right.split()) <= 3 and not left.isupper()
        if left and right and not is_tag and not _NOT_A_TITLE.match(right) and not _VERSION_ONLY.match(right):
            if same:
                new_title = right
                reasons.append("el artista repetido en el título")
            elif "(" in left and "(" not in right:
                # "Tema (Remix) - Artista": al revés de lo habitual.
                new_artist, new_title = right, left
                reasons.append("el artista estaba dentro del título")
            elif new_artist.casefold() not in left.casefold():
                new_artist, new_title = left, right
                reasons.append("el artista estaba dentro del título")

    return MetadataFix(str(track_id), old_title, new_title, old_artist, new_artist, tuple(reasons))


def plan(rows) -> list:
    """Sólo lo que cambiaría. ``rows`` son filas de la tabla (id, title, artist)."""
    fixes = []
    for row in rows:
        artist = row.get("artist")
        fix = propose(row.get("id"), row.get("title") or "", "" if artist == "—" else artist)
        if fix.changed:
            fixes.append(fix)
    return fixes


def write_file_tags(path, title: str, artist: str) -> bool:
    """Para que Rekordbox y compañía vean el nombre corregido. Sólo MP3; best effort."""
    from pathlib import Path  # noqa: PLC0415
    try:
        from mutagen.id3 import ID3, ID3NoHeaderError, TIT2, TPE1  # noqa: PLC0415
        target = Path(path)
        if not target.exists() or target.suffix.lower() != ".mp3":
            return False
        try:
            tags = ID3(str(target))
        except ID3NoHeaderError:
            tags = ID3()
        tags.setall("TIT2", [TIT2(encoding=3, text=title)])
        if artist:
            tags.setall("TPE1", [TPE1(encoding=3, text=artist)])
        tags.save(str(target))
        return True
    except Exception:  # noqa: BLE001 — el nombre en la librería ya quedó bien
        return False
