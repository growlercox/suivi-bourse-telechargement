"""Cours de bourse via Yahoo Finance (bibliothèque yfinance), avec cache en base.

La récupération réseau (fetch_*) est séparée de l'écriture en base (store) afin de
pouvoir tourner dans un thread sans toucher à SQLite.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Callable, Optional

from .db import Database

Provider = Callable[[str, date], tuple[str, list[tuple[date, float]]]]
# (symbole, date cible) -> (date, cours) du dernier jour de bourse avant la date cible, ou None
RefProvider = Callable[[str, date], Optional[tuple[date, float]]]


@dataclass
class FetchRequest:
    asset_id: int
    symbol: str
    start: date
    currency: str
    ref_target: Optional[date] = None      # si renseigné : on récupère aussi le cours d'il y a 5 ans
    ref1_target: Optional[date] = None     # idem pour le cours d'il y a 1 an
    ref3_target: Optional[date] = None     # idem pour le cours d'il y a 3 mois
    ref3y_target: Optional[date] = None    # idem pour le cours d'il y a 3 ans
    want_roce: bool = False                # récupérer aussi les états financiers (ROCE)


@dataclass
class FetchResult:
    asset_id: int
    symbol: str
    rows: list[tuple[date, float]] = field(default_factory=list)
    currency: str = ""
    error: str = ""
    ref_done: bool = False                  # le cours d'il y a 5 ans a été cherché (même s'il n'existe pas)
    ref: Optional[tuple[date, float]] = None
    ref1_done: bool = False
    ref1: Optional[tuple[date, float]] = None
    ref3_done: bool = False
    ref3: Optional[tuple[date, float]] = None
    ref3y_done: bool = False
    ref3y: Optional[tuple[date, float]] = None
    roce_done: bool = False
    roce: list[tuple] = field(default_factory=list)


@dataclass
class FxResult:
    currency: str
    rows: list[tuple[date, float]] = field(default_factory=list)
    error: str = ""


def yahoo_history(symbol: str, start: date) -> tuple[str, list[tuple[date, float]]]:
    """Retourne (devise, [(date, cours de clôture non ajusté)])."""
    import yfinance as yf

    t = yf.Ticker(symbol)
    h = t.history(start=start.isoformat(), auto_adjust=False, actions=False)
    if h is None or h.empty:
        raise ValueError("aucun cours trouvé (ticker incorrect ?)")
    cur = ""
    try:
        cur = (t.history_metadata or {}).get("currency", "") or ""
    except Exception:
        pass
    scale = 1.0
    if cur == "GBp":          # Londres cote en pence
        cur, scale = "GBP", 0.01
    elif cur == "ZAc":
        cur, scale = "ZAR", 0.01
    rows = []
    for idx, close in h["Close"].dropna().items():
        d = idx.date() if hasattr(idx, "date") else idx
        rows.append((d, float(close) * scale))
    return cur, rows


AtrProvider = Callable[[str], Optional[float]]      # symbole -> ATR(14) dans la devise de cotation, ou None


def yahoo_atr(symbol: str) -> Optional[float]:
    """ATR(14) de Wilder calculé sur les plus hauts, plus bas et clôtures de Yahoo (non ajustés des dividendes).

    Même échelle que les cours enregistrés en base (devise de cotation, pences ramenées en livres). Renvoie None si
    Yahoo n'a pas assez de séances. Réseau : à appeler hors du thread de l'interface."""
    import yfinance as yf

    from .airbag import compute_atr

    t = yf.Ticker(symbol)
    h = t.history(start=(date.today() - timedelta(days=200)).isoformat(), auto_adjust=False, actions=False)
    if h is None or h.empty or not {"High", "Low", "Close"} <= set(h.columns):
        return None
    scale = 1.0
    try:
        if (t.history_metadata or {}).get("currency", "") in ("GBp", "ZAc"):
            scale = 0.01
    except Exception:
        pass
    bars = [(float(hi) * scale, float(lo) * scale, float(cl) * scale)
            for hi, lo, cl in h[["High", "Low", "Close"]].dropna().itertuples(index=False)]
    return compute_atr(bars)


LowProvider = Callable[[str, date], Optional[tuple]]     # (symbole, depuis) -> (plus bas, date du plus bas) ou None


def yahoo_lowest(symbol: str, since: date) -> Optional[tuple]:
    """Plus bas de séance le plus bas depuis `since` (devise de cotation, pences ramenés en livres) : (prix, date).

    Sert à savoir si un stop a pu être touché en séance même si la clôture est repartie à la hausse.
    Renvoie None si Yahoo ne donne rien. Réseau : à appeler hors du thread de l'interface."""
    import yfinance as yf

    t = yf.Ticker(symbol)
    h = t.history(start=since.isoformat(), auto_adjust=False, actions=False)
    if h is None or h.empty or "Low" not in h.columns:
        return None
    lows = h["Low"].dropna()
    if lows.empty:
        return None
    scale = 1.0
    try:
        if (t.history_metadata or {}).get("currency", "") in ("GBp", "ZAc"):
            scale = 0.01
    except Exception:
        pass
    day = lows.idxmin()
    return float(lows.min()) * scale, (day.date() if hasattr(day, "date") else day)


ROCE_VERSION = 3       # 3 : + détail EBIT / capitaux ; 2 : capitaux investis (fonds propres + dettes financières) ; 1 : actif - dettes CT


def yahoo_roce(symbol: str) -> list[tuple]:
    """[(clôture, ROCE, EBIT, capitaux investis, EBIT normalisé ou None)] du plus ancien au plus récent.

    ROCE = EBIT / capitaux investis (fonds propres + dettes financières).

    Liste vide si Yahoo n'a pas les lignes nécessaires. Les sociétés financières (banques, assurances), qui n'ont pas
    de « dettes à court terme » dans leur bilan Yahoo, et les ETF sont ainsi écartés."""
    import math

    import yfinance as yf

    t = yf.Ticker(symbol)
    inc, bal = t.income_stmt, t.balance_sheet
    if inc is None or bal is None or inc.empty or bal.empty:
        return []

    def row(df, names):
        for n in names:
            if n in df.index:
                return df.loc[n]
        return None

    ebit = row(inc, ("EBIT", "Operating Income"))
    nebit = row(inc, ("Normalized EBIT",))
    cl = row(bal, ("Current Liabilities", "Total Current Liabilities"))      # sert de filtre : absent chez les banques et assureurs
    ic = row(bal, ("Invested Capital",))
    debt = row(bal, ("Total Debt",))
    equity = row(bal, ("Stockholders Equity", "Common Stock Equity", "Total Equity Gross Minority Interest"))
    if ebit is None or cl is None or (ic is None and (debt is None or equity is None)):
        return []
    out = []
    for col in inc.columns:
        d = col.date() if hasattr(col, "date") else col
        bcol = next((c for c in bal.columns if abs(((c.date() if hasattr(c, "date") else c) - d).days) <= 20), None)
        if bcol is None:
            continue
        e = float(ebit[col])
        cap = float(ic[bcol]) if ic is not None else float(debt[bcol]) + float(equity[bcol])
        if math.isnan(e) or math.isnan(cap) or cap <= 0:
            continue
        ne = None
        if nebit is not None:
            v = float(nebit[col])
            ne = None if math.isnan(v) else v
        out.append((d, e / cap, e, cap, ne))
    return sorted(out, key=lambda x: x[0])


def years_ago(d: date, years: int) -> date:
    try:
        return d.replace(year=d.year - years)
    except ValueError:      # 29 février
        return d.replace(year=d.year - years, day=28)


def yahoo_ref(symbol: str, target: date) -> Optional[tuple[date, float]]:
    """Cours de clôture (non ajusté des dividendes) du dernier jour de bourse avant `target`.
    Ne télécharge qu'une fenêtre de quelques jours, pas l'historique complet."""
    import yfinance as yf

    t = yf.Ticker(symbol)
    h = t.history(start=(target - timedelta(days=10)).isoformat(), end=(target + timedelta(days=2)).isoformat(),
                  auto_adjust=False, actions=False)
    if h is None or h.empty:
        return None
    scale = 1.0
    try:
        cur = (t.history_metadata or {}).get("currency", "") or ""
        if cur in ("GBp", "ZAc"):
            scale = 0.01
    except Exception:
        pass
    best = None
    for idx, close in h["Close"].dropna().items():
        d = idx.date() if hasattr(idx, "date") else idx
        if d <= target:
            best = (d, float(close) * scale)
    return best


@dataclass
class BenchFetch:
    symbol: str
    rows: list[tuple[date, float]] = field(default_factory=list)   # cours convertis en EUR
    error: str = ""


def fetch_benchmark(symbol: str, start: date, provider: Provider = yahoo_history) -> BenchFetch:
    """Historique d'un benchmark, converti en euros si besoin (réseau : à appeler hors du thread de l'interface)."""
    from bisect import bisect_right
    try:
        cur, rows = provider(symbol, start)
        if cur and cur != "EUR":
            _, fx = provider(f"EUR{cur}=X", start)      # unités de `cur` pour 1 EUR
            ds = [d for d, _ in fx]
            rs = [r for _, r in fx]
            if not ds:
                raise ValueError(f"taux EUR/{cur} introuvable")
            conv = []
            for d, c in rows:
                i = max(0, bisect_right(ds, d) - 1)
                if rs[i] > 0:
                    conv.append((d, c / rs[i]))
            rows = conv
        if not rows:
            raise ValueError("aucun cours trouvé (symbole incorrect ?)")
        return BenchFetch(symbol, rows)
    except Exception as e:  # noqa: BLE001
        return BenchFetch(symbol, error=str(e) or e.__class__.__name__)


def bench_start(db: Database, symbol: str, today: Optional[date] = None) -> date:
    """Date de départ du téléchargement : un peu avant la première opération, en incrémental ensuite."""
    ops = [o for o in db.operations() if o.asset_id is not None]
    base = (min(o.date for o in ops) if ops else (today or date.today())) - timedelta(days=10)
    last = db.bench_last_date(symbol)
    return max(base, last - timedelta(days=7)) if last else base


def is_rate_limited(message: str) -> bool:
    m = (message or "").lower()
    return "too many requests" in m or bool(re.search(r"\b429\b", m)) or "rate limit" in m or "ratelimit" in m


def rate_limited(results: list["FetchResult"]) -> bool:
    return any(r.error and is_rate_limited(r.error) for r in results)


def search_tickers(query: str, limit: int = 8) -> list[dict]:
    """Recherche de tickers Yahoo par nom, ISIN ou symbole."""
    import yfinance as yf

    res = yf.Search(query, max_results=limit)
    out = []
    for q in getattr(res, "quotes", []) or []:
        out.append({
            "symbol": q.get("symbol", ""),
            "name": q.get("longname") or q.get("shortname") or "",
            "exchange": q.get("exchDisp") or q.get("exchange") or "",
            "type": q.get("typeDisp") or q.get("quoteType") or "",
        })
    return out


def _roce_stale(db: Database, a, today: date) -> bool:
    """Les états financiers ne changent qu'à chaque publication : on les redemande au plus une fois par mois,
    et seulement pour les actifs qui sont (ou peuvent être) des actions."""
    classe = db.classification(a.id).get("classe") or {}
    if classe and classe.get("Actions", 0.0) < 50.0:
        return False
    r = db.roce(a.id)
    if r.get("ticker") != a.ticker or not r.get("computed") or r.get("v") != ROCE_VERSION:
        return True
    return (today - date.fromisoformat(r["computed"])).days > 30


def stats_history_days() -> int:
    from .stats import MM_HISTORY_DAYS
    return MM_HISTORY_DAYS


def _mm_tried(db: Database, asset_id: int, today: date) -> bool:
    v = db.get_meta(f"mm_try_{asset_id}", "")
    try:
        return bool(v) and (today - date.fromisoformat(v)).days < 30
    except ValueError:
        return False


def build_requests(db: Database, today: Optional[date] = None,
                   only: Optional[set[int]] = None, full: bool = False) -> tuple[list[FetchRequest], list[str], date]:
    """Prépare les téléchargements : un par actif avec ticker, + devises étrangères."""
    today = today or date.today()
    ops = db.operations()
    first_op: dict[int, date] = {}
    for o in ops:
        if o.asset_id is not None:
            first_op[o.asset_id] = min(o.date, first_op.get(o.asset_id, o.date))
    reqs: list[FetchRequest] = []
    currencies: set[str] = set()
    earliest = today
    watched = db.watched_ids()          # actifs d'une liste de surveillance : actualisés même sans opération
    for a in db.assets():
        if not a.ticker or (only is None and a.id not in first_op and a.id not in watched):
            continue
        if only is not None and a.id not in only:
            continue
        last = db.last_price(a.id)
        base = first_op.get(a.id, today - timedelta(days=30)) - timedelta(days=10)
        # incrémental : on repart quelques jours avant le dernier cours connu
        if last and last[2] == "yahoo" and not full:       # `full` : on retélécharge tout l'historique depuis l'achat
            start = max(base, last[0] - timedelta(days=7))
        else:
            start = base
        # rattrapage unique de l'historique (~14 mois) pour le signal de moyennes mobiles ; réessayé au plus une fois par mois
        first = db.first_price_date(a.id)
        if (first is None or first > today - timedelta(days=stats_history_days() - 40)) and not _mm_tried(db, a.id, today):
            start = min(start, today - timedelta(days=stats_history_days()))
            db.set_meta(f"mm_try_{a.id}", today.isoformat())
        ref = db.ref(a.id)
        if ref.get("ticker") != a.ticker:
            ref = {}

        def stale(which: str, days_ok: int) -> bool:
            r = ref.get(which)
            if not r:
                return True
            # cours trouvé : on le revérifie de temps en temps ; actif trop récent : on retente moins souvent
            return (today - date.fromisoformat(r["computed"])).days > (days_ok if r.get("date") else 30)

        reqs.append(FetchRequest(a.id, a.ticker, start, a.currency,
                                 ref_target=years_ago(today, 5) if stale("5y", 60) else None,
                                 ref1_target=years_ago(today, 1) if stale("1y", 7) else None,
                                 ref3_target=today - timedelta(days=91) if stale("3m", 7) else None,
                                 ref3y_target=years_ago(today, 3) if stale("3y", 60) else None,
                                 want_roce=_roce_stale(db, a, today)))
        earliest = min(earliest, base, start)
        if a.currency != "EUR":
            currencies.add(a.currency)
    return reqs, sorted(currencies), earliest


def fetch_all(reqs: list[FetchRequest], currencies: list[str], fx_start: date,
              provider: Provider = yahoo_history,
              progress: Optional[Callable[[str], None]] = None,
              ref_provider: Optional[RefProvider] = None,
              fin_provider: Optional[Callable[[str], list]] = None) -> tuple[list[FetchResult], list[FxResult]]:
    results: list[FetchResult] = []
    for r in reqs:
        if progress:
            progress(r.symbol)
        try:
            cur, rows = provider(r.symbol, r.start)
            res = FetchResult(r.asset_id, r.symbol, rows, cur)
            if ref_provider:
                for target, attr in ((r.ref_target, "ref"), (r.ref1_target, "ref1"), (r.ref3_target, "ref3"),
                                       (r.ref3y_target, "ref3y")):
                    if not target:
                        continue
                    try:
                        setattr(res, attr, ref_provider(r.symbol, target))
                        setattr(res, attr + "_done", True)
                    except Exception:  # noqa: BLE001 - info facultative : on réessaiera à la prochaine actualisation
                        pass
            if fin_provider and r.want_roce:
                try:
                    res.roce = fin_provider(r.symbol)
                    res.roce_done = True
                except Exception as e:  # noqa: BLE001 - info facultative
                    if is_rate_limited(str(e)):
                        fin_provider = None        # Yahoo limite : on arrête les états financiers pour cette fois
            results.append(res)
        except Exception as e:  # noqa: BLE001 - on veut continuer sur les autres actifs
            results.append(FetchResult(r.asset_id, r.symbol, error=str(e) or e.__class__.__name__))
            if is_rate_limited(str(e)):
                break           # Yahoo refuse : on n'insiste pas, on réessaiera plus tard
    fx_results: list[FxResult] = []
    for c in currencies:
        if progress:
            progress(f"EUR{c}=X")
        try:
            _, rows = provider(f"EUR{c}=X", fx_start)
            # Yahoo donne "unités de c pour 1 EUR" -> on stocke la valeur en EUR de 1 unité de c
            fx_results.append(FxResult(c, [(d, 1.0 / v) for d, v in rows if v > 0]))
        except Exception as e:  # noqa: BLE001
            fx_results.append(FxResult(c, error=str(e) or e.__class__.__name__))
    return results, fx_results


def store(db: Database, results: list[FetchResult], fx_results: list[FxResult]) -> list[str]:
    """Écrit en base et retourne la liste des messages d'avertissement."""
    msgs: list[str] = []
    for r in results:
        a = db.asset(r.asset_id)
        if r.error:
            msgs.append(f"{r.symbol} : {r.error}")
            continue
        db.save_prices(r.asset_id, r.rows, "yahoo")
        for which, done, val in (("5y", r.ref_done, r.ref), ("1y", r.ref1_done, r.ref1), ("3m", r.ref3_done, r.ref3),
                                    ("3y", r.ref3y_done, r.ref3y)):
            if done:
                db.set_ref(r.asset_id, r.symbol, which, date.today(), val[0] if val else None, val[1] if val else None)
        if r.roce_done:
            db.set_roce(r.asset_id, r.symbol, date.today(), r.roce, ROCE_VERSION)
        if a and r.currency and r.currency != a.currency:
            msgs.append(f"{a.name} : Yahoo indique la devise {r.currency}, "
                        f"mais l'actif est enregistré en {a.currency}. Corrige-le dans « Actifs ».")
    for f in fx_results:
        if f.error:
            msgs.append(f"Taux EUR/{f.currency} : {f.error}")
        else:
            db.save_fx(f.currency, f.rows)
    db.set_meta("last_refresh", date.today().isoformat())
    return msgs


def fix_operation_fx(db: Database) -> int:
    """Renseigne le taux de change des opérations en devise étrangère restées à 1,0."""
    from bisect import bisect_right
    assets = {a.id: a for a in db.assets()}
    cache: dict[str, tuple[list[date], list[float]]] = {}
    n = 0
    for o in db.operations():
        a = assets.get(o.asset_id) if o.asset_id else None
        if not a or a.currency == "EUR" or abs(o.fx - 1.0) > 1e-12 or o.kind not in ("achat", "vente"):
            continue
        if a.currency not in cache:
            ser = db.fx_series(a.currency)
            cache[a.currency] = ([d for d, _ in ser], [r for _, r in ser])
        ds, rs = cache[a.currency]
        if not ds:
            continue
        i = max(0, bisect_right(ds, o.date) - 1)
        o.fx = rs[i]
        db.update_operation(o)
        n += 1
    return n


def refresh(db: Database, provider: Provider = yahoo_history,
            progress: Optional[Callable[[str], None]] = None,
            ref_provider: Optional[RefProvider] = None, fin_provider: Optional[Callable[[str], list]] = None) -> list[str]:
    reqs, currencies, earliest = build_requests(db)
    results, fx_results = fetch_all(reqs, currencies, earliest, provider, progress, ref_provider, fin_provider)
    msgs = store(db, results, fx_results)
    fix_operation_fx(db)
    return msgs
