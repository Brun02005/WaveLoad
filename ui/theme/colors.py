"""
ui/theme/colors.py
==================
WaveLoad Design System — Paleta

Sale del logo: negro de fondo, crema como color dominante y lima como chispa.
En el logo el lima ocupa una fracción de la marca y por eso se nota, y esa
proporción es la regla de la interfaz:

- **Lima (ACCENT):** la acción principal, lo activo, lo que suena, el progreso y
  el foco. Una o dos cosas por pantalla, nunca datos que se repiten por fila.
- **Crema (TEXT_PRIMARY):** texto y datos. Lo que tiene que destacarse sin
  competir con la acción principal va en crema, no en lima.
- **Negros cálidos (SURFACE_*):** los grises fríos azulados se ven sucios al lado
  del crema.

Todo color de la aplicación se define acá como una constante con nombre: ningún
hex ni rgba aparece en componentes ni hojas de estilo (lo verifica
``tests/test_brand.py``). Los translúcidos se derivan con ``with_alpha``, así no
pueden quedar desfasados del color del que salen.

Uso:
    from ui.theme.colors import ACCENT, SURFACE_BASE
"""


def with_alpha(hex_color: str, alpha: float) -> str:
    """``#RRGGBB`` a ``rgba(r, g, b, a)`` para QSS."""
    value = hex_color.lstrip("#")
    r, g, b = (int(value[i:i + 2], 16) for i in (0, 2, 4))
    return f"rgba({r}, {g}, {b}, {alpha})"


# ---------------------------------------------------------------------------
# Marca (medidos del logo original)
# ---------------------------------------------------------------------------

BRAND_BLACK = "#000000"
BRAND_CREAM = "#F4EDE1"
BRAND_LIME = "#C3F822"

# El rectángulo pálido del logo, de izquierda a derecha: arriba y abajo de la
# línea donde arranca el bloque inferior. Sólo lo usa ``brand.py``.
BRAND_PALE_UPPER = ("#E8F5B6", "#D6F678")
BRAND_PALE_LOWER = ("#EBF5BD", "#E1F3A2")


# ---------------------------------------------------------------------------
# Acento
# ---------------------------------------------------------------------------

ACCENT = BRAND_LIME
"""Acción principal, navegación activa, progreso, foco."""

ACCENT_HOVER = "#D3FB5C"
"""Hover de los elementos con acento."""

ACCENT_MUTED = "#2A350A"
"""Fondo oscuro de acento: selección de texto, nodo marcado."""

ACCENT_SOFT = with_alpha(ACCENT, 0.12)
"""Fondo translúcido de acento (QSS): navegación activa, chips."""

ACCENT_LINE = with_alpha(ACCENT, 0.45)
"""Borde de acento suave (QSS): foco de campos."""

CREAM_SOFT = with_alpha(BRAND_CREAM, 0.10)
"""Fondo translúcido neutro (QSS): etiquetas que no son una acción."""

HOVER_SOFT = with_alpha(BRAND_CREAM, 0.04)
"""Hover apenas visible (QSS): filas y resultados de búsqueda."""

PRIMARY_ORANGE = "#EFA63C"
"""Procesando, cola, operaciones en segundo plano, avisos."""

PRIMARY_ORANGE_HOVER = "#E5942F"
"""Hover de los elementos naranjas."""

PRIMARY_RED = "#F5574A"
"""Errores, descargas fallidas, acciones destructivas."""

PRIMARY_RED_HOVER = "#E5453A"
"""Hover de los elementos rojos."""


# ---------------------------------------------------------------------------
# Superficies (de la más profunda a la más elevada)
# ---------------------------------------------------------------------------

SURFACE_BASE = BRAND_BLACK
"""El fondo más profundo: el mismo negro sobre el que está el logo."""

SURFACE_1 = "#0A0A08"
"""Sidebar, toolbar, zonas hundidas."""

SURFACE_2 = "#100F0D"
"""Fondo principal del área de trabajo."""

SURFACE_3 = "#191815"
"""Tarjetas, paneles, contenedores elevados."""

SURFACE_4 = "#23221E"
"""Hover de tarjetas, elementos secundarios elevados."""

SURFACE_5 = "#2E2D28"
"""La mayor elevación: tooltips, popovers, desplegables activos."""


# ---------------------------------------------------------------------------
# Bordes
# ---------------------------------------------------------------------------

BORDER_SUBTLE = "#1F1E1A"
"""Bordes apenas visibles para separar secciones."""

BORDER_DEFAULT = "#2E2D28"
"""Bordes estándar de tarjetas, campos y paneles."""

BORDER_STRONG = "#413F38"
"""Bordes de alto contraste: hover, separadores importantes."""

BORDER_FOCUS = ACCENT
"""Borde de campos con foco y elementos activos."""


# ---------------------------------------------------------------------------
# Texto
# ---------------------------------------------------------------------------

TEXT_PRIMARY = BRAND_CREAM
"""Títulos, cuerpo de texto, etiquetas."""

TEXT_SECONDARY = "#ADA79B"
"""Descripciones, texto de ayuda, metadatos."""

TEXT_MUTED = "#918C81"
"""Placeholders, etiquetas deshabilitadas, leyendas."""

TEXT_INVERSE = "#0A0A08"
"""Texto sobre fondos claros o de acento."""


# ---------------------------------------------------------------------------
# Estados
# ---------------------------------------------------------------------------

STATUS_VALID = ACCENT
"""Validado, listo. Es el mismo lima: un segundo verde al lado de la marca se
lee como un error de color. Quien lo usa acompaña con icono o texto, así que el
estado no depende sólo del color."""

STATUS_DUPLICATE = PRIMARY_ORANGE
"""Duplicado detectado."""

STATUS_ERROR = PRIMARY_RED
"""Error, inválido, fallido."""

STATUS_PENDING = "#7D786D"
"""Cargando, pendiente, sin resolver."""

STATUS_INFO = "#5B8DEF"
"""Informativo, resaltados neutros, enlaces."""

WARNING_SOFT = with_alpha(PRIMARY_ORANGE, 0.08)
"""Fondo translúcido de avisos (QSS)."""

DANGER_SOFT = with_alpha(PRIMARY_RED, 0.12)
"""Fondo translúcido de acciones destructivas en hover (QSS)."""

DANGER_LINE = with_alpha(PRIMARY_RED, 0.40)
"""Borde de acciones destructivas (QSS)."""


# ---------------------------------------------------------------------------
# Barras de scroll
# ---------------------------------------------------------------------------

SCROLLBAR_TRACK = SURFACE_BASE
"""Fondo de la barra."""

SCROLLBAR_HANDLE = "#2E2D28"
"""Control de la barra."""

SCROLLBAR_HANDLE_HOVER = "#4A4840"
"""Control de la barra en hover."""


# ---------------------------------------------------------------------------
# Grafo
# ---------------------------------------------------------------------------

HOT_CUE_COLORS = (
    PRIMARY_ORANGE, PRIMARY_RED, STATUS_INFO, "#3FB97A",
    "#C678DD", "#E5C07B", "#56B6C2", "#E06C9F",
)
"""Uno por hot cue, los ocho distintos entre sí. Cada cue conserva su color, así
que son categorías: no siguen la regla del lima."""

GRAPH_COMMUNITY_COLORS = (
    "#E8DFCF", "#8C7CF0", "#E2724A", "#4CAF6E", "#E0A83A", "#D4537E",
    "#5B8DEF", "#3FBFA0", "#B57BE0", "#E0574A", "#A89A82", "#4A9DE0",
)
"""Una por comunidad de pistas. Ninguna es lima ni se le parece: lima es el nodo
seleccionado y la ruta del set, y tiene que distinguirse de cualquier comunidad."""

GRAPH_EDGE_MID = "#7F9E22"
"""Arista de compatibilidad buena (las muy buenas van en ACCENT)."""

GRAPH_EDGE_LOW = "#56534B"
"""Arista de compatibilidad regular."""

GRAPH_EDGE_DIM = "#2E2D28"
"""Arista atenuada: no pertenece a la selección."""
