"""Composants visuels : graphique en courbes, barre de répartition, cartes d'indicateurs."""
from __future__ import annotations

import math
from datetime import date
from typing import Optional

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import (QFrame, QLabel, QSizePolicy, QTableWidgetItem, QVBoxLayout, QWidget)

from . import theme

MONTHS = ["janv.", "févr.", "mars", "avr.", "mai", "juin", "juil.", "août", "sept.", "oct.", "nov.", "déc."]


def fmt_num(x: float, decimals: int = 2) -> str:
    s = f"{x:,.{decimals}f}".replace(",", " ").replace(".", ",")
    return s


def eur(x: Optional[float], decimals: int = 2, sign: bool = False) -> str:
    if x is None:
        return "—"
    s = fmt_num(abs(x), decimals)
    pre = "-" if x < 0 else ("+" if sign and x > 0 else "")
    return f"{pre}{s} €"


def pct(x: Optional[float], decimals: int = 2, sign: bool = True) -> str:
    if x is None:
        return "—"
    pre = "-" if x < 0 else ("+" if sign and x > 0 else "")
    return f"{pre}{fmt_num(abs(x) * 100, decimals)} %"


CURRENCY_SYMBOLS = {"USD": "$", "GBP": "£", "JPY": "¥", "CAD": "C$", "AUD": "A$", "HKD": "HK$"}


def native(x: Optional[float], currency: str) -> str:
    if x is None:
        return ""
    return f"{fmt_num(x, 2)}\u00a0{CURRENCY_SYMBOLS.get(currency, currency)}"


def qty_fmt(x: float) -> str:
    return fmt_num(x, 0) if abs(x - round(x)) < 1e-9 else fmt_num(x, 4).rstrip("0").rstrip(",")


def tone(x: Optional[float]) -> str:
    if x is None or abs(x) < 1e-9:
        return theme.T.ink
    return theme.T.good if x > 0 else theme.T.bad


def arrow(x: Optional[float]) -> str:
    if x is None or abs(x) < 1e-9:
        return ""
    return "▲ " if x > 0 else "▼ "


def short_date(d: date, span_days: int) -> str:
    if span_days <= 92:
        return d.strftime("%d/%m")
    return f"{MONTHS[d.month - 1]} {d.year % 100:02d}"


class NumItem(QTableWidgetItem):
    """Cellule triable numériquement."""

    def __init__(self, text: str, key: float = 0.0, color: Optional[str] = None, bold: bool = False):
        super().__init__(text)
        self.key = key
        if text.rstrip().endswith("€") and "," not in text:      # montant arrondi à l'euro : l'infobulle donne les centimes
            self.setToolTip("Montant exact : " + eur(key, 2))
        self.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        if color:
            self.setForeground(QColor(color))
        if bold:
            f = self.font()
            f.setBold(True)
            self.setFont(f)

    def __lt__(self, other):  # noqa: D105
        if isinstance(other, NumItem):
            return self.key < other.key
        return super().__lt__(other)


class KpiCard(QFrame):
    def __init__(self, title: str):
        super().__init__()
        self.setObjectName("kpi")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(14, 10, 14, 10)
        lay.setSpacing(2)
        self.title = QLabel(title)
        self.title.setObjectName("kpiTitle")
        self.value = QLabel("—")
        self.value.setObjectName("kpiValue")
        self.sub = QLabel("")
        self.sub.setObjectName("kpiSub")
        lay.addWidget(self.title)
        lay.addWidget(self.value)
        lay.addWidget(self.sub)

    def set(self, value: str, sub: str = "", color: Optional[str] = None, tip: str = "", exact: Optional[float] = None,
            sign: bool = False) -> None:
        """`exact` : montant non arrondi, ajouté à l'infobulle quand la valeur affichée est arrondie à l'euro."""
        if exact is not None:
            tip = (tip + "\n" if tip else "") + "Montant exact : " + eur(exact, 2, sign=sign)
        color = color or theme.T.ink
        self.value.setText(value)
        self.value.setStyleSheet(f"color:{color};")
        self.sub.setText(sub)
        self.sub.setStyleSheet(f"color:{color if sub[:1] in '▲▼' else theme.T.ink2};")
        self.setToolTip(tip)


def nice_ticks(lo: float, hi: float, n: int = 5) -> list[float]:
    if hi - lo < 1e-9:
        hi = lo + max(1.0, abs(lo) * 0.1)
    raw = (hi - lo) / n
    mag = 10 ** math.floor(math.log10(raw))
    step = mag
    for m in (1, 2, 2.5, 5, 10):
        step = m * mag
        if step >= raw:
            break
    start = math.floor(lo / step) * step
    out, v = [], start
    while v < hi + step * 0.999:
        out.append(round(v, 10))
        v += step
        if len(out) > 12:
            break
    return out


class LineChart(QWidget):
    """Courbes temporelles : 2 px, grille discrète, légende, repère + infobulle au survol."""

    def __init__(self):
        super().__init__()
        self.setMouseTracking(True)
        self.setMinimumHeight(280)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._series: list[dict] = []     # {name, color, points: [(date, value)]}
        self._hover: Optional[int] = None
        self._geo = (0.0, 0.0, 1.0, 1.0)

    def set_series(self, series: list[dict]) -> None:
        self._series = [s for s in series if s["points"]]
        self._hover = None
        self.update()

    # -- géométrie
    def _plot_rect(self) -> QRectF:
        return QRectF(78, 34, max(10, self.width() - 78 - 18), max(10, self.height() - 34 - 30))

    def _ranges(self):
        xs = [p[0].toordinal() for s in self._series for p in s["points"]]
        ys = [p[1] for s in self._series for p in s["points"]]
        ticks = nice_ticks(min(ys), max(ys))
        return min(xs), max(xs), ticks[0], ticks[-1], ticks

    def mouseMoveEvent(self, e):  # noqa: D102
        if not self._series:
            return
        r = self._plot_rect()
        x0, x1, *_ = self._ranges()
        if r.width() <= 0 or x1 == x0 and len(self._series[0]["points"]) < 2:
            return
        frac = (e.position().x() - r.left()) / r.width()
        target = x0 + frac * (x1 - x0)
        pts = self._series[0]["points"]
        best = min(range(len(pts)), key=lambda i: abs(pts[i][0].toordinal() - target))
        if best != self._hover:
            self._hover = best
            self.update()

    def leaveEvent(self, e):  # noqa: D102
        self._hover = None
        self.update()

    def paintEvent(self, ev):  # noqa: D102
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(theme.T.bg))
        font = QFont(self.font())
        font.setPointSizeF(9)
        p.setFont(font)
        fm = QFontMetrics(font)
        r = self._plot_rect()
        if not self._series:
            p.setPen(QColor(theme.T.ink3))
            p.drawText(self.rect(), Qt.AlignCenter, "Pas encore de données à afficher.\nAjoute des opérations pour voir l'évolution.")
            return
        x0, x1, ylo, yhi, ticks = self._ranges()
        span_days = max(1, x1 - x0)

        def X(d: date) -> float:
            return r.left() + (d.toordinal() - x0) / span_days * r.width()

        def Y(v: float) -> float:
            return r.bottom() - (v - ylo) / (yhi - ylo) * r.height()

        # grille + axe Y
        for t in ticks:
            y = Y(t)
            p.setPen(QPen(QColor(theme.T.grid), 1))
            p.drawLine(QPointF(r.left(), y), QPointF(r.right(), y))
            p.setPen(QColor(theme.T.ink2))
            label = fmt_num(t, 0) if abs(t) >= 100 else fmt_num(t, 2)
            p.drawText(QRectF(0, y - 9, r.left() - 8, 18), Qt.AlignRight | Qt.AlignVCenter, label)
        # axe X
        n_ticks = 6 if r.width() > 520 else 4
        for i in range(n_ticks + 1):
            o = x0 + round(span_days * i / n_ticks)
            d = date.fromordinal(o)
            x = X(d)
            lab = short_date(d, span_days)
            w = fm.horizontalAdvance(lab)
            align_x = min(max(x - w / 2, r.left() - 10), self.width() - w - 4)
            p.setPen(QColor(theme.T.ink2))
            p.drawText(QPointF(align_x, r.bottom() + 20), lab)
        # courbes
        for s in self._series:
            pen = QPen(QColor(s["color"]), 2)
            pen.setJoinStyle(Qt.RoundJoin)
            pen.setCapStyle(Qt.RoundCap)
            p.setPen(pen)
            pts = [QPointF(X(d), Y(v)) for d, v in s["points"]]
            if len(pts) == 1:
                p.setBrush(QColor(s["color"]))
                p.drawEllipse(pts[0], 4, 4)
            for a, b in zip(pts, pts[1:]):
                p.drawLine(a, b)
        # légende (≥ 2 séries) ou titre implicite
        x = r.left()
        p.setPen(Qt.NoPen)
        for s in self._series:
            p.setPen(QPen(QColor(s["color"]), 2))
            p.drawLine(QPointF(x, 16), QPointF(x + 16, 16))
            p.setPen(QColor(theme.T.ink2))
            p.drawText(QPointF(x + 22, 20), s["name"])
            x += 22 + fm.horizontalAdvance(s["name"]) + 22
        # survol : repère vertical + points + infobulle
        if self._hover is not None:
            pts0 = self._series[0]["points"]
            i = min(self._hover, len(pts0) - 1)
            d = pts0[i][0]
            hx = X(d)
            p.setPen(QPen(QColor(theme.T.ink3), 1, Qt.DashLine))
            p.drawLine(QPointF(hx, r.top()), QPointF(hx, r.bottom()))
            lines = [d.strftime("%d/%m/%Y")]
            for s in self._series:
                match = next((v for dd, v in s["points"] if dd == d), None)
                if match is None:
                    continue
                lines.append(f"{s['name']} : {eur(match, 0)}")
                p.setBrush(QColor(s["color"]))
                p.setPen(QPen(QColor(theme.T.bg), 2))
                p.drawEllipse(QPointF(hx, Y(match)), 5, 5)
            w = max(fm.horizontalAdvance(t) for t in lines) + 20
            h = len(lines) * 18 + 10
            bx = hx + 12 if hx + 12 + w < self.width() - 4 else hx - 12 - w
            box = QRectF(bx, r.top() + 6, w, h)
            p.setPen(QPen(QColor(theme.T.grid), 1))
            p.setBrush(QColor(theme.T.panel))
            p.drawRoundedRect(box, 6, 6)
            p.setPen(QColor(theme.T.ink))
            for k, t in enumerate(lines):
                p.setFont(QFont(font.family(), int(font.pointSizeF()), QFont.Bold if k == 0 else QFont.Normal))
                p.drawText(QPointF(box.left() + 10, box.top() + 19 + k * 18), t)


class StackedBar(QWidget):
    """Barre de répartition horizontale (segments séparés par 2 px de fond) et légende sur plusieurs lignes si besoin."""

    ROW_H = 18

    def __init__(self):
        super().__init__()
        self.setFixedHeight(54)
        self._items: list[tuple[str, float, str]] = []

    def set_items(self, items: list[tuple[str, float, str]]) -> None:
        self._items = [i for i in items if i[1] > 0]
        self._fit_height()
        self.update()

    def _legend(self, width: float):
        """Positions de la légende : liste de (x, ligne, couleur, libellé) et nombre de lignes."""
        total = sum(v for _, v, _ in self._items)
        font = QFont(self.font())
        font.setPointSizeF(9)
        fm = QFontMetrics(font)
        out, x, row = [], 0.0, 0
        for name, v, color in self._items:
            label = f"{name}  {fmt_num(v / total * 100, 1)} %" if total > 0 else name
            w = 16 + fm.horizontalAdvance(label)
            if x > 0 and x + w > width:          # ne tient plus sur la ligne : on passe à la suivante
                x, row = 0.0, row + 1
            out.append((x, row, color, label))
            x += w + 20
        return out, (row + 1 if out else 0), font

    def _fit_height(self) -> None:
        _, rows, _ = self._legend(max(self.width(), 200))
        self.setFixedHeight(28 + max(rows, 1) * self.ROW_H + 4)

    def resizeEvent(self, ev):  # noqa: D102
        self._fit_height()
        super().resizeEvent(ev)

    def paintEvent(self, ev):  # noqa: D102
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(theme.T.bg))
        total = sum(v for _, v, _ in self._items)
        if total <= 0:
            return
        w = self.width()
        x = 0.0
        p.setPen(Qt.NoPen)
        for name, v, color in self._items:
            seg = v / total * w
            p.setBrush(QColor(color))
            p.drawRoundedRect(QRectF(x, 0, max(2.0, seg - 2), 14), 3, 3)
            x += seg
        legend, _rows, font = self._legend(w)
        p.setFont(font)
        for lx, row, color, label in legend:
            y = 28 + row * self.ROW_H
            p.setBrush(QColor(color))
            p.setPen(Qt.NoPen)
            p.drawRoundedRect(QRectF(lx, y, 10, 10), 2, 2)
            p.setPen(QColor(theme.T.ink2))
            p.drawText(QPointF(lx + 16, y + 10), label)


class ShareBars(QWidget):
    """Répartition : une barre horizontale fine par catégorie, avec libellé et pourcentage (infobulle : montant)."""
    ROW = 26

    def __init__(self, title: str = ""):
        super().__init__()
        self.title = title
        self._items: list[tuple[str, float]] = []
        self.setMouseTracking(True)
        self.setMinimumWidth(260)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self._relayout()

    def set_items(self, items: list[tuple[str, float]]) -> None:
        self._items = [(k, v) for k, v in items if v > 0]
        self._relayout()
        self.update()

    def _relayout(self) -> None:
        self.setMinimumHeight(38 + max(1, len(self._items)) * self.ROW + 6)

    def _row_at(self, y: float) -> Optional[int]:
        i = int((y - 38) // self.ROW)
        return i if 0 <= i < len(self._items) else None

    def mouseMoveEvent(self, e):  # noqa: D102
        from PySide6.QtWidgets import QToolTip
        i = self._row_at(e.position().y())
        if i is None:
            QToolTip.hideText()
            return
        total = sum(v for _, v in self._items)
        k, v = self._items[i]
        QToolTip.showText(e.globalPosition().toPoint(), f"{k} : {eur(v, 0)}  ({fmt_num(v / total * 100, 1)} %)", self)

    def paintEvent(self, ev):  # noqa: D102
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(theme.T.bg))
        font = QFont(self.font())
        font.setPointSizeF(9.5)
        bold = QFont(font)
        bold.setBold(True)
        p.setFont(bold)
        p.setPen(QColor(theme.T.ink))
        p.drawText(QPointF(0, 18), self.title)
        p.setFont(font)
        fm = QFontMetrics(font)
        total = sum(v for _, v in self._items)
        if total <= 0:
            p.setPen(QColor(theme.T.ink3))
            p.drawText(QRectF(0, 30, self.width(), 40), Qt.AlignLeft | Qt.AlignVCenter, "Rien à afficher pour l'instant.")
            return
        label_w = min(170, max(90, int(self.width() * 0.36)))
        pct_w = 58
        bar_x = label_w + 8
        bar_w = max(20.0, self.width() - bar_x - pct_w - 8)
        top_v = max(v for _, v in self._items)
        for i, (name, v) in enumerate(self._items):
            y = 38 + i * self.ROW
            unclassified = name == "Non classé"
            p.setPen(QColor(theme.T.ink3 if unclassified else theme.T.ink))
            p.drawText(QRectF(0, y, label_w, self.ROW), Qt.AlignLeft | Qt.AlignVCenter,
                       fm.elidedText(name, Qt.ElideRight, label_w))
            color = QColor(theme.T.border_btn if unclassified else theme.T.series[0])
            p.setPen(Qt.NoPen)
            p.setBrush(color)
            w = max(3.0, v / top_v * bar_w)
            p.drawRoundedRect(QRectF(bar_x, y + 8, w, 10), 3, 3)
            p.setPen(QColor(theme.T.ink2))
            p.drawText(QRectF(self.width() - pct_w, y, pct_w, self.ROW), Qt.AlignRight | Qt.AlignVCenter,
                       f"{fmt_num(v / total * 100, 1)} %")


class PieChart(QWidget):
    """Camembert (anneau) avec légende : couleurs dans l'ordre fixe de la palette, « Non classé » en gris, au-delà de 7 parts : « Autres »."""
    MAXS = 7

    def __init__(self, title: str = ""):
        super().__init__()
        self.title = title
        self._items: list[tuple[str, float]] = []
        self._geo: list[tuple[float, float]] = []      # (angle début, étendue) en degrés, pour l'infobulle
        self.setMouseTracking(True)
        self.setMinimumWidth(260)
        self.setMinimumHeight(290)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)

    def set_items(self, items: list[tuple[str, float]]) -> None:
        its = [(k, v) for k, v in items if v > 0]
        named = [x for x in its if x[0] != "Non classé"]
        unc = [x for x in its if x[0] == "Non classé"]
        if len(named) > self.MAXS:
            rest = sum(v for _, v in named[self.MAXS:])
            named = named[:self.MAXS] + [("Autres", rest)]
        self._items = named + unc
        self.update()

    def _color(self, i: int, name: str) -> QColor:
        if name == "Non classé":
            return QColor(theme.T.border_btn)
        if name == "Autres":
            return QColor(theme.T.ink3)
        return QColor(theme.T.series[i % len(theme.T.series)])

    def _ring(self) -> QRectF:
        d = min(self.width() * 0.4, self.height() - 50, 210.0)
        d = max(80.0, d)
        return QRectF(0, 34, d, d)

    def mouseMoveEvent(self, e):  # noqa: D102
        from PySide6.QtWidgets import QToolTip
        r = self._ring()
        c = r.center()
        dx, dy = e.position().x() - c.x(), c.y() - e.position().y()
        dist = math.hypot(dx, dy)
        total = sum(v for _, v in self._items)
        if total <= 0 or not (r.width() * 0.3 <= dist <= r.width() / 2):
            QToolTip.hideText()
            return
        ang = (90 - math.degrees(math.atan2(dy, dx))) % 360      # 0° en haut, sens horaire
        acc = 0.0
        for k, v in self._items:
            span = v / total * 360
            if acc <= ang < acc + span:
                QToolTip.showText(e.globalPosition().toPoint(), f"{k} : {eur(v, 0)}  ({fmt_num(v / total * 100, 1)} %)", self)
                return
            acc += span

    def paintEvent(self, ev):  # noqa: D102
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), QColor(theme.T.bg))
        font = QFont(self.font())
        font.setPointSizeF(9.5)
        bold = QFont(font)
        bold.setBold(True)
        p.setFont(bold)
        p.setPen(QColor(theme.T.ink))
        p.drawText(QPointF(0, 18), self.title)
        p.setFont(font)
        total = sum(v for _, v in self._items)
        if total <= 0:
            p.setPen(QColor(theme.T.ink3))
            p.drawText(QRectF(0, 30, self.width(), 40), Qt.AlignLeft | Qt.AlignVCenter, "Rien à afficher pour l'instant.")
            return
        r = self._ring()
        start = 90 * 16
        for i, (k, v) in enumerate(self._items):
            span = -v / total * 360 * 16
            p.setPen(Qt.NoPen)                               # pas de trait entre les parts : les couleurs suffisent
            p.setBrush(self._color(i, k))
            p.drawPie(r, int(start), int(span))
            start += span
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(theme.T.bg))
        hole = r.width() * 0.58
        p.drawEllipse(r.center(), hole / 2, hole / 2)
        fm = QFontMetrics(font)
        x = r.right() + 18
        for i, (k, v) in enumerate(self._items):
            y = 40 + i * 24
            p.setPen(Qt.NoPen)
            p.setBrush(self._color(i, k))
            p.drawRoundedRect(QRectF(x, y + 5, 10, 10), 2, 2)
            p.setPen(QColor(theme.T.ink3 if k == "Non classé" else theme.T.ink))
            label_w = max(40, self.width() - x - 66)
            p.drawText(QRectF(x + 16, y, label_w, 20), Qt.AlignLeft | Qt.AlignVCenter, fm.elidedText(k, Qt.ElideRight, int(label_w)))
            p.setPen(QColor(theme.T.ink2))
            p.drawText(QRectF(self.width() - 56, y, 56, 20), Qt.AlignRight | Qt.AlignVCenter, f"{fmt_num(v / total * 100, 1)} %")
