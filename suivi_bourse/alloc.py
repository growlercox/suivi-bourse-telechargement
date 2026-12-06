"""Répartition du patrimoine par classe d'actifs, zone géographique et secteur (classification saisie à la main)."""
from __future__ import annotations

from typing import Iterable, Optional

from .db import Database

UNCLASSIFIED = "Non classé"
CASH = "Liquidités"

# (clé, titre, valeurs proposées) — l'utilisateur peut toujours saisir une autre valeur
AXES = [
    ("classe", "Classe d'actifs", ["Actions", "Obligations", "Liquidités", "Immobilier", "Matières premières / or",
                                   "Crypto", "Fonds en euros", "Autre"]),
    ("zone", "Zone géographique", ["Monde", "Europe", "France", "États-Unis", "Amérique du Nord", "Asie-Pacifique", "Japon",
                                    "Pays émergents", "Autre"]),
    ("secteur", "Secteur", ["Technologie", "Santé", "Finance", "Industrie", "Consommation", "Énergie", "Matériaux",
                            "Services publics", "Immobilier", "Télécommunications", "Diversifié", "Autre"]),
]
AXIS_TITLES = {k: t for k, t, _ in AXES}


def normalize(parts: dict[str, float]) -> tuple[dict[str, float], float]:
    """Parts en fractions de 1. Retourne (parts, reste non classé). Au-delà de 100 %, on ramène à 100 %."""
    clean = {k: v for k, v in parts.items() if v and v > 0}
    tot = sum(clean.values())
    if tot <= 0:
        return {}, 1.0
    if tot > 100.0 + 1e-6:
        return {k: v / tot for k, v in clean.items()}, 0.0
    return {k: v / 100.0 for k, v in clean.items()}, max(0.0, 1.0 - tot / 100.0)


def breakdown(items: Iterable[tuple[int, float]], classif: dict[int, dict[str, dict[str, float]]], axis: str,
              cash: float = 0.0) -> list[tuple[str, float]]:
    """Valeur par catégorie sur un axe. `items` = (id de l'actif, valeur en EUR).
    Les espèces ne comptent que dans l'axe « classe » (rubrique Liquidités)."""
    acc: dict[str, float] = {}

    def add(k: str, v: float) -> None:
        acc[k] = acc.get(k, 0.0) + v

    for asset_id, value in items:
        if value <= 0:
            continue
        parts, rest = normalize(classif.get(asset_id, {}).get(axis, {}))
        for k, f in parts.items():
            add(k, value * f)
        if rest > 1e-9:
            add(UNCLASSIFIED, value * rest)
    if axis == "classe" and cash > 0.005:
        add(CASH, cash)
    out = sorted(((k, v) for k, v in acc.items() if v > 0.005 and k != UNCLASSIFIED), key=lambda kv: -kv[1])
    if acc.get(UNCLASSIFIED, 0) > 0.005:
        out.append((UNCLASSIFIED, acc[UNCLASSIFIED]))
    return out


FONDS_EURO = "Fonds en euros"


def liquid_split(items: Iterable[tuple[int, float]], classif: dict[int, dict[str, dict[str, float]]]) -> tuple[float, float, int]:
    """(fonds en euros, autres actifs classés « Liquidités », nombre d'actifs sans classe) pour des (id d'actif, valeur).

    Un actif réparti sur plusieurs classes (60 % Actions / 40 % Fonds en euros) ne compte que pour sa part."""
    fonds = autres = 0.0
    unclassified = 0
    for asset_id, value in items:
        if value <= 0:
            continue
        parts, rest = normalize(classif.get(asset_id, {}).get("classe", {}))
        fonds += value * parts.get(FONDS_EURO, 0.0)
        autres += value * parts.get(CASH, 0.0)
        if rest > 1e-9:
            unclassified += 1
    return fonds, autres, unclassified


def describe(parts: Optional[dict[str, float]]) -> str:
    """Texte court : « Actions 60 % · Obligations 40 % »."""
    if not parts:
        return "—"
    return " · ".join(f"{k} {v:g} %".replace(".", ",") for k, v in sorted(parts.items(), key=lambda kv: -kv[1]))


def short(parts: Optional[dict[str, float]]) -> str:
    """Un seul libellé : son nom ; plusieurs : « Industrie 30 % · Technologie 25 % … » ; aucun : « — »."""
    if parts and len(parts) == 1:
        return next(iter(parts))
    return describe(parts)


def load_all(db: Database, asset_ids: Iterable[int]) -> dict[int, dict[str, dict[str, float]]]:
    return {a: db.classification(a) for a in asset_ids}
