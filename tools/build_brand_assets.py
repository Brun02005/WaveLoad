"""Genera los archivos de marca a partir de ``ui/theme/brand.py``.

- ``waveload_icon.ico``: el ícono del .exe, dibujado a cada tamaño. Reducir uno
  solo hasta 16 px cierra el canal negro de la marca.
- ``brand/*.svg``: el logo en vector, para usar fuera de la aplicación.

La interfaz no lee ninguno de estos archivos: dibuja desde ``brand.py``. Hay que
correr esto sólo si cambia la geometría del logo.

Uso:
    python tools/build_brand_assets.py
"""

import io
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image  # noqa: E402
from PySide6.QtCore import QBuffer, QIODevice  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402

from ui.theme import brand  # noqa: E402

ICO_SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)


def _icon_image(size: int) -> Image.Image:
    qimage = brand.render_svg(brand.app_icon_svg(small=size <= 32), size, size)
    buffer = QBuffer()
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    qimage.save(buffer, "PNG")
    return Image.open(io.BytesIO(bytes(buffer.data()))).convert("RGBA")


def main() -> int:
    app = QGuiApplication(sys.argv)  # noqa: F841 — QPainter necesita la aplicación

    images = [_icon_image(size) for size in ICO_SIZES]
    largest = images[-1]
    largest.save(
        ROOT / "waveload_icon.ico",
        format="ICO",
        sizes=[(size, size) for size in ICO_SIZES],
        append_images=images[:-1],
    )

    out = ROOT / "brand"
    out.mkdir(exist_ok=True)
    (out / "waveload-logo.svg").write_text(brand.logo_svg(), encoding="utf-8")
    (out / "waveload-mark.svg").write_text(brand.mark_svg(), encoding="utf-8")
    (out / "waveload-wordmark.svg").write_text(brand.wordmark_svg(), encoding="utf-8")
    (out / "waveload-icon.svg").write_text(brand.app_icon_svg(), encoding="utf-8")

    print(f"Listo: waveload_icon.ico ({len(ICO_SIZES)} tamaños) y {out.name}/*.svg")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
