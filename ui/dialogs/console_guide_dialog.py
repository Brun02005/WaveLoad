"""
ui/dialogs/console_guide_dialog.py
==================================
Enseña a usar la Consola: empatar a mano, y qué son y cómo se usan los cues. Cada
explicación dice qué hacer en esta pantalla, con los mismos nombres que tienen los botones.
"""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog, QHBoxLayout, QLabel, QListWidget, QScrollArea, QStackedWidget, QVBoxLayout, QWidget,
)

from domain.cues import (
    LABEL_BEFORE_DROP, LABEL_BREAKDOWN, LABEL_DROP, LABEL_ENTRY, LABEL_EXIT, LABEL_PURPOSE,
    LABEL_SECOND_DROP, SLOT_BREAKDOWN, SLOT_DROP, SLOT_ENTRY, SLOT_EXIT, SLOT_SECOND_DROP,
)
from ui.components.buttons import WLSecondaryButton
from ui.theme.colors import TEXT_PRIMARY, TEXT_SECONDARY

MATCHING = "Empatar a mano"
MEMORY_GUIDE = "Memory cues"
HOT_GUIDE = "Hot cues"
AUTO_GUIDE = "Cues automáticos"


def _steps(*items) -> str:
    return "<ol style='margin-left:-20px'>" + "".join(f"<li style='margin-bottom:6px'>{i}</li>" for i in items) + "</ol>"


def _bullets(*items) -> str:
    return "<ul style='margin-left:-20px'>" + "".join(f"<li style='margin-bottom:6px'>{i}</li>" for i in items) + "</ul>"


def _h(text: str) -> str:
    return f"<h3 style='color:{TEXT_PRIMARY}; margin-top:14px; margin-bottom:6px'>{text}</h3>"


def _p(text: str) -> str:
    return f"<p style='margin-bottom:6px'>{text}</p>"


def _purpose_list(*labels) -> str:
    return _bullets(*(f"<b>{label}:</b> {LABEL_PURPOSE[label]}" for label in labels))


PAGES = {
    MATCHING: (
        _p("Empatar es hacer que los golpes de los dos temas caigan juntos. Tiene dos partes: "
           "<b>el mismo tempo</b>, para que no se separen, y <b>la misma fase</b>, para que "
           "los bombos coincidan.")
        + _h("Paso a paso")
        + _steps(
            "Cargá un tema en cada deck y dejá el crossfader en el medio, para escuchar los dos.",
            "Con los dos parados, hacé clic en un bombo de cada onda: ese punto queda sobre la "
            "línea blanca.",
            "Apretá <b>Tocar los dos</b> (o la barra espaciadora). Arrancan juntos.",
            "Igualá el tempo con el control de cada deck y con <b>−</b> y <b>+</b>. Si las marcas "
            "de beat de las dos ondas se van separando, uno va más rápido; el mensaje de arriba te "
            "dice cuál y por cuánto.",
            "Acomodá el golpe arrastrando la onda, como empujando un disco: el tema sigue a la "
            "mano y no salta. Sonando, un clic no lo mueve. La rueda hace el ajuste fino y "
            "<b>Ctrl</b> + rueda acerca la onda para ver mejor. También podés "
            "mantené apretado <b>Frenar</b> o <b>Empujar</b>.",
            "Cuando coincidan, hacé la transición moviendo el crossfader y apagando "
            "<b>Graves</b> en uno de los dos.",
        )
        + _h("Cómo darte cuenta de oído")
        + _bullets(
            "Si escuchás un solo golpe, firme y más fuerte, están empatados.",
            "Si escuchás dos golpes seguidos, como un galope, están zapateando.",
            "Si recién coincidían y de a poco empiezan a galopar, el tempo no es igual todavía.",
        )
        + _h("El medidor ayuda, pero el oído manda")
        + _p("El medidor se guía por la grilla de beats calculada para cada tema. En algunos temas "
             "puede quedar corrida unos milisegundos: si suena bien y el medidor dice otra cosa, "
             "quedate con lo que escuchás. <b>Sincronizar</b> y <b>Mezcla automática</b> lo hacen "
             "por vos cuando lo necesites.")
    ),
    MEMORY_GUIDE: (
        _p("Una memoria es un marcador en el tema, como un señalador en un libro. No hace nada "
           "por sí sola: te muestra dónde está cada parte y te lleva ahí. Sirve para preparar los "
           "temas antes de pinchar, y podés marcar todas las que quieras.")
        + _h("Cómo hacerlas")
        + _steps(
            "Hacé clic en la onda, en el lugar que querés marcar. Con la onda en detalle podés "
            "afinar el punto exacto.",
            "Apretá <b>Guardar memoria</b>. Queda sobre el golpe más cercano, con un triángulo "
            "blanco en la onda.",
            "Se guarda con el tema: la próxima vez que lo cargues, sigue ahí.",
        )
        + _h("Cómo usarlas")
        + _bullets(
            "<b>Anterior</b> y <b>Siguiente</b> te llevan de una a otra.",
            "<b>Lista</b> las muestra todas, y desde ahí se borran.",
            "La primera memoria es donde el tema arranca al cargarlo. La última, si hay más de una, "
            "es desde donde sale cuando recorrés un set.",
        )
        + _h("Dónde se suelen poner")
        + _purpose_list(LABEL_ENTRY, LABEL_BEFORE_DROP, LABEL_DROP, LABEL_BREAKDOWN, LABEL_EXIT)
        + _p("Conviene ponerlas siempre al principio de un compás: es lo que hace que los dos temas "
             "cambien de parte al mismo tiempo.")
    ),
    HOT_GUIDE: (
        _p("Un hot cue es un botón que salta a un punto del tema al instante, sin parar la música. "
           "Es lo que usás en vivo: para repetir una parte, saltear otra o volver al drop. Hay ocho "
           "por tema.")
        + _h("Cómo hacerlos")
        + _steps(
            "Con el tema en el punto que querés, apretá un botón vacío del <b>1</b> al <b>8</b>.",
            "Se pinta de color y aparece su número en la onda. Queda sobre el golpe más cercano.",
        )
        + _h("Cómo usarlos")
        + _bullets(
            "Sonando: apretá el botón y el tema salta ahí. Si los decks están sincronizados, "
            "cae en la misma parte del beat, así no se rompe el empate.",
            "Parado: el tema queda listo en ese punto, y de ahí arranca cuando le des play.",
            "Clic derecho en el botón: <b>Mover a este punto</b> o <b>Borrar</b>.",
        )
        + _h("Usá siempre el mismo orden")
        + _p("Si en todos tus temas cada botón significa lo mismo, en vivo no tenés que pensar. "
             "Los cues automáticos siguen este orden:")
        + _bullets(
            f"<b>{SLOT_ENTRY + 1}: {LABEL_ENTRY}</b>",
            f"<b>{SLOT_DROP + 1}: {LABEL_DROP}</b>",
            f"<b>{SLOT_BREAKDOWN + 1}: {LABEL_BREAKDOWN}</b>",
            f"<b>{SLOT_SECOND_DROP + 1}: {LABEL_SECOND_DROP}</b>",
            f"<b>{SLOT_EXIT + 1}: {LABEL_EXIT}</b>",
            "Los botones 5, 6 y 7 quedan libres para lo que quieras: una voz, un fill, un loop.",
        )
    ),
    AUTO_GUIDE: (
        _p("<b>Cues automáticos</b> marca el tema por vos. Mira dónde están los graves en cada "
           "compás: cuando el bombo y el bajo se van es un quiebre, y cuando vuelven, un drop. Con "
           "eso ubica la entrada, los drops, los quiebres y la salida, siempre al principio de un "
           "compás.")
        + _h("Qué hace con lo tuyo")
        + _bullets(
            "Nunca pisa lo que marcaste vos: si el botón 2 ya está ocupado, ese queda como está.",
            "Lo que marcó se mueve o se borra igual que lo tuyo.",
            "Si no te convence, <b>Quitar automáticos</b> saca sólo lo suyo.",
        )
        + _h("Cuándo no alcanza")
        + _p("Lee la energía, no entiende la música. Puede equivocarse en temas sin bombo, con "
             "cambios de tempo o que mantienen los graves todo el tiempo. Tomalo como un punto de "
             "partida y escuchá cada cue antes de confiar en él en vivo.")
        + _h("¿Automático o a mano?")
        + _p("Usá los automáticos para preparar muchos temas rápido, y marcá a mano lo que sólo vos "
             "sabés: una voz, un corte, la parte que te gusta repetir. Se pueden mezclar.")
    ),
}


class ConsoleGuideDialog(QDialog):
    def __init__(self, page: str = MATCHING, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Guía de la Consola")
        self.resize(760, 560)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 12)
        root.setSpacing(10)
        body = QHBoxLayout()
        body.setSpacing(16)

        self.menu = QListWidget()
        self.menu.setFixedWidth(170)
        self.menu.addItems(list(PAGES))
        body.addWidget(self.menu)

        self.stack = QStackedWidget()
        for html in PAGES.values():
            text = QLabel(html)
            text.setWordWrap(True)
            text.setTextFormat(Qt.RichText)
            text.setAlignment(Qt.AlignTop | Qt.AlignLeft)
            text.setStyleSheet(f"color: {TEXT_SECONDARY}; font-size: 13px; line-height: 140%;")
            holder = QWidget()
            inner = QVBoxLayout(holder)
            inner.setContentsMargins(0, 0, 12, 0)
            inner.addWidget(text)
            inner.addStretch()
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setFrameShape(QScrollArea.NoFrame)
            area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            area.setWidget(holder)
            self.stack.addWidget(area)
        body.addWidget(self.stack, 1)
        root.addLayout(body, 1)

        self.menu.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.show_page(page)

        foot = QHBoxLayout()
        foot.addStretch()
        close = WLSecondaryButton("Cerrar")
        close.clicked.connect(self.accept)
        foot.addWidget(close)
        root.addLayout(foot)

    def show_page(self, page: str):
        self.menu.setCurrentRow(list(PAGES).index(page))
