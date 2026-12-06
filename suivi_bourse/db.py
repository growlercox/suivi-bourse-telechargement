"""Base de données locale (SQLite) : enveloppes, actifs, opérations, cours."""
from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Optional

KINDS = ["achat", "vente", "dividende", "versement", "retrait", "frais"]
KIND_LABELS = {
    "achat": "Achat",
    "vente": "Vente",
    "dividende": "Dividende / coupon",
    "versement": "Versement (apport d'argent)",
    "retrait": "Retrait",
    "frais": "Frais",
    # pas dans KINDS : créée uniquement par « Corriger le solde espèces » (montant signé, sans effet sur le TRI)
    "regularisation": "Régularisation des espèces",
    # idem : créée uniquement par « Corriger le PRU » (price = PRU imposé en EUR, sans effet sur les espèces ni sur le TRI)
    "correction_pru": "Correction du PRU",
}
ENVELOPE_TYPES = ["PEA", "PEA-PME", "CTO", "Assurance-vie", "PER", "Crypto", "Livret / autre"]

SCHEMA = """
CREATE TABLE IF NOT EXISTS envelopes(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'CTO',
    track_cash INTEGER NOT NULL DEFAULT 0,
    virtual INTEGER NOT NULL DEFAULT 0,
    created TEXT NOT NULL DEFAULT (date('now'))
);
CREATE TABLE IF NOT EXISTS assets(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ticker TEXT NOT NULL DEFAULT '',
    name TEXT NOT NULL,
    currency TEXT NOT NULL DEFAULT 'EUR'
);
CREATE TABLE IF NOT EXISTS operations(
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    envelope_id INTEGER NOT NULL REFERENCES envelopes(id) ON DELETE CASCADE,
    asset_id INTEGER REFERENCES assets(id),
    date TEXT NOT NULL,
    kind TEXT NOT NULL,
    quantity REAL NOT NULL DEFAULT 0,
    price REAL NOT NULL DEFAULT 0,
    fx REAL NOT NULL DEFAULT 1,
    fees REAL NOT NULL DEFAULT 0,
    amount REAL NOT NULL DEFAULT 0,
    note TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_ops_env ON operations(envelope_id, date);
CREATE TABLE IF NOT EXISTS prices(
    asset_id INTEGER NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
    date TEXT NOT NULL,
    close REAL NOT NULL,
    source TEXT NOT NULL DEFAULT 'yahoo',
    PRIMARY KEY(asset_id, date)
);
CREATE TABLE IF NOT EXISTS fx(
    currency TEXT NOT NULL,
    date TEXT NOT NULL,
    rate REAL NOT NULL,          -- valeur en EUR de 1 unité de la devise
    PRIMARY KEY(currency, date)
);
CREATE TABLE IF NOT EXISTS watchlists(         -- listes d'actifs à surveiller
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS watch_items(
    list_id INTEGER NOT NULL REFERENCES watchlists(id) ON DELETE CASCADE,
    asset_id INTEGER NOT NULL REFERENCES assets(id) ON DELETE CASCADE,
    PRIMARY KEY(list_id, asset_id)
);
CREATE TABLE IF NOT EXISTS airbag_trades(      -- projets de trade (onglet Airbag) : simulations, sans effet sur les comptes
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    envelope_id INTEGER,                       -- NULL = projet rattaché à la vue globale
    asset_id INTEGER,                          -- NULL = titre saisi librement
    label TEXT NOT NULL DEFAULT '',
    currency TEXT NOT NULL DEFAULT 'EUR',
    fx REAL NOT NULL DEFAULT 1,                -- valeur en EUR de 1 unité de la devise, au moment du calcul
    mode TEXT NOT NULL DEFAULT 'stop',         -- niveau saisi : 'stop' ou 'target' (l'autre est calculé)
    buy REAL NOT NULL,
    stop REAL NOT NULL,
    target REAL NOT NULL,
    sold_pct REAL NOT NULL DEFAULT 50,         -- part vendue au target, en %
    fee_pct REAL NOT NULL DEFAULT 0,           -- frais de courtage par ordre, en %
    risk_pct REAL NOT NULL DEFAULT 0.5,        -- part du capital risquée, en %
    capital REAL NOT NULL DEFAULT 0,           -- capital de référence (EUR) au moment du calcul
    quantity REAL NOT NULL DEFAULT 0,
    created TEXT NOT NULL DEFAULT (date('now'))
);
CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS bench_prices(      -- cours (convertis en EUR) des benchmarks de comparaison
    symbol TEXT NOT NULL,
    date TEXT NOT NULL,
    close REAL NOT NULL,
    PRIMARY KEY(symbol, date)
);
"""


def data_dir() -> Path:
    override = os.environ.get("SUIVI_BOURSE_DIR")
    if override:
        d = Path(override)
    elif os.name == "nt":
        d = Path(os.environ.get("APPDATA", str(Path.home()))) / "SuiviBourse"
    else:
        d = Path(os.environ.get("XDG_DATA_HOME", str(Path.home() / ".local" / "share"))) / "SuiviBourse"
    d.mkdir(parents=True, exist_ok=True)
    return d


def default_db_path() -> Path:
    return data_dir() / "suivi_bourse.db"


@dataclass
class Envelope:
    id: int
    name: str
    kind: str
    track_cash: bool
    virtual: bool = False          # portefeuille d'entraînement : jamais compté dans la vue globale


@dataclass
class Asset:
    id: int
    ticker: str
    name: str
    currency: str


@dataclass
class Operation:
    id: int
    envelope_id: int
    asset_id: Optional[int]
    date: date
    kind: str
    quantity: float = 0.0
    price: float = 0.0
    fx: float = 1.0
    fees: float = 0.0
    amount: float = 0.0
    note: str = ""

    @property
    def gross_eur(self) -> float:
        """Montant brut en euros d'un achat/vente (hors frais)."""
        return self.quantity * self.price * self.fx


@dataclass
class AirbagTrade:
    """Projet de trade de l'onglet Airbag (prix dans la devise de cotation, capital en euros)."""
    id: int
    envelope_id: Optional[int]
    asset_id: Optional[int]
    label: str
    buy: float
    stop: float
    target: float
    sold_pct: float = 50.0
    fee_pct: float = 0.0
    risk_pct: float = 0.5
    capital: float = 0.0
    quantity: float = 0.0
    currency: str = "EUR"
    fx: float = 1.0
    mode: str = "stop"
    created: Optional[date] = None
    executed: Optional[date] = None          # date de l'achat réel (bouton « Acheter » de l'onglet Airbag), sinon None
    closed: Optional[date] = None            # date de clôture (stop exécuté, vendu, abandonné) : le stop n'est plus surveillé


_AIRBAG_COLS = ("envelope_id", "asset_id", "label", "currency", "fx", "mode", "buy", "stop", "target", "sold_pct",
                "fee_pct", "risk_pct", "capital", "quantity")


def _op(r: sqlite3.Row) -> Operation:
    return Operation(
        id=r["id"], envelope_id=r["envelope_id"], asset_id=r["asset_id"],
        date=date.fromisoformat(r["date"]), kind=r["kind"], quantity=r["quantity"],
        price=r["price"], fx=r["fx"], fees=r["fees"], amount=r["amount"], note=r["note"],
    )


class Database:
    def __init__(self, path: str | Path | None = None):
        self.path = str(path or default_db_path())
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(SCHEMA)
        env_cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(envelopes)")}
        if "virtual" not in env_cols:                    # ajouté en 1.0.37 : portefeuilles virtuels (entraînement)
            self.conn.execute("ALTER TABLE envelopes ADD COLUMN virtual INTEGER NOT NULL DEFAULT 0")
        cols = {r["name"] for r in self.conn.execute("PRAGMA table_info(airbag_trades)")}
        if "executed" not in cols:                       # ajouté en 1.0.20 : date d'achat réel du projet
            self.conn.execute("ALTER TABLE airbag_trades ADD COLUMN executed TEXT")
        if "closed" not in cols:                         # ajouté en 1.0.39 : projet clôturé (plus d'alerte de stop)
            self.conn.execute("ALTER TABLE airbag_trades ADD COLUMN closed TEXT")
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    # ---- enveloppes
    def envelopes(self) -> list[Envelope]:
        rows = self.conn.execute("SELECT * FROM envelopes ORDER BY id").fetchall()
        return [Envelope(r["id"], r["name"], r["kind"], bool(r["track_cash"]), bool(r["virtual"])) for r in rows]

    def add_envelope(self, name: str, kind: str, track_cash: bool, virtual: bool = False) -> int:
        cur = self.conn.execute(
            "INSERT INTO envelopes(name, kind, track_cash, virtual) VALUES(?,?,?,?)", (name, kind, int(track_cash), int(virtual)))
        self.conn.commit()
        return int(cur.lastrowid)

    def update_envelope(self, env_id: int, name: str, kind: str, track_cash: bool, virtual: bool = False) -> None:
        self.conn.execute("UPDATE envelopes SET name=?, kind=?, track_cash=?, virtual=? WHERE id=?",
                          (name, kind, int(track_cash), int(virtual), env_id))
        self.conn.commit()

    def delete_envelope(self, env_id: int) -> None:
        self.conn.execute("DELETE FROM operations WHERE envelope_id=?", (env_id,))
        self.conn.execute("DELETE FROM airbag_trades WHERE envelope_id=?", (env_id,))
        self.conn.execute("DELETE FROM envelopes WHERE id=?", (env_id,))
        self.conn.execute("DELETE FROM meta WHERE key IN (?,?,?,?,?)",
                          (f"pos_cols_{env_id}", f"pos_order_{env_id}", f"airbag_frais_{env_id}",
                           f"sold_cols_{env_id}", f"sold_order_{env_id}"))
        self.conn.execute("DELETE FROM meta WHERE key IN (?,?)", (f"airbag_risque_{env_id}", f"airbag_part_{env_id}"))
        self.conn.commit()

    # ---- actifs
    def assets(self) -> list[Asset]:
        rows = self.conn.execute("SELECT * FROM assets ORDER BY name COLLATE NOCASE").fetchall()
        return [Asset(r["id"], r["ticker"], r["name"], r["currency"]) for r in rows]

    def asset(self, asset_id: int) -> Optional[Asset]:
        r = self.conn.execute("SELECT * FROM assets WHERE id=?", (asset_id,)).fetchone()
        return Asset(r["id"], r["ticker"], r["name"], r["currency"]) if r else None

    def find_asset(self, ticker: str = "", name: str = "") -> Optional[Asset]:
        if ticker:
            r = self.conn.execute("SELECT * FROM assets WHERE upper(ticker)=upper(?)", (ticker,)).fetchone()
            if r:
                return Asset(r["id"], r["ticker"], r["name"], r["currency"])
        if name:
            r = self.conn.execute("SELECT * FROM assets WHERE lower(name)=lower(?)", (name,)).fetchone()
            if r:
                return Asset(r["id"], r["ticker"], r["name"], r["currency"])
        return None

    def add_asset(self, ticker: str, name: str, currency: str = "EUR") -> int:
        cur = self.conn.execute("INSERT INTO assets(ticker, name, currency) VALUES(?,?,?)",
                                (ticker.strip().upper(), name.strip(), currency.strip().upper() or "EUR"))
        self.conn.commit()
        return int(cur.lastrowid)

    def update_asset(self, asset_id: int, ticker: str, name: str, currency: str) -> None:
        old = self.asset(asset_id)
        ticker, currency = ticker.strip().upper(), (currency.strip().upper() or "EUR")
        if old and (old.ticker != ticker or old.currency != currency):
            # autre place de cotation / autre devise : les anciens cours Yahoo ne sont plus valables
            self.conn.execute("DELETE FROM prices WHERE asset_id=? AND source='yahoo'", (asset_id,))
        self.conn.execute("UPDATE assets SET ticker=?, name=?, currency=? WHERE id=?",
                          (ticker.strip().upper(), name.strip(), currency.strip().upper() or "EUR", asset_id))
        self.conn.commit()

    def asset_in_use(self, asset_id: int) -> bool:
        return self.conn.execute("SELECT 1 FROM operations WHERE asset_id=? LIMIT 1", (asset_id,)).fetchone() is not None

    def delete_asset(self, asset_id: int) -> None:
        self.conn.execute("DELETE FROM watch_items WHERE asset_id=?", (asset_id,))
        self.conn.execute("UPDATE airbag_trades SET asset_id=NULL WHERE asset_id=?", (asset_id,))   # le projet garde son libellé
        self.conn.execute("DELETE FROM assets WHERE id=?", (asset_id,))
        self.conn.execute("DELETE FROM meta WHERE key IN (?,?,?)",
                          (f"target_{asset_id}", f"ref_{asset_id}", f"class_{asset_id}"))
        self.conn.commit()

    # ---- fusion de doublons
    def asset_info_score(self, asset_id: int) -> tuple:
        """Mesure de richesse d'un actif (pour proposer lequel conserver) : ticker, classement, cours, opérations."""
        a = self.asset(asset_id)
        n_prices = self.conn.execute("SELECT COUNT(*) FROM prices WHERE asset_id=?", (asset_id,)).fetchone()[0]
        n_ops = self.conn.execute("SELECT COUNT(*) FROM operations WHERE asset_id=?", (asset_id,)).fetchone()[0]
        n_axes = sum(1 for v in self.classification(asset_id).values() if v)
        return (1 if a and a.ticker else 0, n_axes, n_prices, n_ops)

    def merge_assets(self, keep_id: int, other_ids: list[int]) -> None:
        """Rattache à `keep_id` les opérations, cours, listes et réglages des autres actifs, puis supprime ceux-ci.

        Rien n'est perdu côté enveloppes : leurs opérations pointent désormais sur l'actif conservé.
        Les informations manquantes de l'actif conservé (classement, objectif, cours) sont complétées par celles des autres.
        """
        others = [i for i in other_ids if i != keep_id]
        keep = self.asset(keep_id)
        if keep is None:
            raise ValueError("Actif à conserver introuvable.")
        for oid in others:
            o = self.asset(oid)
            if o is None:
                continue
            if o.currency != keep.currency:
                raise ValueError(f"« {o.name} » est coté en {o.currency} et « {keep.name} » en {keep.currency} : fusion impossible.")
        for oid in others:
            self.conn.execute("UPDATE operations SET asset_id=? WHERE asset_id=?", (keep_id, oid))
            self.conn.execute("UPDATE airbag_trades SET asset_id=? WHERE asset_id=?", (keep_id, oid))
            self.conn.execute("INSERT OR IGNORE INTO prices(asset_id, date, close, source) "
                              "SELECT ?, date, close, source FROM prices WHERE asset_id=?", (keep_id, oid))
            self.conn.execute("INSERT OR IGNORE INTO watch_items(list_id, asset_id) "
                              "SELECT list_id, ? FROM watch_items WHERE asset_id=?", (keep_id, oid))
            # classement : on complète les axes vides
            cur = self.classification(keep_id)
            for ax, parts in self.classification(oid).items():
                if parts and not cur.get(ax):
                    cur[ax] = parts
            self.set_classification(keep_id, cur)
            if self.target_price(keep_id) is None and self.target_price(oid) is not None:
                self.set_target_price(keep_id, self.target_price(oid))
            self.conn.execute("DELETE FROM prices WHERE asset_id=?", (oid,))
            self.delete_asset(oid)
        self.conn.commit()

    # ---- listes de surveillance
    def watchlists(self) -> list[tuple[int, str]]:
        return [(r["id"], r["name"]) for r in
                self.conn.execute("SELECT id, name FROM watchlists ORDER BY name COLLATE NOCASE").fetchall()]

    def add_watchlist(self, name: str) -> int:
        cur = self.conn.execute("INSERT INTO watchlists(name) VALUES(?)", (name.strip(),))
        self.conn.commit()
        return int(cur.lastrowid)

    def rename_watchlist(self, list_id: int, name: str) -> None:
        self.conn.execute("UPDATE watchlists SET name=? WHERE id=?", (name.strip(), list_id))
        self.conn.commit()

    def delete_watchlist(self, list_id: int) -> None:
        self.conn.execute("DELETE FROM watch_items WHERE list_id=?", (list_id,))
        self.conn.execute("DELETE FROM watchlists WHERE id=?", (list_id,))
        self.conn.commit()

    def watch_assets(self, list_id: int) -> list[Asset]:
        rows = self.conn.execute("SELECT a.* FROM assets a JOIN watch_items w ON w.asset_id=a.id WHERE w.list_id=? "
                                 "ORDER BY a.name COLLATE NOCASE", (list_id,)).fetchall()
        return [Asset(r["id"], r["ticker"], r["name"], r["currency"]) for r in rows]

    def watch_add(self, list_id: int, asset_id: int) -> None:
        self.conn.execute("INSERT OR IGNORE INTO watch_items(list_id, asset_id) VALUES(?,?)", (list_id, asset_id))
        self.conn.commit()

    def watch_remove(self, list_id: int, asset_id: int) -> None:
        self.conn.execute("DELETE FROM watch_items WHERE list_id=? AND asset_id=?", (list_id, asset_id))
        self.conn.commit()

    def watched_ids(self) -> set[int]:
        return {r[0] for r in self.conn.execute("SELECT DISTINCT asset_id FROM watch_items").fetchall()}

    # ---- projets de trade (Airbag)
    def airbag_trades(self, envelope_id: Optional[int] = None) -> list[AirbagTrade]:
        """Tous les projets (envelope_id=None), ou ceux d'une enveloppe."""
        if envelope_id is None:
            rows = self.conn.execute("SELECT * FROM airbag_trades ORDER BY id").fetchall()
        else:
            rows = self.conn.execute("SELECT * FROM airbag_trades WHERE envelope_id=? ORDER BY id", (envelope_id,)).fetchall()
        return [AirbagTrade(id=r["id"], created=date.fromisoformat(r["created"]),
                            executed=date.fromisoformat(r["executed"]) if r["executed"] else None,
                            closed=date.fromisoformat(r["closed"]) if r["closed"] else None,
                            **{c: r[c] for c in _AIRBAG_COLS}) for r in rows]

    def add_airbag_trade(self, t: AirbagTrade) -> int:
        cur = self.conn.execute(
            f"INSERT INTO airbag_trades({', '.join(_AIRBAG_COLS)}, created) VALUES({','.join('?' * len(_AIRBAG_COLS))},?)",
            (*[getattr(t, c) for c in _AIRBAG_COLS], (t.created or date.today()).isoformat()))
        self.conn.commit()
        return int(cur.lastrowid)

    def update_airbag_trade(self, t: AirbagTrade) -> None:
        self.conn.execute(f"UPDATE airbag_trades SET {', '.join(c + '=?' for c in _AIRBAG_COLS)} WHERE id=?",
                          (*[getattr(t, c) for c in _AIRBAG_COLS], t.id))
        self.conn.commit()

    def mark_airbag_executed(self, trade_id: int, when: Optional[date] = None) -> None:
        self.conn.execute("UPDATE airbag_trades SET executed=? WHERE id=?", ((when or date.today()).isoformat(), trade_id))
        self.conn.commit()

    def set_airbag_closed(self, trade_id: int, when: Optional[date]) -> None:
        """Clôture un projet (date) ou le rouvre (None)."""
        self.conn.execute("UPDATE airbag_trades SET closed=? WHERE id=?", (when.isoformat() if when else None, trade_id))
        self.conn.commit()

    def delete_airbag_trade(self, trade_id: int) -> None:
        self.conn.execute("DELETE FROM airbag_trades WHERE id=?", (trade_id,))
        self.conn.commit()

    # ---- opérations
    def operations(self, envelope_id: Optional[int] = None) -> list[Operation]:
        if envelope_id is None:
            rows = self.conn.execute("SELECT * FROM operations ORDER BY date, id").fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM operations WHERE envelope_id=? ORDER BY date, id", (envelope_id,)).fetchall()
        return [_op(r) for r in rows]

    def add_operation(self, op: Operation) -> int:
        cur = self.conn.execute(
            "INSERT INTO operations(envelope_id, asset_id, date, kind, quantity, price, fx, fees, amount, note)"
            " VALUES(?,?,?,?,?,?,?,?,?,?)",
            (op.envelope_id, op.asset_id, op.date.isoformat(), op.kind, op.quantity, op.price,
             op.fx, op.fees, op.amount, op.note))
        self.conn.commit()
        return int(cur.lastrowid)

    def update_operation(self, op: Operation) -> None:
        self.conn.execute(
            "UPDATE operations SET envelope_id=?, asset_id=?, date=?, kind=?, quantity=?, price=?, fx=?,"
            " fees=?, amount=?, note=? WHERE id=?",
            (op.envelope_id, op.asset_id, op.date.isoformat(), op.kind, op.quantity, op.price,
             op.fx, op.fees, op.amount, op.note, op.id))
        self.conn.commit()

    def delete_operation(self, op_id: int) -> None:
        self.conn.execute("DELETE FROM operations WHERE id=?", (op_id,))
        self.conn.commit()

    def operation_exists(self, op: Operation) -> bool:
        r = self.conn.execute(
            "SELECT 1 FROM operations WHERE envelope_id=? AND date=? AND kind=? AND IFNULL(asset_id,0)=?"
            " AND abs(quantity-?)<1e-9 AND abs(price-?)<1e-9 AND abs(amount-?)<1e-9 LIMIT 1",
            (op.envelope_id, op.date.isoformat(), op.kind, op.asset_id or 0, op.quantity, op.price, op.amount),
        ).fetchone()
        return r is not None

    # ---- cours
    def save_prices(self, asset_id: int, rows: list[tuple[date, float]], source: str = "yahoo") -> None:
        self.conn.executemany(
            "INSERT OR REPLACE INTO prices(asset_id, date, close, source) VALUES(?,?,?,?)",
            [(asset_id, d.isoformat(), c, source) for d, c in rows])
        self.conn.commit()

    def price_series(self, asset_id: int) -> list[tuple[date, float]]:
        rows = self.conn.execute("SELECT date, close FROM prices WHERE asset_id=? ORDER BY date", (asset_id,)).fetchall()
        return [(date.fromisoformat(r["date"]), r["close"]) for r in rows]

    def first_price_date(self, asset_id: int) -> Optional[date]:
        r = self.conn.execute("SELECT MIN(date) AS d FROM prices WHERE asset_id=?", (asset_id,)).fetchone()
        return date.fromisoformat(r["d"]) if r and r["d"] else None

    def price_on_or_before(self, asset_id: int, day: date) -> Optional[tuple[date, float]]:
        """Dernier cours stocké à la date donnée ou avant, sinon None."""
        r = self.conn.execute("SELECT date, close FROM prices WHERE asset_id=? AND date<=? ORDER BY date DESC LIMIT 1",
                              (asset_id, day.isoformat())).fetchone()
        return (date.fromisoformat(r["date"]), r["close"]) if r else None

    def last_price(self, asset_id: int) -> Optional[tuple[date, float, str]]:
        r = self.conn.execute(
            "SELECT date, close, source FROM prices WHERE asset_id=? ORDER BY date DESC LIMIT 1", (asset_id,)).fetchone()
        return (date.fromisoformat(r["date"]), r["close"], r["source"]) if r else None

    def last_prices(self, asset_id: int, n: int = 2) -> list[tuple[date, float, str]]:
        """Les n derniers cours connus, du plus récent au plus ancien."""
        rows = self.conn.execute(
            "SELECT date, close, source FROM prices WHERE asset_id=? ORDER BY date DESC LIMIT ?", (asset_id, n)).fetchall()
        return [(date.fromisoformat(r["date"]), r["close"], r["source"]) for r in rows]

    # ---- objectif de cours (saisi à la main, dans la devise de cotation)
    def target_price(self, asset_id: int) -> Optional[float]:
        v = self.get_meta(f"target_{asset_id}", "")
        try:
            return float(v) if v else None
        except ValueError:
            return None

    def set_target_price(self, asset_id: int, value: Optional[float]) -> None:
        if value is None or value <= 0:
            self.conn.execute("DELETE FROM meta WHERE key=?", (f"target_{asset_id}",))
            self.conn.commit()
        else:
            self.set_meta(f"target_{asset_id}", repr(float(value)))

    # ---- cours de référence (il y a 5 ans / il y a 1 an) pour les performances
    def ref(self, asset_id: int) -> dict:
        """{"ticker": …, "5y": {"computed","date","close"}, "1y": {…}} (clés absentes = pas encore cherché)."""
        import json
        v = self.get_meta(f"ref_{asset_id}", "")
        try:
            d = json.loads(v) if v else {}
        except ValueError:
            d = {}
        return d if isinstance(d, dict) else {}

    def set_ref(self, asset_id: int, ticker: str, which: str, computed: date,
                ref_date: Optional[date], close: Optional[float]) -> None:
        import json
        d = self.ref(asset_id)
        if d.get("ticker") != ticker:
            d = {"ticker": ticker}
        d[which] = {"computed": computed.isoformat(), "date": ref_date.isoformat() if ref_date else None, "close": close}
        self.set_meta(f"ref_{asset_id}", json.dumps(d))

    # ---- ROCE (rentabilité des capitaux employés) par exercice, d'après les états financiers de Yahoo
    def roce(self, asset_id: int) -> dict:
        """{"ticker", "computed": "AAAA-MM-JJ", "years": [["AAAA-MM-JJ", 0.153], …]} ; {} si jamais cherché."""
        import json
        v = self.get_meta(f"roce_{asset_id}", "")
        try:
            d = json.loads(v) if v else {}
        except ValueError:
            d = {}
        return d if isinstance(d, dict) else {}

    def set_roce(self, asset_id: int, ticker: str, computed: date, years: list[tuple], version: int = 1) -> None:
        import json
        self.set_meta(f"roce_{asset_id}", json.dumps({"ticker": ticker, "computed": computed.isoformat(), "v": version,
                                                      "years": [[y[0].isoformat(), round(y[1], 5), *[None if x is None else round(x) for x in y[2:]]] for y in years]}))

    # ---- classification (répartition) : {"classe": {"Actions": 60.0, …}, "zone": {…}, "secteur": {…}}
    def classification(self, asset_id: int) -> dict[str, dict[str, float]]:
        import json
        v = self.get_meta(f"class_{asset_id}", "")
        try:
            d = json.loads(v) if v else {}
        except ValueError:
            return {}
        out: dict[str, dict[str, float]] = {}
        if isinstance(d, dict):
            for axis, parts in d.items():
                if isinstance(parts, dict):
                    clean = {}
                    for k, x in parts.items():
                        try:
                            if float(x) > 0:
                                clean[str(k)] = float(x)
                        except (TypeError, ValueError):
                            pass
                    if clean:
                        out[str(axis)] = clean
        return out

    def set_classification(self, asset_id: int, data: dict[str, dict[str, float]]) -> None:
        import json
        data = {a: {k: v for k, v in p.items() if v > 0} for a, p in data.items()}
        data = {a: p for a, p in data.items() if p}
        if not data:
            self.conn.execute("DELETE FROM meta WHERE key=?", (f"class_{asset_id}",))
            self.conn.commit()
        else:
            self.set_meta(f"class_{asset_id}", json.dumps(data, ensure_ascii=False))

    # ---- benchmark : cours en EUR
    def save_bench_prices(self, symbol: str, rows: list[tuple[date, float]]) -> None:
        self.conn.executemany("INSERT OR REPLACE INTO bench_prices(symbol, date, close) VALUES(?,?,?)",
                              [(symbol, d.isoformat(), c) for d, c in rows])
        self.conn.commit()

    def bench_series(self, symbol: str) -> list[tuple[date, float]]:
        rows = self.conn.execute("SELECT date, close FROM bench_prices WHERE symbol=? ORDER BY date", (symbol,)).fetchall()
        return [(date.fromisoformat(r["date"]), r["close"]) for r in rows]

    def bench_last_date(self, symbol: str) -> Optional[date]:
        r = self.conn.execute("SELECT max(date) AS d FROM bench_prices WHERE symbol=?", (symbol,)).fetchone()
        return date.fromisoformat(r["d"]) if r and r["d"] else None

    def save_fx(self, currency: str, rows: list[tuple[date, float]]) -> None:
        self.conn.executemany("INSERT OR REPLACE INTO fx(currency, date, rate) VALUES(?,?,?)",
                              [(currency, d.isoformat(), r) for d, r in rows])
        self.conn.commit()

    def fx_series(self, currency: str) -> list[tuple[date, float]]:
        rows = self.conn.execute("SELECT date, rate FROM fx WHERE currency=? ORDER BY date", (currency,)).fetchall()
        return [(date.fromisoformat(r["date"]), r["rate"]) for r in rows]

    # ---- méta
    def get_meta(self, key: str, default: str = "") -> str:
        r = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return r["value"] if r else default

    def meta_items(self, prefix: str) -> list[tuple[str, str]]:
        """[(clé, valeur)] des réglages dont la clé commence par `prefix`."""
        rows = self.conn.execute("SELECT key, value FROM meta WHERE key LIKE ? ESCAPE '\\'", (prefix.replace("_", "\\_") + "%",)).fetchall()
        return [(r["key"], r["value"]) for r in rows]

    def set_meta(self, key: str, value: str) -> None:
        self.conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?,?)", (key, value))
        self.conn.commit()
