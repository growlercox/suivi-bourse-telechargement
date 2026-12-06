"""Comparaison avec un benchmark : « et si, à chaque achat, j'avais acheté la même somme de cet ETF ? »

Méthode : pour chaque achat on achète, au cours du jour, des parts du benchmark pour la même somme dépensée
(frais compris) ; pour chaque vente on revend des parts pour la même somme encaissée. Les dividendes de tes
actifs sont comptés comme encaissés ; le benchmark doit être un ETF capitalisant (dividendes réinvestis dans
le cours). Les espèces, versements et retraits n'interviennent pas : on compare les titres uniquement.
"""
from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import date
from typing import Iterable, Optional

from . import calc
from .db import Envelope, Operation

TRADE_KINDS = ("achat", "vente", "dividende")

# propositions de benchmarks (ETF capitalisants en euros)
SUGGESTIONS = [
    ("CW8.PA", "Amundi MSCI World (CW8)"),
    ("EWLD.PA", "Amundi PEA Monde (EWLD)"),
    ("IWDA.AS", "iShares Core MSCI World (IWDA)"),
    ("VWCE.DE", "Vanguard FTSE All-World (VWCE)"),
    ("ESE.PA", "BNP Easy S&P 500 (ESE)"),
]


LIST_KEY = "bench_list"


def load_list(db) -> list[tuple[str, str]]:
    """Liste de benchmarks choisie par l'utilisateur (mémorisée) ; à défaut, les propositions standard."""
    import json
    raw = db.get_meta(LIST_KEY, "")
    if raw:
        try:
            out = [(str(a).strip().upper(), str(b).strip()) for a, b in json.loads(raw) if str(a).strip()]
            if out:
                return out
        except (ValueError, TypeError):
            pass
    return list(SUGGESTIONS)


def save_list(db, items: list[tuple[str, str]]) -> None:
    import json
    db.set_meta(LIST_KEY, json.dumps([[a, b] for a, b in items], ensure_ascii=False))


@dataclass
class Comparison:
    symbol: str
    first_date: Optional[date] = None
    bench_first_date: Optional[date] = None     # premier cours connu du benchmark
    net_invested: float = 0.0
    port_value: float = 0.0
    port_gain: float = 0.0
    port_irr: Optional[float] = None
    bench_value: float = 0.0
    bench_gain: float = 0.0
    bench_irr: Optional[float] = None
    before_history: bool = False                # des opérations précèdent le premier cours du benchmark
    clipped: bool = False                       # des ventes dépassent les parts simulées
    no_data: bool = False                       # pas de cours du benchmark en base
    points: list[tuple[date, float, float]] = field(default_factory=list)   # (date, titres, benchmark simulé)

    @property
    def diff_gain(self) -> float:
        return self.port_gain - self.bench_gain

    @property
    def diff_irr(self) -> Optional[float]:
        if self.port_irr is None or self.bench_irr is None:
            return None
        return self.port_irr - self.bench_irr


class _Series:
    def __init__(self, rows: list[tuple[date, float]]):
        self.ds = [d for d, _ in rows]
        self.cs = [c for _, c in rows]

    def __bool__(self) -> bool:
        return bool(self.ds)

    def at(self, d: date) -> tuple[float, bool]:
        """(cours à la date d, True si d précède le premier cours connu)."""
        i = bisect_right(self.ds, d) - 1
        if i >= 0:
            return self.cs[i], False
        return self.cs[0], True


def _trade_ops(ops: Iterable[Operation], asset_id: Optional[int]) -> list[Operation]:
    out = [o for o in ops if o.kind in TRADE_KINDS and o.asset_id is not None
           and (asset_id is None or o.asset_id == asset_id)]
    return sorted(out, key=lambda o: (o.date, o.id))


def compare(envs_ops: list[tuple[Envelope, list[Operation]]], book: calc.PriceBook,
            rows: list[tuple[date, float]], symbol: str, on: Optional[date] = None,
            asset_id: Optional[int] = None, with_points: bool = True) -> Comparison:
    """Compare les titres (de toutes les enveloppes données, ou d'un seul actif) au benchmark."""
    on = on or date.today()
    res = Comparison(symbol)
    ser = _Series(rows)
    if not ser:
        res.no_data = True
        return res
    res.bench_first_date = ser.ds[0]
    # on traite toutes les enveloppes comme « achats / ventes » : espèces et versements sont ignorés
    all_ops: list[Operation] = []
    for _env, ops in envs_ops:
        all_ops.extend(_trade_ops(ops, asset_id))
    all_ops.sort(key=lambda o: (o.date, o.id))
    if not all_ops:
        return res
    res.first_date = all_ops[0].date

    # --- côté portefeuille
    st = calc.compute_state(all_ops, False, on)
    value, _ = calc.valuate(st, book, on, with_positions=False)
    res.port_value = value
    res.net_invested = st.net_invested
    res.port_gain = value - st.net_invested
    res.port_irr = calc.xirr(st.flows + [(on, value)])

    # --- côté benchmark : mêmes sommes, mêmes dates
    units = 0.0
    bflows: list[tuple[date, float]] = []
    units_at: list[tuple[date, float]] = []         # (date de l'opération, parts après l'opération)
    for o in all_ops:
        if o.kind == "dividende":
            continue
        px, early = ser.at(o.date)
        res.before_history = res.before_history or early
        if o.kind == "achat":
            amount = o.gross_eur + o.fees
            units += amount / px
            bflows.append((o.date, -amount))
        else:
            amount = o.gross_eur - o.fees
            max_amount = units * px
            if amount > max_amount + 1e-9:
                res.clipped = True
                amount = max_amount
            units -= amount / px
            bflows.append((o.date, amount))
        units_at.append((o.date, units))
    last_px, _ = ser.at(on)
    res.bench_value = units * last_px
    res.bench_gain = res.bench_value + sum(a for _, a in bflows)
    res.bench_irr = calc.xirr(bflows + [(on, res.bench_value)])

    if with_points:
        ud = [d for d, _ in units_at]
        for d in calc.sample_dates(res.first_date, on):
            s = calc.compute_state(all_ops, False, d)
            v, _ = calc.valuate(s, book, d, with_positions=False)
            i = bisect_right(ud, d) - 1
            u = units_at[i][1] if i >= 0 else 0.0
            px, _ = ser.at(d)
            res.points.append((d, v, u * px))
    return res
