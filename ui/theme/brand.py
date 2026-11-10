"""
ui/theme/brand.py
=================
WaveLoad Design System — Logo

La fuente de verdad del logo: geometría vectorial redibujada a partir del PNG
original (``brand/waveload-logo-original.png``), con las diagonales a 45° y el
canal negro de ancho constante que el original sugiere pero dibuja con
imprecisiones. Va inline, igual que los iconos: sin archivos que empaquetar, no
hay forma de que el .exe arranque sin logo.

El rectángulo pálido donde la banda lima sale del bloque crema es parte del
diseño, con su corte vertical duro: no es un defecto a limpiar.

Única diferencia deliberada con el PNG: lleva ™ en lugar de ®, porque la marca
no está registrada. Ocupa lo mismo que el ® del original.

El ícono de la aplicación y las copias en SVG de ``brand/`` se generan desde acá
con ``tools/build_brand_assets.py``.

Las funciones que devuelven SVG no necesitan Qt; las que devuelven un pixmap o
un ícono lo importan al llamarlas.
"""

from functools import lru_cache

from ui.theme.colors import (
    BRAND_BLACK, BRAND_CREAM, BRAND_LIME, BRAND_PALE_LOWER, BRAND_PALE_UPPER,
)

MARK_WIDTH = 423
MARK_HEIGHT = 275
LOGO_WIDTH = 1888
LOGO_HEIGHT = 275

# Bloque superior izquierdo y bloque inferior derecho.
_MARK_CREAM = (
    "M0 39A34 34 0 0 1 34 5H162A34 34 0 0 1 196 39V177.5H122.5Q115.5 177.5 110.5 182.5"
    "L29 264Q19 271 14 267C5 260 0 251 0 236Z"
    "M319.5 122H420Q423 122 423 125V233C423 258 405 275 381 275H77L131 221"
    "Q136 216 143 216H210.5Q217.5 216 222.5 211L306.5 127Q311.5 122 319.5 122Z"
)
# La banda que sube: arranca debajo del bloque crema.
_MARK_LIME = (
    "M306.1 9.9Q316 0 330 0H420Q423 0 423 3V80.5Q423 83.5 420 83.5H305Q291 83.5 281.1 93.4"
    "L197 177.5H192V124Z"
)
# El rectángulo pálido: el tramo de la banda entre x=196 y x=238, en dos franjas
# que se separan a la altura donde arranca el bloque de abajo (y=122).
_PALE_UPPER = "M196 120L238 78V122H196Z"
_PALE_LOWER = "M196 122H238V136.5L197 177.5H196Z"
_PALE_FROM_X, _PALE_TO_X = 196, 238
# WAVELOAD, en las coordenadas del logo completo. Las A no llevan travesaño.
_WORDMARK = (
    "M488 49H529L568 141L607.5 49H640.5L680 141L719 49H760L699 191H662L624 103L586 191H549Z"
    "M796.5 49H838.5L906.5 191H868.5L817.5 89L766.5 191H728.5Z"
    "M873.5 49H913.5L959.5 144L1005.5 49H1045.5L977.5 191H941.5Z"
    "M1058 49H1183V81H1094V104H1176V133H1094V159H1183V191H1058Z"
    "M1203 49H1238V158H1314V191H1203Z"
    "M1312 120A79 75.5 0 1 1 1470 120A79 75.5 0 1 1 1312 120Z"
    "M1345.5 120A45.5 42.5 0 1 0 1436.5 120A45.5 42.5 0 1 0 1345.5 120Z"
    "M1530 49H1572L1640 191H1602L1551 89L1500 191H1462Z"
    "M1649 49H1724A71 71 0 0 1 1724 191H1649Z"
    "M1684 81V158H1721A38.5 38.5 0 0 0 1721 81Z"
)
# ™, alineado arriba con las mayúsculas y a la altura que tenía el ® del original.
_TRADEMARK = (
    "M1801 49H1837V58H1824V93H1814V58H1801Z"
    "M1842 49H1853L1865 72L1877 49H1888V93H1878V66L1868 85H1862L1852 66V93H1842Z"
)


def _pale_gradient(gradient_id: str, stops: tuple[str, str]) -> str:
    return (
        f'<linearGradient id="{gradient_id}" gradientUnits="userSpaceOnUse"'
        f' x1="{_PALE_FROM_X}" y1="0" x2="{_PALE_TO_X}" y2="0">'
        f'<stop offset="0" stop-color="{stops[0]}"/><stop offset="1" stop-color="{stops[1]}"/>'
        "</linearGradient>"
    )


def _mark_paths(cream: str, lime: str) -> str:
    band = f'<path fill="{lime}" d="{_MARK_LIME}"/>'
    block = f'<path fill="{cream}" d="{_MARK_CREAM}"/>'
    if lime != BRAND_LIME:
        return band + block  # A una tinta no hay matices que reproducir.
    pale = (
        f"<defs>{_pale_gradient('wl-pale-upper', BRAND_PALE_UPPER)}"
        f"{_pale_gradient('wl-pale-lower', BRAND_PALE_LOWER)}</defs>"
        f'<path fill="url(#wl-pale-upper)" d="{_PALE_UPPER}"/>'
        f'<path fill="url(#wl-pale-lower)" d="{_PALE_LOWER}"/>'
    )
    return band + pale + block


def _word_paths(color: str) -> str:
    return (
        f'<path fill="{color}" fill-rule="evenodd" d="{_WORDMARK}"/>'
        f'<path fill="{color}" d="{_TRADEMARK}"/>'
    )


def _svg(view_box: str, body: str) -> str:
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{view_box}">{body}</svg>'


def mark_svg(cream: str = BRAND_CREAM, lime: str = BRAND_LIME) -> str:
    """La marca sola. Pasar el mismo color dos veces da la versión a una tinta."""
    return _svg(f"0 0 {MARK_WIDTH} {MARK_HEIGHT}", _mark_paths(cream, lime))


def logo_svg(cream: str = BRAND_CREAM, lime: str = BRAND_LIME) -> str:
    """Marca y palabra juntas, con el ™."""
    return _svg(f"0 0 {LOGO_WIDTH} {LOGO_HEIGHT}", _mark_paths(cream, lime) + _word_paths(cream))


def wordmark_svg(color: str = BRAND_CREAM) -> str:
    """La palabra sola, con el ™."""
    return _svg(f"488 44 {LOGO_WIDTH - 488} 152", _word_paths(color))


def app_icon_svg(small: bool = False) -> str:
    """El ícono: la marca sobre un cuadrado negro redondeado, para que se vea
    igual sobre una barra de tareas clara u oscura.

    ``small`` es la variante para 32 px o menos: la marca ocupa casi todo el
    cuadrado, porque con el margen normal el canal negro se cierra.
    """
    canvas = 1024
    margin = 40 if small else 110
    scale = (canvas - 2 * margin) / MARK_WIDTH
    top = (canvas - MARK_HEIGHT * scale) / 2
    body = (
        f'<rect width="{canvas}" height="{canvas}" rx="{canvas * 0.22:.0f}" fill="{BRAND_BLACK}"/>'
        f'<g transform="translate({margin} {top:.2f}) scale({scale:.5f})">'
        f"{_mark_paths(BRAND_CREAM, BRAND_LIME)}</g>"
    )
    return _svg(f"0 0 {canvas} {canvas}", body)


def render_svg(markup: str, width: int, height: int):
    """Rasteriza un SVG a una QImage transparente de ese tamaño exacto."""
    from PySide6.QtCore import QByteArray, QRectF, Qt  # noqa: PLC0415
    from PySide6.QtGui import QImage, QPainter  # noqa: PLC0415
    from PySide6.QtSvg import QSvgRenderer  # noqa: PLC0415

    image = QImage(width, height, QImage.Format_ARGB32_Premultiplied)
    image.fill(Qt.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    QSvgRenderer(QByteArray(markup.encode("utf-8"))).render(painter, QRectF(0, 0, width, height))
    painter.end()
    return image


@lru_cache(maxsize=8)
def logo_pixmap(height: int):
    """El logo completo a la altura lógica pedida, nítido en cualquier escala."""
    from PySide6.QtGui import QGuiApplication, QPixmap  # noqa: PLC0415

    app = QGuiApplication.instance()
    screen = app.primaryScreen() if app else None
    ratio = max(2.0, screen.devicePixelRatio() if screen else 2.0)
    physical = round(height * ratio)
    pixmap = QPixmap.fromImage(
        render_svg(logo_svg(), round(physical * LOGO_WIDTH / LOGO_HEIGHT), physical)
    )
    pixmap.setDevicePixelRatio(ratio)
    return pixmap


def app_icon():
    """El ícono de ventana, dibujado a cada tamaño en vez de reducido de uno."""
    from PySide6.QtGui import QIcon, QPixmap  # noqa: PLC0415

    icon = QIcon()
    for size in (16, 20, 24, 32, 48, 64, 128, 256):
        icon.addPixmap(QPixmap.fromImage(render_svg(app_icon_svg(small=size <= 32), size, size)))
    return icon
