"""La identidad visual no se degrada sola: colores centralizados, texto legible y
un ícono que trae todos sus tamaños. No necesita Qt."""

import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from PIL import Image

from ui.theme import brand, colors

ROOT = Path(__file__).resolve().parent.parent

# Un hex de 6 dígitos o un rgb()/rgba(). Los selectores QSS como `#wl_playBtn`
# no matchean porque no son hexadecimales.
LITERAL_DE_COLOR = re.compile(r"#[0-9a-fA-F]{6}\b|\brgba?\(")


def _luminancia(hex_color: str) -> float:
    value = hex_color.lstrip("#")
    canales = [int(value[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    lineal = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in canales]
    return 0.2126 * lineal[0] + 0.7152 * lineal[1] + 0.0722 * lineal[2]


def contraste(a: str, b: str) -> float:
    """Relación de contraste WCAG 2.1, de 1 a 21."""
    claro, oscuro = sorted((_luminancia(a), _luminancia(b)), reverse=True)
    return (claro + 0.05) / (oscuro + 0.05)


class TestColoresCentralizados:
    def test_ningun_color_literal_fuera_del_tema(self):
        encontrados = []
        for archivo in (ROOT / "ui").rglob("*.py"):
            if "theme" in archivo.parts:
                continue
            for n, linea in enumerate(archivo.read_text(encoding="utf-8").splitlines(), 1):
                if LITERAL_DE_COLOR.search(linea):
                    encontrados.append(f"{archivo.relative_to(ROOT)}:{n}: {linea.strip()}")
        assert encontrados == []

    def test_with_alpha_deriva_del_color(self):
        assert colors.with_alpha("#C3F822", 0.12) == "rgba(195, 248, 34, 0.12)"


class TestContraste:
    @pytest.mark.parametrize("fondo", [
        colors.SURFACE_BASE, colors.SURFACE_1, colors.SURFACE_2,
        colors.SURFACE_3, colors.SURFACE_4,
    ])
    @pytest.mark.parametrize("texto", [
        colors.TEXT_PRIMARY, colors.TEXT_SECONDARY, colors.TEXT_MUTED,
    ])
    def test_el_texto_se_lee_sobre_cada_superficie(self, texto, fondo):
        # 4,5:1 es el mínimo AA para texto chico, que es casi todo el de la app.
        assert contraste(texto, fondo) >= 4.5

    def test_el_texto_se_lee_sobre_el_acento(self):
        assert contraste(colors.TEXT_INVERSE, colors.ACCENT) >= 4.5

    @pytest.mark.parametrize("color", [
        colors.ACCENT, colors.PRIMARY_RED, colors.PRIMARY_ORANGE, colors.STATUS_INFO,
    ])
    def test_los_colores_de_estado_se_leen_como_texto(self, color):
        assert contraste(color, colors.SURFACE_3) >= 4.5


class TestLogo:
    @pytest.mark.parametrize("markup", [
        brand.logo_svg(), brand.mark_svg(), brand.wordmark_svg(),
        brand.app_icon_svg(), brand.app_icon_svg(small=True),
    ])
    def test_el_svg_es_xml_valido(self, markup):
        assert ET.fromstring(markup).tag.endswith("svg")

    def test_el_logo_usa_los_colores_de_marca(self):
        assert colors.BRAND_LIME in brand.logo_svg()
        assert colors.BRAND_CREAM in brand.logo_svg()

    def test_el_logo_lleva_trademark_pero_el_icono_no(self):
        assert brand._TRADEMARK in brand.logo_svg()
        assert brand._TRADEMARK in brand.wordmark_svg()
        assert brand._TRADEMARK not in brand.mark_svg()
        assert brand._TRADEMARK not in brand.app_icon_svg()

    @pytest.mark.parametrize("markup", [
        brand.logo_svg(), brand.mark_svg(), brand.app_icon_svg(), brand.app_icon_svg(small=True),
    ])
    def test_la_marca_lleva_el_rectangulo_palido(self, markup):
        assert brand._PALE_UPPER in markup
        assert brand._PALE_LOWER in markup

    def test_la_marca_admite_una_sola_tinta(self):
        markup = brand.mark_svg(lime=colors.BRAND_CREAM)
        assert colors.BRAND_LIME not in markup
        assert brand._PALE_UPPER not in markup

    def test_el_ico_del_exe_trae_todos_los_tamanos(self):
        with Image.open(ROOT / "waveload_icon.ico") as ico:
            tamanos = {ancho for ancho, _ in ico.info["sizes"]}
        assert {16, 24, 32, 48, 256} <= tamanos
