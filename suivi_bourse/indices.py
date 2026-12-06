"""Bande des indices boursiers (variation du jour) affichée en haut de la fenêtre."""
from __future__ import annotations

from typing import Optional

from .prices import is_rate_limited

LIST_KEY = "index_list"
BAR_KEY = "index_bar"

# Indices proposés (symbole Yahoo, nom)
CANDIDATES = [
    ("^FCHI", "CAC 40"), ("^GDAXI", "DAX"), ("^STOXX50E", "Euro Stoxx 50"), ("^STOXX", "STOXX Europe 600"),
    ("^FTSE", "FTSE 100"), ("^GSPC", "S&P 500"), ("^NDX", "Nasdaq 100"), ("^DJI", "Dow Jones"),
    ("^N225", "Nikkei 225"), ("^HSI", "Hang Seng"),
]
DEFAULTS = CANDIDATES[:2] + [CANDIDATES[5], CANDIDATES[6]]      # CAC 40, DAX, S&P 500, Nasdaq 100


def load_list(db) -> list[tuple[str, str]]:
    import json
    raw = db.get_meta(LIST_KEY, "")
    if raw:
        try:
            out = [(str(a).strip(), str(b).strip()) for a, b in json.loads(raw) if str(a).strip()]
            if out:
                return out
        except (ValueError, TypeError):
            pass
    return list(DEFAULTS)


def save_list(db, items: list[tuple[str, str]]) -> None:
    import json
    db.set_meta(LIST_KEY, json.dumps([[a, b] for a, b in items], ensure_ascii=False))


def label_for(symbol: str, known: list[tuple[str, str]]) -> str:
    for s, n in list(known) + CANDIDATES:
        if s.upper() == symbol.upper() and n:
            return n
    return symbol


def yahoo_indices(symbols: list[str]) -> dict[str, tuple[float, float, str]]:
    """{symbole: (dernier cours, clôture précédente, heure de la cotation)} ; les symboles en échec sont omis.

    Lève une exception si Yahoo limite les requêtes."""
    import yfinance as yf

    out: dict[str, tuple[float, float, str]] = {}
    for sym in symbols:
        try:
            t = yf.Ticker(sym)
            last = prev = None
            when = ""
            try:
                fi = t.fast_info
                last, prev = float(fi["last_price"]), float(fi["previous_close"])
            except Exception:  # noqa: BLE001 - on retombe sur l'historique journalier
                h = t.history(period="5d", interval="1d")["Close"].dropna()
                if len(h) >= 2:
                    last, prev = float(h.iloc[-1]), float(h.iloc[-2])
                    when = h.index[-1].strftime("%d/%m/%Y")
            if last and prev and prev > 0:
                out[sym] = (last, prev, when)
        except Exception as e:  # noqa: BLE001
            if is_rate_limited(str(e)):
                raise
    return out


def change(quote: Optional[tuple[float, float, str]]) -> Optional[float]:
    return None if not quote or quote[1] <= 0 else quote[0] / quote[1] - 1
