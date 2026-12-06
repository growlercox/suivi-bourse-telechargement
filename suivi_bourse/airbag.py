"""Airbag : money management d'un projet de trade (neutralisation, taille de position, scénario « cygne noir »).

Principe de la neutralisation : on vend une partie de la position à l'objectif (target) ; le gain encaissé sur cette
partie couvre exactement la perte du reste si le stop est ensuite touché. Le trade ne peut alors plus coûter d'argent.

Toutes les fonctions sont de simples calculs, sans interface ni base de données. Les prix sont dans la devise de
cotation de l'actif ; `fx` est la valeur en euros d'une unité de cette devise. Les frais sont un taux par ordre
(0,005 = 0,5 %), appliqués à l'achat comme à la vente.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from html import escape
from typing import Iterable, Optional, Sequence

MODE_STOP = "stop"          # on connaît le stop (support graphique) -> on calcule le target minimum
MODE_TARGET = "target"      # on connaît le target (objectif graphique) -> on calcule le stop

CRASH_PRUDENT = 0.15        # seuil prudent : perte maximale si tous les stops sautent en même temps
CRASH_EXCESSIVE = 0.20
CRASH_SCALE = 0.30          # pleine échelle de la jauge


ATR_PERIOD = 14             # séances de la moyenne de Wilder
ATR_TIGHT = 1.0             # stop à moins de 1 ATR du prix d'achat : très serré
ATR_SNUG = 1.5              # entre 1 et 1,5 ATR : serré


def compute_atr(bars: Sequence[tuple[float, float, float]], period: int = ATR_PERIOD) -> Optional[float]:
    """ATR de Wilder : amplitude moyenne d'une séance, écarts d'ouverture compris.

    `bars` = [(plus haut, plus bas, clôture)] du plus ancien au plus récent. Renvoie None s'il y a moins de
    `period` + 1 séances. La première valeur est la moyenne simple des `period` premières amplitudes, puis chaque
    nouvelle séance est lissée : ATR = (ATR précédent × (period − 1) + amplitude) ÷ period."""
    if period < 1 or len(bars) < period + 1:
        return None
    ranges = []
    for i in range(1, len(bars)):
        high, low, _ = bars[i]
        prev_close = bars[i - 1][2]
        ranges.append(max(high - low, abs(high - prev_close), abs(low - prev_close)))
    atr = sum(ranges[:period]) / period
    for r in ranges[period:]:
        atr = (atr * (period - 1) + r) / period
    return atr


def stop_in_atr(buy: float, stop: float, atr: Optional[float]) -> Optional[float]:
    """Distance entre le prix d'achat et le stop, exprimée en ATR ; None si elle n'a pas de sens."""
    return (buy - stop) / atr if atr and atr > 0 and buy > stop else None


def atr_level(multiple: Optional[float]) -> str:
    """"tight" (< 1 ATR), "snug" (< 1,5 ATR), "ok", ou "" si inconnu."""
    if multiple is None:
        return ""
    return "tight" if multiple < ATR_TIGHT else "snug" if multiple < ATR_SNUG else "ok"


def atr_message(multiple: Optional[float]) -> str:
    lv = atr_level(multiple)
    if lv == "tight":
        return "⚠ Stop très serré : à moins de 1 ATR du prix d'achat, une séance ordinaire peut le toucher."
    if lv == "snug":
        return "Stop serré : entre 1 et 1,5 ATR, le bruit habituel du titre peut le toucher sans invalider ton idée."
    return ""


def _check_common(buy: float, sold: float, fee: float) -> None:
    if buy <= 0:
        raise ValueError("Entre un prix d'achat.")
    if not 0 < sold < 1:
        raise ValueError("La part vendue doit être comprise entre 1 % et 99 %.")
    if not 0 <= fee < 0.5:
        raise ValueError("Les frais de courtage doivent être compris entre 0 % et 50 %.")


def _breakeven(buy: float, fee: float) -> float:
    """Prix de vente net de frais qui rembourse exactement l'achat, frais compris."""
    return buy * (1 + fee) / (1 - fee)


def neutral_target(buy: float, stop: float, sold: float, fee: float = 0.0) -> float:
    """Target minimum : vendre la part `sold` à ce prix couvre la perte du reste au stop."""
    _check_common(buy, sold, fee)
    if stop <= 0:
        raise ValueError("Entre un stop.")
    if stop >= buy:
        raise ValueError("Le stop doit être inférieur au prix d'achat.")
    return (_breakeven(buy, fee) - (1 - sold) * stop) / sold


def neutral_stop(buy: float, target: float, sold: float, fee: float = 0.0) -> float:
    """Stop à placer sur le reste de la position une fois la part `sold` vendue au target."""
    _check_common(buy, sold, fee)
    if target <= 0:
        raise ValueError("Entre un target.")
    if target <= buy:
        raise ValueError("Le target doit être supérieur au prix d'achat.")
    be = _breakeven(buy, fee)
    if target <= be:
        raise ValueError("Le target ne couvre pas les frais de courtage : aucun stop ne peut neutraliser ce trade.")
    stop = (be - sold * target) / (1 - sold)
    if stop <= 0:
        raise ValueError("Avec cette part vendue, la vente au target rembourse déjà toute la position : "
                         "aucun stop n'est nécessaire. Réduis la part vendue.")
    return stop


def quantity_for(capital: float, risk: float, buy: float, stop: float, fee: float = 0.0, fx: float = 1.0,
                 fractional: bool = False) -> float:
    """Nombre de titres tel que la perte au stop (frais compris) ne dépasse pas `risk` × `capital` (en euros).

    Arrondi vers le bas : à l'unité, ou à 4 décimales si `fractional` (crypto, fractions d'actions)."""
    loss = (buy * (1 + fee) - stop * (1 - fee)) * fx
    if capital <= 0 or risk <= 0 or loss <= 0:
        return 0.0
    q = capital * risk / loss
    return math.floor(q * 10_000 + 1e-9) / 10_000 if fractional else float(math.floor(q + 1e-9))


@dataclass
class Plan:
    """Un projet de trade complet. `sold` et `fee` sont des fractions (0,5 = 50 %)."""
    buy: float
    stop: float
    target: float
    sold: float = 0.5
    fee: float = 0.0
    fx: float = 1.0
    quantity: float = 0.0

    # ---- par titre, dans la devise de cotation
    @property
    def rr(self) -> Optional[float]:
        """Ratio gain / risque : distance au target ÷ distance au stop."""
        return (self.target - self.buy) / (self.buy - self.stop) if self.buy > self.stop else None

    @property
    def stop_pct(self) -> float:
        return self.stop / self.buy - 1

    @property
    def target_pct(self) -> float:
        return self.target / self.buy - 1

    @property
    def unit_loss(self) -> float:
        """Perte par titre si le stop est touché avant toute vente, frais d'achat et de vente compris."""
        return self.buy * (1 + self.fee) - self.stop * (1 - self.fee)

    @property
    def unit_gain(self) -> float:
        """Gain par titre vendu au target, frais d'achat et de vente compris."""
        return self.target * (1 - self.fee) - self.buy * (1 + self.fee)

    # ---- pour toute la position, en euros
    @property
    def invested(self) -> float:
        return self.quantity * self.buy * self.fx

    @property
    def risk(self) -> float:
        """Perte maximale : toute la position sort au stop (l'airbag ne s'est pas déployé)."""
        return self.quantity * self.unit_loss * self.fx

    @property
    def gain_locked(self) -> float:
        """Gain encaissé par la vente partielle au target (le reste de la position est conservé)."""
        return self.quantity * self.sold * self.unit_gain * self.fx

    @property
    def loss_rest(self) -> float:
        """Perte du reste de la position si le stop est touché après la vente partielle."""
        return self.quantity * (1 - self.sold) * self.unit_loss * self.fx

    @property
    def gain_full(self) -> float:
        """Gain si toute la position était vendue au target."""
        return self.quantity * self.unit_gain * self.fx

    @property
    def fees_total(self) -> float:
        """Frais d'un aller-retour complet au target (achat + vente), en euros."""
        return self.quantity * self.fee * (self.buy + self.target) * self.fx


def build(mode: str, buy: float, known: float, sold: float, fee: float = 0.0) -> Plan:
    """Construit le projet depuis le niveau connu (`known` = stop ou target selon `mode`). Lève ValueError si incohérent."""
    if mode == MODE_TARGET:
        return Plan(buy, neutral_stop(buy, known, sold, fee), known, sold, fee)
    return Plan(buy, known, neutral_target(buy, known, sold, fee), sold, fee)


def rr_label(rr: Optional[float]) -> str:
    if rr is None:
        return ""
    return "favorable" if rr >= 2 else "acceptable" if rr >= 1 else "risqué"


# ---- scénario « cygne noir » : tous les stops touchés en même temps, avant toute vente partielle
def crash_share(risks: Iterable[float], capital: float) -> Optional[float]:
    """Perte totale rapportée au capital (0,12 = 12 %) ; None si le capital est inconnu."""
    total = sum(risks)
    return total / capital if capital > 0 else None


def crash_level(share: Optional[float]) -> str:
    """"ok", "attention" (> 10 %), "prudent" (seuil de 15 % dépassé) ou "excessif" (> 20 %)."""
    if share is None:
        return "ok"
    if share > CRASH_EXCESSIVE:
        return "excessif"
    if share > CRASH_PRUDENT:
        return "prudent"
    return "attention" if share > 0.10 else "ok"


def crash_message(share: Optional[float]) -> str:
    lv = crash_level(share)
    if lv == "excessif":
        return f"⚠ Exposition excessive : si tous les stops sautent en même temps, la perte atteint {_pct(share)} du capital."
    if lv == "prudent":
        return f"⚠ Seuil prudent de 15 % dépassé : {_pct(share)} du capital serait perdu si tous les stops sautaient."
    return ""


# ---- fiche imprimable
def _num(x: float, d: int = 2) -> str:
    return f"{x:,.{d}f}".replace(",", " ").replace(".", ",")


def _pct(x: Optional[float], d: int = 1) -> str:
    return "—" if x is None else f"{_num(x * 100, d)} %"


def report_html(rows: list[dict], capital: float, title: str, when: str) -> str:
    """Page HTML autonome (à imprimer ou enregistrer en PDF depuis le navigateur).

    Chaque ligne : {"label", "envelope", "currency", "plan": Plan}."""
    tot_inv = sum(r["plan"].invested for r in rows)
    tot_risk = sum(r["plan"].risk for r in rows)
    tot_gain = sum(r["plan"].gain_locked for r in rows)
    share = crash_share([r["plan"].risk for r in rows], capital)
    body = []
    for r in rows:
        p: Plan = r["plan"]
        cur = escape(r.get("currency") or "EUR").replace("EUR", "€")
        body.append(
            "<tr><td>{}</td><td class=l>{}</td><td>{}</td><td>{} {}</td><td class=bad>{} ({})</td>"
            "<td class=good>{} (+{})</td><td>{}</td><td>{} €</td><td class=bad>−{} €</td><td class=good>+{} €</td>"
            "<td>{}</td></tr>".format(
                escape(r["label"]), escape(r.get("envelope") or ""), _num(p.quantity, 4).rstrip("0").rstrip(","),
                _num(p.buy), cur, _num(p.stop), _pct(p.stop_pct), _num(p.target), _pct(p.target_pct),
                _pct(p.sold, 0), _num(p.invested, 0), _num(p.risk, 0), _num(p.gain_locked, 0),
                "—" if p.rr is None else "1 : " + _num(p.rr)))
    warn = crash_message(share)
    return f"""<!DOCTYPE html>
<html lang="fr"><head><meta charset="utf-8"><title>{escape(title)}</title>
<style>
body{{font-family:Segoe UI,Arial,sans-serif;color:#111;max-width:1100px;margin:32px auto;padding:0 24px}}
h1{{font-size:22px;margin:0 0 4px}} .sub{{color:#777;font-size:12px;margin-bottom:22px}}
table{{width:100%;border-collapse:collapse;font-size:12px}}
th{{font-size:10px;text-transform:uppercase;color:#777;padding:8px;text-align:right;background:#f6f6f4;border-bottom:2px solid #e5e5e2}}
td{{padding:8px;border-bottom:1px solid #eee;text-align:right;white-space:nowrap}}
th:first-child,td:first-child,th.l,td.l{{text-align:left}} td:first-child{{font-weight:600}}
tfoot td{{font-weight:600;background:#f6f6f4}} .good{{color:#0a7a3b}} .bad{{color:#c4372f}}
.box{{margin-top:20px;padding:12px 14px;border:1px solid #e5e5e2;border-radius:8px;font-size:13px}}
.note{{margin-top:18px;color:#777;font-size:11px;line-height:1.5}}
@media print{{body{{margin:0}}}}
</style></head><body>
<h1>{escape(title)}</h1><div class="sub">Suivi Bourse · Airbag · {escape(when)}</div>
<table><thead><tr><th>Actif</th><th class=l>Enveloppe</th><th>Qté</th><th>Achat</th><th>Stop</th><th>Target</th>
<th>Part vendue</th><th>Investi</th><th>Risque</th><th>Gain encaissé</th><th>Gain / risque</th></tr></thead>
<tbody>{''.join(body)}</tbody>
<tfoot><tr><td>Total</td><td></td><td></td><td></td><td></td><td></td><td></td><td>{_num(tot_inv, 0)} €</td>
<td class=bad>−{_num(tot_risk, 0)} €</td><td class=good>+{_num(tot_gain, 0)} €</td><td></td></tr></tfoot></table>
<div class="box"><b>Scénario cygne noir</b> : si tous les stops sautent en même temps, la perte est de
<b class=bad>{_num(tot_risk, 0)} €</b>, soit <b>{_pct(share)}</b> d'un capital de {_num(capital, 0)} €.
{('<br>' + escape(warn)) if warn else ''}</div>
<div class="note">Risque : perte si toute la position sort au stop, frais compris. Gain encaissé : gain de la vente
partielle au target, frais compris ; il couvre la perte du reste de la position si le stop est touché ensuite.
Ces chiffres sont des simulations et ne constituent pas un conseil en investissement. Un stop n'est pas garanti :
en cas d'ouverture en fort écart, la perte réelle peut dépasser le risque calculé.</div>
</body></html>"""
