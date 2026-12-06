"""Indicateurs facultatifs affichés dans l'onglet Positions (colonnes au choix)."""
from __future__ import annotations

from typing import Optional

from .db import Database


def day_change(db: Database, asset_id: int) -> Optional[float]:
    """Variation du dernier cours par rapport à la clôture précédente (dans la devise de cotation)."""
    rows = db.last_prices(asset_id, 2)
    if len(rows) < 2 or any(r[2] != "yahoo" for r in rows) or rows[1][1] <= 0:
        return None
    return rows[0][1] / rows[1][1] - 1


def _perf_from_ref(db: Database, asset_id: int, which: str, min_days: int) -> Optional[float]:
    r = db.ref(asset_id).get(which)
    last = db.last_price(asset_id)
    if not r or not r.get("date") or not r.get("close") or not last or last[2] != "yahoo":
        return None
    from datetime import date
    days = (last[0] - date.fromisoformat(r["date"])).days
    if days < min_days or r["close"] <= 0 or last[1] <= 0:
        return None
    return (last[1] / r["close"]) ** (365.25 / days) - 1


def perf_5y_annualized(db: Database, asset_id: int) -> Optional[float]:
    """Performance annualisée du cours (hors dividendes) depuis le cours d'il y a ~5 ans."""
    return _perf_from_ref(db, asset_id, "5y", 365)


def perf_3y_annualized(db: Database, asset_id: int) -> Optional[float]:
    """Performance annualisée du cours (hors dividendes) depuis le cours d'il y a ~3 ans."""
    return _perf_from_ref(db, asset_id, "3y", 730)


def _prev_perf(db: Database, asset_id: int, which: str, min_days: int) -> Optional[float]:
    """Même performance annualisée, mais calculée à la clôture précédente (le jour de cotation d'avant le dernier cours)."""
    rows = db.last_prices(asset_id, 2)
    r = db.ref(asset_id).get(which)
    if len(rows) < 2 or any(x[2] != "yahoo" for x in rows) or not r or not r.get("date") or not r.get("close"):
        return None
    from datetime import date
    days = (rows[1][0] - date.fromisoformat(r["date"])).days
    if days < min_days or r["close"] <= 0 or rows[1][1] <= 0:
        return None
    return (rows[1][1] / r["close"]) ** (365.25 / days) - 1


def turned_green(db: Database, asset_id: int) -> tuple[Optional[tuple], Optional[tuple]]:
    """Évolution depuis la clôture précédente de (perf 3 mois/an, perf 1 an) : None ou (type, valeur de la veille).

    « Vert » = flèches ↗ ⇑ (écart d'au moins 2 points au-dessus de la perf longue, 5 ans sinon 3 ans), « rouge » = ↘ ⇓,
    « neutre » = →. Types : « new » si la colonne vient de passer au vert (la veille rouge ou neutre) ;
    « up » si elle passe de ↗ (vert) à ⇑ (vert fort : au moins 20 points au-dessus de la perf longue)."""
    lref, _y = long_ref(db, asset_id)
    if lref is None:
        return None, None

    def change(now: Optional[float], before: Optional[float]) -> Optional[tuple]:
        if now is None or before is None:
            return None
        lv_now, lv_before = trend_level((now - lref) * 100), trend_level((before - lref) * 100)
        if lv_now not in ("up1", "up2"):
            return None
        if lv_before not in ("up1", "up2"):
            return ("new", before)
        return ("up", before) if (lv_now == "up2" and lv_before == "up1") else None

    return (change(perf_3m(db, asset_id)[1], _prev_perf(db, asset_id, "3m", 60)),
            change(perf_1y(db, asset_id), _prev_perf(db, asset_id, "1y", 200)))


DOT_HISTORY_DAYS = 60


def record_dots(db: Database, asset_id: int, g3: Optional[tuple], g1: Optional[tuple]) -> None:
    """Mémorise les pastilles du jour (date du dernier cours) pour pouvoir les retrouver les jours suivants."""
    import json
    last = db.last_price(asset_id)
    if not last or (g3 is None and g1 is None):
        return
    key = f"dots_{asset_id}"
    try:
        hist = json.loads(db.get_meta(key, "[]"))
    except ValueError:
        hist = []
    day = last[0].isoformat()
    new = [h for h in hist if h.get("d") != day or h.get("c") not in ("3m", "1y")]
    for col, g in (("3m", g3), ("1y", g1)):
        if g is not None:
            new.append({"d": day, "c": col, "k": g[0], "v": g[1]})
    new.sort(key=lambda h: (h["d"], h["c"]))
    new = new[-(2 * DOT_HISTORY_DAYS):]
    if new != hist:
        db.set_meta(key, json.dumps(new))


def dot_history(db: Database, days: int = DOT_HISTORY_DAYS) -> list[tuple]:
    """[(date, id actif, colonne « 3m »/« 1y », type « new »/« up », valeur de la veille)] des `days` derniers jours, du plus récent au plus ancien."""
    import json
    from datetime import date, timedelta
    limit = (date.today() - timedelta(days=days)).isoformat()
    out = []
    for key, val in db.meta_items("dots_"):
        try:
            aid = int(key.split("_", 1)[1])
            for h in json.loads(val):
                if h["d"] >= limit:
                    out.append((date.fromisoformat(h["d"]), aid, h["c"], h["k"], h["v"]))
        except (ValueError, KeyError, TypeError):
            continue
    out.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return out


def long_ref(db: Database, asset_id: int) -> tuple[Optional[float], int]:
    """(performance annualisée de la meilleure période longue disponible, nombre d'années) : 5 ans, sinon 3 ans."""
    p5 = perf_5y_annualized(db, asset_id)
    if p5 is not None:
        return p5, 5
    p3 = perf_3y_annualized(db, asset_id)
    return (p3, 3) if p3 is not None else (None, 0)


def perf_1y(db: Database, asset_id: int) -> Optional[float]:
    """Performance du cours (hors dividendes) sur les 12 derniers mois."""
    return _perf_from_ref(db, asset_id, "1y", 200)


def perf_3m(db: Database, asset_id: int) -> tuple[Optional[float], Optional[float]]:
    """(performance du cours sur ~3 mois, la même transposée en annualisée) — hors dividendes."""
    ann = _perf_from_ref(db, asset_id, "3m", 60)
    if ann is None:
        return None, None
    r = db.ref(asset_id)["3m"]
    from datetime import date
    last = db.last_price(asset_id)
    days = (last[0] - date.fromisoformat(r["date"])).days
    return ann_to_raw(ann, days), ann


def perf_1m(db: Database, asset_id: int) -> tuple[Optional[float], Optional[float]]:
    """(performance du cours sur ~1 mois, la même transposée en annualisée) — hors dividendes.

    Calculée sur les cours déjà stockés (aucune requête de plus) ; None si l'historique ne remonte pas à un mois."""
    from datetime import timedelta
    last = db.last_price(asset_id)
    if not last or last[2] != "yahoo" or last[1] <= 0:
        return None, None
    ref = db.price_on_or_before(asset_id, last[0] - timedelta(days=30))
    if not ref or ref[1] <= 0:
        return None, None
    days = (last[0] - ref[0]).days
    if days < 25 or days > 40:             # historique trop court (actif récent) ou trou de cours
        return None, None
    raw = last[1] / ref[1] - 1
    return raw, (last[1] / ref[1]) ** (365.25 / days) - 1


def ann_to_raw(ann: float, days: int) -> float:
    return (1 + ann) ** (days / 365.25) - 1


# écarts (en points de %) entre la performance sur 1 an et la performance annualisée sur 5 ans
LEVELS = ("up2", "up1", "flat", "down1", "down2")


def trend_level(diff_points: float) -> str:
    if diff_points >= 20:
        return "up2"
    if diff_points >= 2:
        return "up1"
    if diff_points > -2:
        return "flat"
    if diff_points > -20:
        return "down1"
    return "down2"


def trend(db: Database, asset_id: int) -> tuple[Optional[float], Optional[float], Optional[float], Optional[str]]:
    """(perf 1 an, perf annualisée 5 ans, écart en points, niveau).

    L'écart et le niveau (flèche) sont calculés par rapport à la meilleure période longue disponible : 5 ans, sinon 3 ans.
    Ils valent None sans aucune des deux."""
    p1, p5 = perf_1y(db, asset_id), perf_5y_annualized(db, asset_id)
    ref, _y = long_ref(db, asset_id)
    if p1 is None or ref is None:
        return p1, p5, None, None
    diff = (p1 - ref) * 100
    return p1, p5, diff, trend_level(diff)


def target_gap(db: Database, asset_id: int) -> tuple[Optional[float], Optional[float]]:
    """(objectif saisi, écart entre le cours actuel et l'objectif : +12 % = 12 % de hausse à atteindre)."""
    target = db.target_price(asset_id)
    last = db.last_price(asset_id)
    if target is None or not last or last[1] <= 0:
        return target, None
    return target, target / last[1] - 1


def roce(db: Database, asset_id: int) -> tuple[Optional[float], Optional[float], list[tuple]]:
    """(ROCE du dernier exercice, ROCE de l'exercice précédent, [(clôture, ROCE, EBIT, capitaux, EBIT normalisé)] du plus récent au plus ancien)."""
    years = []
    for y in db.roce(asset_id).get("years", []):
        y = list(y) + [None] * (5 - len(y))
        years.append((y[0], y[1], y[2], y[3], y[4]))
    years.sort(reverse=True)
    last = years[0][1] if years else None
    prev = years[1][1] if len(years) > 1 else None
    return last, prev, years


IRREGULAR_RANGE = 0.35       # écart (ROCE max - ROCE min) à partir duquel les exercices sont jugés irréguliers


def roce_summary(db: Database, asset_id: int) -> dict:
    """Synthèse du ROCE : valeur affichée, indicateur d'irrégularité et moyenne.

    La moyenne cumule les résultats d'exploitation et les capitaux des exercices disponibles (ou, à défaut de ces
    montants, la moyenne simple des ROCE). Quand les exercices sont irréguliers (un ROCE négatif ou un écart de plus de
    35 points entre le meilleur et le pire), c'est cette moyenne, plus fiable, qui est affichée."""
    last, prev, years = roce(db, asset_id)
    if last is None:
        return {"shown": None, "last": None, "prev": None, "years": [], "irregular": False, "avg": None}
    ratios = [y[1] for y in years]
    ebits = [y[2] for y in years if y[2] is not None and y[3] is not None]
    caps = [y[3] for y in years if y[2] is not None and y[3] is not None]
    avg = sum(ebits) / sum(caps) if ebits and sum(caps) > 0 else sum(ratios) / len(ratios)
    irregular = len(years) >= 2 and (min(ratios) < 0 or max(ratios) - min(ratios) > IRREGULAR_RANGE)
    return {"shown": avg if irregular else last, "last": last, "prev": prev, "years": years, "irregular": irregular, "avg": avg}


# ---------------------------------------------------------------- signal de moyennes mobiles
MM_DEFAULTS = {"short": 10, "mid": 40, "long": 150, "slope": 5, "window": 5}
MM_HISTORY_DAYS = 440            # historique demandé à Yahoo (une seule fois par actif) pour calculer la MM150


def mm_config(db: Database) -> dict[str, int]:
    """Réglages du signal (durées des moyennes, fenêtre de pente et de croisement), mémorisés dans la base."""
    import json
    cfg = dict(MM_DEFAULTS)
    try:
        saved = json.loads(db.get_meta("mm_cfg", ""))
        for k in cfg:
            if isinstance(saved.get(k), int) and saved[k] >= 1:
                cfg[k] = saved[k]
    except (ValueError, TypeError, AttributeError):
        pass
    if not (cfg["short"] < cfg["mid"] < cfg["long"]):
        return dict(MM_DEFAULTS)
    return cfg


def set_mm_config(db: Database, cfg: dict[str, int]) -> None:
    import json
    db.set_meta("mm_cfg", json.dumps({k: int(cfg[k]) for k in MM_DEFAULTS}))


class MmSignal:
    """Résultat du test : ok (signal), None = historique insuffisant."""

    def __init__(self, ok: Optional[bool], falling: bool = False, crossed: bool = False, cross_date=None,
                 short: float = 0.0, mid: float = 0.0, long: float = 0.0, long_prev: float = 0.0, reason: str = ""):
        self.ok, self.falling, self.crossed, self.cross_date = ok, falling, crossed, cross_date
        self.short, self.mid, self.long, self.long_prev, self.reason = short, mid, long, long_prev, reason


def mm_signal(db: Database, asset_id: int, cfg: Optional[dict[str, int]] = None) -> MmSignal:
    """MM longue (150) descendante ET MM courte (10) qui passe au-dessus de la MM moyenne (40) dans la fenêtre récente.

    Calculé sur les cours de clôture déjà stockés (aucune requête). Pas de signal si l'historique est trop court,
    troué ou trop ancien, plutôt qu'un faux résultat."""
    from datetime import date
    cfg = cfg or mm_config(db)
    sh, md, lg, slope, win = cfg["short"], cfg["mid"], cfg["long"], cfg["slope"], cfg["window"]
    rows = db.price_series(asset_id)
    need = max(lg + slope, md + win)
    if len(rows) < need + 1:
        return MmSignal(None, reason=f"historique trop court ({len(rows)} cours, {need + 1} nécessaires)")
    rows = rows[-(need + 1):]
    if (date.today() - rows[-1][0]).days > 10:
        return MmSignal(None, reason="derniers cours trop anciens (actualise les cours)")
    if (rows[-1][0] - rows[0][0]).days > (need + 1) * 1.6:
        return MmSignal(None, reason="historique de cours incomplet (trous)")
    closes = [c for _d, c in rows]
    cs = [0.0]
    for c in closes:
        cs.append(cs[-1] + c)

    def sma(i: int, n: int) -> float:
        return (cs[i + 1] - cs[i + 1 - n]) / n

    last = len(closes) - 1
    long_now, long_prev = sma(last, lg), sma(last - slope, lg)
    falling = long_now < long_prev
    diff = lambda i: sma(i, sh) - sma(i, md)          # noqa: E731
    cross_idx = None
    for i in range(last - win + 1, last + 1):
        if diff(i - 1) <= 0 < diff(i):
            cross_idx = i
    crossed = cross_idx is not None and diff(last) > 0
    return MmSignal(falling and crossed, falling, crossed, rows[cross_idx][0] if crossed else None,
                    sma(last, sh), sma(last, md), long_now, long_prev)


# ---------------------------------------------------------------- rebond de la MM courte sur la MM moyenne
# prox : écart maximal (en %) entre les deux moyennes au moment du « contact » ; gap : écart minimal (en %) qu'elles avaient
# avant le repli ; window : le contact doit dater des N dernières séances ; up : séances de remontée qui confirment le rebond ;
# slope : 1 = exiger en plus que la MM moyenne soit orientée à la hausse.
REB_DEFAULTS = {"prox": 1, "gap": 3, "window": 10, "up": 2, "slope": 0}
REB_CONTEXT = 20                 # séances examinées avant le contact pour y retrouver l'écart de départ


def reb_config(db: Database) -> dict[str, int]:
    import json
    cfg = dict(REB_DEFAULTS)
    try:
        saved = json.loads(db.get_meta("mm_reb_cfg", ""))
        for k in cfg:
            v = saved.get(k)
            if isinstance(v, int) and not isinstance(v, bool) and v >= (0 if k == "slope" else 1):
                cfg[k] = v
    except (ValueError, TypeError, AttributeError):
        pass
    cfg["slope"] = 1 if cfg["slope"] else 0
    if cfg["prox"] >= cfg["gap"] or cfg["up"] >= cfg["window"]:
        return dict(REB_DEFAULTS)
    return cfg


def set_reb_config(db: Database, cfg: dict[str, int]) -> None:
    import json
    db.set_meta("mm_reb_cfg", json.dumps({k: int(cfg[k]) for k in REB_DEFAULTS}))


class MmRebound:
    """Résultat du test de rebond : ok (signal), None = historique insuffisant.

    `approached` : la MM courte est venue au contact de la MM moyenne sans la croiser ; `crossed_down` : elle est passée dessous."""

    def __init__(self, ok: Optional[bool], touch_date=None, gap_min: float = 0.0, gap_now: float = 0.0, gap_peak: float = 0.0,
                 approached: bool = False, crossed_down: bool = False, rising: bool = False, context: bool = False,
                 mid_up: Optional[bool] = None, reason: str = ""):
        self.ok, self.touch_date, self.gap_min, self.gap_now, self.gap_peak = ok, touch_date, gap_min, gap_now, gap_peak
        self.approached, self.crossed_down, self.rising, self.context, self.mid_up, self.reason = \
            approached, crossed_down, rising, context, mid_up, reason


def mm_rebound(db: Database, asset_id: int, cfg: Optional[dict[str, int]] = None,
               reb: Optional[dict[str, int]] = None) -> MmRebound:
    """La MM courte (10) s'est rapprochée de la MM moyenne (40) sans la croiser à la baisse, puis remonte.

    Écart g = MM courte / MM moyenne - 1, calculé sur les cours déjà stockés (aucune requête). Conditions :
      1. contexte : dans les 20 séances avant le contact, l'écart a atteint au moins `gap` % (la courte était nettement au-dessus) ;
      2. contact : le plus bas de l'écart des `window` dernières séances est positif (pas de croisement) et ≤ `prox` % ;
      3. redémarrage : l'écart augmente à chaque séance depuis `up` séances ;
      4. (option) la MM moyenne est orientée à la hausse.
    Pas de signal si l'historique est trop court, troué ou trop ancien, plutôt qu'un faux résultat."""
    from datetime import date
    cfg = cfg or mm_config(db)
    reb = reb or reb_config(db)
    sh, md, slope = cfg["short"], cfg["mid"], cfg["slope"]
    win, up = reb["window"], reb["up"]
    need = max(md + win + REB_CONTEXT, md + slope) + 1       # la pente optionnelle de la MM moyenne peut demander plus de recul
    rows = db.price_series(asset_id)
    if len(rows) < need:
        return MmRebound(None, reason=f"historique trop court ({len(rows)} cours, {need} nécessaires)")
    rows = rows[-need:]
    if (date.today() - rows[-1][0]).days > 10:
        return MmRebound(None, reason="derniers cours trop anciens (actualise les cours)")
    if (rows[-1][0] - rows[0][0]).days > need * 1.6:
        return MmRebound(None, reason="historique de cours incomplet (trous)")
    closes = [c for _d, c in rows]
    cs = [0.0]
    for c in closes:
        cs.append(cs[-1] + c)

    def sma(i: int, n: int) -> float:
        return (cs[i + 1] - cs[i + 1 - n]) / n

    last = len(closes) - 1
    first = last - win - REB_CONTEXT
    gaps: dict[int, float] = {}
    for i in range(first, last + 1):
        m = sma(i, md)
        gaps[i] = sma(i, sh) / m - 1 if m else 0.0
    lo = last - win
    t = min(range(lo, last + 1), key=lambda i: (gaps[i], i))              # point le plus bas de l'écart (le contact)
    gmin, gnow = gaps[t], gaps[last]
    pk = max(range(max(first, t - REB_CONTEXT), t + 1), key=lambda i: (gaps[i], -i))
    gpeak = gaps[pk]
    crossed_down = gmin <= 0
    approached = 0 < gmin <= reb["prox"] / 100
    context = gpeak >= reb["gap"] / 100 and all(gaps[i] > 0 for i in range(pk, last + 1))
    rising = t <= last - up and all(gaps[i] > gaps[i - 1] for i in range(last - up + 1, last + 1))
    mid_up = sma(last, md) > sma(last - slope, md) if reb["slope"] else None
    ok = approached and context and rising and (mid_up is not False)
    return MmRebound(ok, rows[t][0] if (approached and not crossed_down) else None, gmin, gnow, gpeak,
                     approached, crossed_down, rising, context, mid_up)


# ---------------------------------------------------------------- historique des signaux MM
SIGNAL_KEEP_DAYS = 90


def _record_signal(db: Database, asset_id: int, ok, x_date, prefix: str) -> Optional[bool]:
    """Mémorise un signal actif (un événement = une ligne, identifié par sa date `x_date`). Retourne None s'il n'y a pas de
    signal, sinon True si c'est la première fois qu'il est relevé (« nouveau »), False s'il était déjà connu."""
    import json
    from datetime import date, timedelta
    last = db.last_price(asset_id)
    if not ok or not x_date or not last:
        return None
    key = f"{prefix}{asset_id}"
    try:
        hist = json.loads(db.get_meta(key, "[]"))
    except ValueError:
        hist = []
    day, cross = last[0].isoformat(), x_date.isoformat()
    entry = next((h for h in hist if h.get("x") == cross), None)
    new = entry is None
    if new:
        entry = {"x": cross, "f": day, "l": day}
        hist.append(entry)
    elif entry["l"] < day:
        entry["l"] = day
    else:
        return entry["f"] == day
    limit = (date.today() - timedelta(days=SIGNAL_KEEP_DAYS)).isoformat()
    hist = [h for h in hist if h["f"] >= limit]
    db.set_meta(key, json.dumps(hist))
    return new or entry["f"] == day


def record_mm_signal(db: Database, asset_id: int, sg: "MmSignal") -> Optional[bool]:
    """Signal de croisement : voir `_record_signal`."""
    return _record_signal(db, asset_id, sg.ok, sg.cross_date, "mmsig_")


def record_mm_rebound(db: Database, asset_id: int, rb: "MmRebound") -> Optional[bool]:
    """Signal de rebond (identifié par la date du contact) : voir `_record_signal`."""
    return _record_signal(db, asset_id, rb.ok, rb.touch_date, "mmreb_")


def _history(db: Database, days: int, prefix: str) -> list[tuple]:
    import json
    from datetime import date, timedelta
    limit = (date.today() - timedelta(days=days)).isoformat()
    out = []
    for key, val in db.meta_items(prefix):
        try:
            aid = int(key.split("_", 1)[1])
            for h in json.loads(val):
                if h["f"] >= limit:
                    out.append((date.fromisoformat(h["f"]), aid, date.fromisoformat(h["x"]), date.fromisoformat(h["l"])))
        except (ValueError, KeyError, TypeError):
            continue
    out.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return out


def mm_signal_history(db: Database, days: int = SIGNAL_KEEP_DAYS) -> list[tuple]:
    """[(détecté le, id actif, date du croisement, dernier relevé)] des `days` derniers jours, du plus récent au plus ancien."""
    return _history(db, days, "mmsig_")


def mm_rebound_history(db: Database, days: int = SIGNAL_KEEP_DAYS) -> list[tuple]:
    """Idem pour les rebonds : [(détecté le, id actif, date du contact, dernier relevé)]."""
    return _history(db, days, "mmreb_")
