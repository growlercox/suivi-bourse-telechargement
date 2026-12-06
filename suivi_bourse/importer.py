"""Import CSV d'historiques d'opérations (formats variables selon les courtiers)."""
from __future__ import annotations

import csv
import io
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Optional

FIELDS = {
    "date": "Date",
    "kind": "Type d'opération",
    "label": "Actif (nom, ISIN ou ticker)",
    "ticker": "Ticker Yahoo (facultatif)",
    "quantity": "Quantité",
    "price": "Prix unitaire",
    "fees": "Frais",
    "amount": "Montant total",
    "currency": "Devise",
    "fx": "Taux de change (1 devise = … €, facultatif)",
}

_HINTS = {
    "date": ["date", "jour", "dateop", "datevaleur"],
    "kind": ["type", "operation", "sens", "nature", "libelleoperation", "transaction"],
    "ticker": ["ticker", "symbole", "symbol"],
    "label": ["produit", "valeur", "libelle", "designation", "actif", "isin", "ticker", "titre", "instrument", "nom", "support"],
    "quantity": ["quantite", "qte", "nombre", "quantity", "parts", "volume"],
    "price": ["prix", "cours", "price", "pu", "valeurliquidative", "vl"],
    "fees": ["frais", "commission", "fee", "courtage"],
    "amount": ["montant", "total", "amount", "net", "brut", "valorisation"],
    "currency": ["devise", "currency", "monnaie"],
    "fx": ["tauxdechange", "taux", "change", "fx"],
}

_KIND_WORDS = [
    ("dividende", ["dividende", "dividend", "coupon", "distribution", "revenu"]),
    ("versement", ["versement", "depot", "apport", "virement recu", "deposit", "cotisation", "alimentation"]),
    ("retrait", ["retrait", "rachat partiel", "withdraw", "virement emis", "remboursement"]),
    ("frais", ["frais", "fee", "droits de garde", "taxe", "tax", "prelevement"]),
    ("vente", ["vente", "vendu", "sell", "cession", "sold", "arbitrage sortie", "ordre de vente"]),
    ("achat", ["achat", "acheteur", "acquisition", "buy", "bought", "souscription", "ordre d'achat", "arbitrage entree"]),
]


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9' ]", "", s).strip()


def read_csv(path: str | Path) -> tuple[list[str], list[list[str]]]:
    raw = Path(path).read_bytes()
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=";,\t|")
    except csv.Error:
        dialect = csv.excel
        dialect.delimiter = ";" if sample.count(";") >= sample.count(",") else ","
    rows = [r for r in csv.reader(io.StringIO(text), dialect) if any(c.strip() for c in r)]
    if not rows:
        return [], []
    return [h.strip() for h in rows[0]], rows[1:]


def guess_mapping(headers: list[str]) -> dict[str, Optional[int]]:
    mapping: dict[str, Optional[int]] = {k: None for k in FIELDS}
    used: set[int] = set()
    normed = [_norm(h).replace(" ", "") for h in headers]
    for key, hints in _HINTS.items():
        best = None
        for hint in hints:                       # l'ordre des indices = priorité
            for i, h in enumerate(normed):
                if i not in used and (h == hint or (len(hint) > 3 and hint in h)):
                    best = i
                    break
            if best is not None:
                break
        if best is not None:
            mapping[key] = best
            used.add(best)
    if mapping["label"] is None and mapping["ticker"] is not None:     # fichier avec seulement une colonne « Ticker »
        mapping["label"] = mapping["ticker"]
    return mapping


def parse_number(s: str) -> Optional[float]:
    s = (s or "").strip().replace(" ", "").replace(" ", "")
    s = re.sub(r"[^\d,.\-+eE]", "", s)
    if not s or s in "-+":
        return None
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


_DATE_FORMATS = ["%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%d/%m/%y", "%d.%m.%Y", "%Y/%m/%d", "%m/%d/%Y"]


def parse_date(s: str) -> Optional[date]:
    s = (s or "").strip()
    if not s:
        return None
    s = s.split(" ")[0].split("T")[0]
    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def guess_kind(text: str, amount_sign: Optional[float] = None) -> Optional[str]:
    t = _norm(text)
    for kind, words in _KIND_WORDS:
        for w in words:
            if w in t:
                return kind
    return None


@dataclass
class ParsedOp:
    line: int
    date: date
    kind: str
    label: str
    quantity: float = 0.0
    price: float = 0.0
    fees: float = 0.0
    amount: float = 0.0
    currency: str = ""
    ticker: str = ""
    fx: float = 0.0             # taux de change à la date de l'opération (0 = non fourni)


@dataclass
class ParseResult:
    ops: list[ParsedOp] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    unknown_kinds: dict[str, int] = field(default_factory=dict)


def parse_rows(rows: list[list[str]], mapping: dict[str, Optional[int]],
               kind_map: Optional[dict[str, str]] = None) -> ParseResult:
    """Convertit les lignes en opérations. kind_map : texte brut -> type (choisi par l'utilisateur)."""
    kind_map = kind_map or {}
    res = ParseResult()

    def cell(row: list[str], key: str) -> str:
        i = mapping.get(key)
        return row[i].strip() if i is not None and i < len(row) else ""

    for n, row in enumerate(rows, start=2):
        d = parse_date(cell(row, "date"))
        if d is None:
            res.errors.append(f"Ligne {n} : date illisible « {cell(row, 'date')} »")
            continue
        raw_kind = cell(row, "kind")
        kind = kind_map.get(raw_kind) or guess_kind(raw_kind)
        qty = parse_number(cell(row, "quantity")) or 0.0
        price = parse_number(cell(row, "price")) or 0.0
        amount = parse_number(cell(row, "amount")) or 0.0
        fees = abs(parse_number(cell(row, "fees")) or 0.0)
        if kind is None and mapping.get("kind") is None:
            kind = "achat" if qty > 0 else None
        if kind is None:
            res.unknown_kinds[raw_kind] = res.unknown_kinds.get(raw_kind, 0) + 1
            continue
        if kind in ("achat", "vente"):
            qty = abs(qty)
            if price <= 0 and qty > 0 and amount:
                price = abs(amount) / qty
            if qty <= 0:
                res.errors.append(f"Ligne {n} : quantité manquante")
                continue
        else:
            amount = abs(amount)
        res.ops.append(ParsedOp(n, d, kind, cell(row, "label"), qty, price, fees, amount, cell(row, "currency").upper(),
                            cell(row, "ticker").upper(), parse_number(cell(row, "fx")) or 0.0))
    return res
