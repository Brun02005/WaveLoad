"""
ui/mappers/track_mapper.py
==========================
Isolates the presentation layer from the domain layer.
Responsible for converting pure Domain entities (like Track) into
ViewModel-compatible formats optimized for Qt rendering.
"""

from pathlib import Path
from typing import Dict, Any, List
from domain.tags import NS_GENRE, NS_QUALITY
from services.tagging_service import quality_level
from domain.track import Track
from ui.mappers.tag_labels import tag_label

def quality_text(cutoff_hz) -> str:
    """"Baja · agudos hasta 15,8 kHz", o "—" si todavía no se midió."""
    nivel = quality_level(cutoff_hz)
    if nivel is None:
        return "—"
    khz = f"{cutoff_hz / 1000:.1f}".replace(".", ",")
    return f"{tag_label(NS_QUALITY, nivel)} · agudos hasta {khz} kHz"


def refresh_file_state(row: Dict[str, Any]) -> Dict[str, Any] | None:
    """Vuelve a mirar el disco para una fila ya armada.

    Si el archivo apareció (se volvió a descargar, se restauró de la papelera) o
    desapareció desde que se armó la fila, devuelve la fila corregida; si sigue
    igual, None. Así la lista no muestra un triángulo de algo que ya está, ni
    deja tocar algo que ya no está.
    """
    path = row.get("path")
    if not path:
        return None
    file_path = Path(path)
    exists = file_path.exists()
    if exists == (not row.get("missing")):
        return None
    fixed = dict(row, missing=not exists,
                 status="Disponible" if exists else "Archivo no encontrado")
    if exists:
        try:
            fixed["filesize"] = f"{file_path.stat().st_size / (1024 * 1024):.1f} MB"
        except OSError:
            pass
        fixed["folder"] = file_path.parent.name
    return fixed


def improvable(rows: list) -> list:
    """Las filas que vale la pena volver a descargar: tienen enlace y su calidad
    medida no es alta, o se les perdió el archivo."""
    return [
        row for row in rows
        if str(row.get("source_url") or "").startswith("http")
        and (row.get("quality_level") in ("low", "medium") or row.get("missing"))
    ]


class TrackPresentationMapper:
    """
    Maps domain.track.Track objects to dictionaries.
    Designed so that it can be easily upgraded to return a typed TrackViewModel
    dataclass in the future without breaking the LibraryWorkspace interface.
    """

    # Función ``ids -> {id: [Tag]}`` que se inyecta al arrancar. Así todas las
    # pantallas que mapean pistas (librería, colecciones, grafo) reciben sus
    # tags sin que cada una tenga que pedirlos: una consulta por lista, no por
    # fila.
    _tag_provider = None

    @classmethod
    def set_tag_provider(cls, provider) -> None:
        cls._tag_provider = provider

    @classmethod
    def _tags_for(cls, track_ids):
        if cls._tag_provider is None or not track_ids:
            return {}
        try:
            return cls._tag_provider(track_ids)
        except Exception:  # noqa: BLE001 — sin tags la tabla igual se dibuja
            import logging  # noqa: PLC0415
            logging.getLogger(__name__).exception("No se pudieron leer los tags")
            return {}

    @classmethod
    def to_presentation(cls, track: Track, tags=None) -> Dict[str, Any]:
        """
        Extracts only what is needed for presentation.
        Formatting (like duration in MM:SS) happens here or in the delegate,
        but we pass raw numbers where sorting is required (e.g. duration).
        """
        # Determine format/quality based on assets
        formats = []
        filesize = "—"
        folder = "—"
        file_path = ""
        missing = True

        for asset in track.assets:
            if asset.asset_type.name.startswith("AUDIO_"):
                formats.append(asset.asset_type.name.removeprefix("AUDIO_"))

            # Absolute path of the (first) audio asset — needed for exporting.
            if asset.asset_type.name.startswith("AUDIO") and not file_path:
                file_path = str(asset.file_path)
                missing = not asset.file_path.exists()

            # Use the first valid audio asset to extract physical metadata
            if asset.file_path.exists():
                try:
                    size_bytes = asset.file_path.stat().st_size
                    filesize = f"{size_bytes / (1024 * 1024):.1f} MB"
                except Exception:
                    pass

                # Get the name of the directory containing the file
                folder = asset.file_path.parent.name

        # Simple string for format column
        format_str = ", ".join(set(formats)) if formats else "—"

        # We assume the library tracks are fully processed and ready,
        # unless they have some error state. For now, "Ready" is default.
        status = "Disponible"

        if tags is None:
            tags = cls._tags_for([str(track.id)]).get(str(track.id), [])
        por_eje: Dict[str, List[str]] = {}
        for tag in tags:
            por_eje.setdefault(tag.namespace, []).append(tag.value)
        generos = por_eje.get(NS_GENRE, [])

        return {
            "id": str(track.id),
            "title": track.title or "—",
            "artist": track.artist or "—",
            "album": track.album or "—",
            "remix": "—",  # Future metadata extraction
            "genre": ", ".join(tag_label(NS_GENRE, g) for g in generos) or "—",
            # Los tags que edita el usuario, por eje: {"genre": ["techno"], ...}
            "tags": por_eje,
            "bpm": str(round(track.bpm)) if track.bpm else "—",
            "key": track.key_camelot or "—",
            "energy": int(track.energy) if track.energy is not None else None,
            "duration": track.duration, # Raw int for sorting
            # La medida en el audio, no la que declara el archivo.
            "quality": quality_text(track.spectral_cutoff),
            "quality_level": quality_level(track.spectral_cutoff),
            "quality_cutoff": track.spectral_cutoff,
            "format": format_str,
            "folder": folder,
            "path": file_path,
            "source_url": track.source_url,
            "date_added": track.created_at.strftime("%Y-%m-%d"),
            "status": "Archivo no encontrado" if missing else status,
            # El archivo ya no está donde la librería lo espera (borrado o
            # movido): la tabla lo marca y el menú ofrece ubicarlo o quitarlo.
            "missing": missing,

            # Additional context panel fields
            "bitrate": "—",             # Needs mutagen extraction in future
            "samplerate": "—",          # Needs mutagen extraction in future
            "filesize": filesize
        }

    @classmethod
    def to_presentation_list(cls, tracks: List[Track]) -> List[Dict[str, Any]]:
        """Optimized bulk mapping: los tags de toda la lista en una consulta."""
        tags = cls._tags_for([str(t.id) for t in tracks])
        return [cls.to_presentation(t, tags.get(str(t.id), [])) for t in tracks]
