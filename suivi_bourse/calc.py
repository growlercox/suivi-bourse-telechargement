"""Calculs : PRU, valorisation, plus-values, TRI (XIRR), historique."""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Iterable, Optional

from .db import Asset, Envelope, Operation

EPS = 1e-9


# ----------------------------------------------------------------- XIRR
def xirr(flows: Iterable[tuple[date, float]]) -> Optional[float]:
    """Taux de rentabilité interne annualisé (base 365 j). None si non calculable.

    Convention : montants négatifs = argent sorti de ta poche, positifs = argent reçu
    (dont la valeur finale du portefeuille).
    """
    fl = [(d, a) for d, a in flows if abs(a) > EPS]
    if len(fl) < 2:
        return None
    if not (any(a < 0 for _, a in fl) and any(a > 0 for _, a in fl)):
        return None
    d0 = min(d for d, _ in fl)
    if max(d for d, _ in fl) == d0:
        return None
    ts = [((d - d0).days / 365.0, a) for d, a in fl]

    def f(r: float) -> float:
        return sum(a / (1.0 + r) ** t for t, a in ts)

    lo, hi = -0.999999, 1.0
    flo = f(lo)
    fhi = f(hi)
    n = 0
    while flo * fhi > 0 and n < 40:
        hi = hi * 2 + 1
        fhi = f(hi)
        n += 1
    if flo * fhi > 0:
        return None
    for _ in range(300):
        mid = (lo + hi) / 2
        fm = f(mid)
        if flo * fm <= 0:
            hi, fhi = mid, fm
        else:
            lo, flo = mid, fm
        if hi - lo < 1e-12:
            break
    return (lo + hi) / 2


# ----------------------------------------------------------------- Cours
class PriceBook:
    """Accès aux cours (en EUR) à une date donnée, avec repli sur les prix des opérations."""

    def __init__(self, assets: dict[int, Asset], price_series: dict[int, list[tuple[date, float]]],
                 fx_series: dict[str, list[tuple[date, float]]], ops: Iterable[Operation] = ()):
        self.assets = assets
        self._p = {k: ([d for d, _ in v], [c for _, c in v]) for k, v in price_series.items() if v}
        self._fx = {k: ([d for d, _ in v], [c for _, c in v]) for k, v in fx_series.items() if v}
        self._op_prices: dict[int, tuple[list[date], list[float]]] = {}
        self._op_fx: dict[str, tuple[list[date], list[float]]] = {}
        tmp: dict[int, list[tuple[date, float]]] = {}
        tmpfx: dict[str, list[tuple[date, float]]] = {}
        for op in sorted(ops, key=lambda o: o.date):
            if op.asset_id is None or op.kind not in ("achat", "vente") or op.price <= 0:
                continue
            tmp.setdefault(op.asset_id, []).append((op.date, op.price))
            a = assets.get(op.asset_id)
            if a and a.currency != "EUR":
                tmpfx.setdefault(a.currency, []).append((op.date, op.fx))
        self._op_prices = {k: ([d for d, _ in v], [c for _, c in v]) for k, v in tmp.items()}
        self._op_fx = {k: ([d for d, _ in v], [c for _, c in v]) for k, v in tmpfx.items()}

    @staticmethod
    def _lookup(series: Optional[tuple[list[date], list[float]]], d: date) -> Optional[float]:
        if not series:
            return None
        ds, cs = series
        i = bisect_right(ds, d) - 1
        if i >= 0:
            return cs[i]
        return None

    @staticmethod
    def _first(series: Optional[tuple[list[date], list[float]]]) -> Optional[float]:
        return series[1][0] if series else None

    def fx(self, currency: str, d: date) -> float:
        if currency == "EUR":
            return 1.0
        for s in (self._fx.get(currency), self._op_fx.get(currency)):
            v = self._lookup(s, d)
            if v:
                return v
        for s in (self._fx.get(currency), self._op_fx.get(currency)):
            v = self._first(s)
            if v:
                return v
        return 1.0

    def native_price(self, asset_id: int, d: date) -> Optional[float]:
        """Cours dans la devise de cotation de l'actif."""
        p = self._lookup(self._p.get(asset_id), d)
        if p is None:
            p = self._lookup(self._op_prices.get(asset_id), d)
        if p is None:
            p = self._first(self._p.get(asset_id)) or self._first(self._op_prices.get(asset_id))
        return p

    def unit_price_eur(self, asset_id: int, d: date) -> Optional[float]:
        a = self.assets.get(asset_id)
        p = self.native_price(asset_id, d) if a else None
        return p * self.fx(a.currency, d) if p is not None else None


# ----------------------------------------------------------------- État d'une enveloppe
@dataclass
class Position:
    asset_id: int
    qty: float = 0.0
    cost: float = 0.0           # coût d'acquisition total des titres détenus (EUR, frais inclus)

    @property
    def pru(self) -> float:
        return self.cost / self.qty if self.qty > EPS else 0.0


@dataclass
class State:
    positions: dict[int, Position] = field(default_factory=dict)
    cash: float = 0.0
    realized: float = 0.0       # plus-values réalisées (EUR)
    dividends: float = 0.0
    fees_paid: float = 0.0
    flows: list[tuple[date, float]] = field(default_factory=list)   # flux "côté investisseur"

    @property
    def net_invested(self) -> float:
        """Argent net sorti de la poche de l'investisseur (hors valeur finale)."""
        return -sum(a for _, a in self.flows)


def compute_state(ops: Iterable[Operation], track_cash: bool, upto: Optional[date] = None) -> State:
    st = State()
    for op in sorted(ops, key=lambda o: (o.date, o.id)):
        if upto is not None and op.date > upto:
            break
        k = op.kind
        if k == "achat" and op.asset_id is not None:
            cost = op.gross_eur + op.fees
            pos = st.positions.setdefault(op.asset_id, Position(op.asset_id))
            pos.qty += op.quantity
            pos.cost += cost
            st.fees_paid += op.fees
            if track_cash:
                st.cash -= cost
            else:
                st.flows.append((op.date, -cost))
        elif k == "vente" and op.asset_id is not None:
            pos = st.positions.setdefault(op.asset_id, Position(op.asset_id))
            qty = min(op.quantity, pos.qty) if pos.qty > EPS else op.quantity
            proceeds = op.gross_eur - op.fees
            avg = pos.pru
            st.realized += proceeds - avg * qty
            pos.cost -= avg * qty
            pos.qty -= qty
            if pos.qty < EPS:
                pos.qty, pos.cost = 0.0, 0.0
            st.fees_paid += op.fees
            if track_cash:
                st.cash += proceeds
            else:
                st.flows.append((op.date, proceeds))
        elif k == "dividende":
            st.dividends += op.amount
            if track_cash:
                st.cash += op.amount
            else:
                st.flows.append((op.date, op.amount))
        elif k == "versement":
            if track_cash:
                st.cash += op.amount
                st.flows.append((op.date, -op.amount))
        elif k == "retrait":
            if track_cash:
                st.cash -= op.amount
                st.flows.append((op.date, op.amount))
        elif k == "regularisation":
            if track_cash:           # écart de solde constaté chez le courtier : ni apport ni retrait, donc pas de flux TRI
                st.cash += op.amount
        elif k == "correction_pru" and op.asset_id is not None:
            pos = st.positions.get(op.asset_id)     # PRU imposé à cette date (écarts de frais avec le courtier) : ni espèces ni flux
            if pos is not None and pos.qty > EPS and op.price > 0:
                pos.cost = op.price * op.fx * pos.qty
        elif k == "frais":
            st.fees_paid += op.amount
            if track_cash:
                st.cash -= op.amount
            else:
                st.flows.append((op.date, -op.amount))
    st.positions = {k: v for k, v in st.positions.items() if v.qty > EPS}
    return st


@dataclass
class PositionView:
    asset_id: int
    name: str
    ticker: str
    qty: float
    pru: float
    price: Optional[float]      # cours en EUR
    value: float
    cost: float
    pnl: float
    pnl_pct: Optional[float]
    estimated: bool             # pas de cours : valorisé au prix de revient
    native_price: Optional[float] = None   # cours dans la devise de cotation
    currency: str = "EUR"
    envelope: str = ""          # enveloppe(s) où l'actif est détenu (noms séparés par une virgule)


@dataclass
class Summary:
    value: float = 0.0              # valeur totale (titres + cash)
    securities: float = 0.0
    cash: float = 0.0
    net_invested: float = 0.0
    gain: float = 0.0
    gain_pct: Optional[float] = None
    latent: float = 0.0
    realized: float = 0.0
    dividends: float = 0.0
    irr: Optional[float] = None
    span_days: int = 0
    positions: list[PositionView] = field(default_factory=list)          # un actif = une ligne (fusion entre enveloppes)
    positions_by_env: list[PositionView] = field(default_factory=list)   # une ligne par actif ET par enveloppe


def valuate(state: State, book: PriceBook, on: date, with_positions: bool = True) -> tuple[float, list[PositionView]]:
    total = 0.0
    views: list[PositionView] = []
    for pos in state.positions.values():
        a = book.assets.get(pos.asset_id)
        price = book.unit_price_eur(pos.asset_id, on)
        estimated = price is None
        value = pos.qty * price if price is not None else pos.cost
        total += value
        if with_positions:
            views.append(PositionView(
                asset_id=pos.asset_id, name=a.name if a else "?", ticker=a.ticker if a else "",
                qty=pos.qty, pru=pos.pru, price=price, value=value, cost=pos.cost,
                pnl=value - pos.cost, pnl_pct=(value / pos.cost - 1) if pos.cost > EPS else None,
                estimated=estimated, native_price=book.native_price(pos.asset_id, on),
                currency=a.currency if a else "EUR"))
    return total, views


def summarize(envs_ops: list[tuple[Envelope, list[Operation]]], book: PriceBook, on: Optional[date] = None) -> Summary:
    """Synthèse d'une ou plusieurs enveloppes (vue globale = plusieurs)."""
    on = on or date.today()
    s = Summary()
    flows: list[tuple[date, float]] = []
    merged: dict[int, PositionView] = {}
    raw: list[PositionView] = []
    for env, ops in envs_ops:
        st = compute_state(ops, env.track_cash, on)
        sec, views = valuate(st, book, on)
        for v in views:
            v.envelope = env.name
        raw.extend(views)
        s.securities += sec
        s.cash += st.cash
        s.realized += st.realized
        s.dividends += st.dividends
        flows.extend(st.flows)
        for v in views:   # fusion des lignes d'un même actif entre enveloppes
            m = merged.get(v.asset_id)
            if m is None:
                merged[v.asset_id] = v
            else:
                qty = m.qty + v.qty
                cost = m.cost + v.cost
                value = m.value + v.value
                merged[v.asset_id] = PositionView(
                    v.asset_id, v.name, v.ticker, qty, cost / qty if qty > EPS else 0, v.price, value, cost,
                    value - cost, (value / cost - 1) if cost > EPS else None, m.estimated or v.estimated,
                    v.native_price, v.currency, f"{m.envelope}, {v.envelope}")
    s.positions = sorted(merged.values(), key=lambda p: -p.value)
    s.positions_by_env = sorted(raw, key=lambda p: -p.value)
    s.value = s.securities + s.cash
    s.latent = sum(p.pnl for p in s.positions)
    s.net_invested = -sum(a for _, a in flows)
    s.gain = s.value - s.net_invested
    s.gain_pct = (s.gain / s.net_invested) if s.net_invested > 1 else None
    if flows:
        s.span_days = (on - min(d for d, _ in flows)).days
    s.irr = xirr(flows + [(on, s.value)])
    return s


# ----------------------------------------------------------------- Historique
def sample_dates(start: date, end: date, max_points: int = 240) -> list[date]:
    n = (end - start).days
    if n <= 0:
        return [end]
    step = max(1, -(-n // max_points))
    ds = [start + timedelta(days=i) for i in range(0, n + 1, step)]
    if ds[-1] != end:
        ds.append(end)
    return ds


def history(envs_ops: list[tuple[Envelope, list[Operation]]], book: PriceBook,
            end: Optional[date] = None) -> list[tuple[date, float, float]]:
    """Série (date, valeur, net investi) cumulée sur les enveloppes données."""
    end = end or date.today()
    all_ops = [o for _, ops in envs_ops for o in ops]
    if not all_ops:
        return []
    start = min(o.date for o in all_ops)
    out: list[tuple[date, float, float]] = []
    for d in sample_dates(start, end):
        total = 0.0
        invested = 0.0
        for env, ops in envs_ops:
            st = compute_state(ops, env.track_cash, d)
            sec, _ = valuate(st, book, d, with_positions=False)
            total += sec + st.cash
            invested += st.net_invested
        out.append((d, total, invested))
    return out
