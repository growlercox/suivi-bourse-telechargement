"""Classement automatique des actifs (classe, zone, secteur) : Yahoo Finance d'abord, puis IA (Gemini) pour le reste.

Tout est proposé à l'utilisateur, qui valide avant l'enregistrement. Les fournisseurs (Yahoo, IA) sont injectables pour les tests.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Callable, Optional

from .alloc import AXES
from .db import Asset, Database

DEFAULT_MODEL = "gemini-flash-latest"
GROQ_MODEL = "llama-3.3-70b-versatile"
CHUNK = 15      # actifs par requête IA
AXIS_KEYS = [k for k, _t, _p in AXES]
VOCAB = {k: presets for k, _t, presets in AXES}

# secteurs Yahoo -> libellés de l'application
SECTORS = {
    "technology": "Technologie", "healthcare": "Santé", "financial services": "Finance", "financial_services": "Finance",
    "industrials": "Industrie", "consumer cyclical": "Consommation", "consumer_cyclical": "Consommation",
    "consumer defensive": "Consommation", "consumer_defensive": "Consommation", "energy": "Énergie",
    "basic materials": "Matériaux", "basic_materials": "Matériaux", "utilities": "Services publics",
    "real estate": "Immobilier", "realestate": "Immobilier", "communication services": "Télécommunications",
    "communication_services": "Télécommunications",
}
_EUROPE = {"netherlands", "germany", "belgium", "spain", "italy", "portugal", "ireland", "luxembourg",
           "finland", "austria", "united kingdom", "switzerland", "sweden", "norway", "denmark", "greece", "poland"}
_ASIA = {"hong kong", "australia", "singapore", "south korea", "taiwan", "new zealand"}
_EMERGING = {"china", "india", "brazil", "mexico", "south africa", "indonesia", "thailand", "turkey", "vietnam", "chile"}


class AutoClassError(Exception):
    pass


@dataclass
class Proposal:
    asset_id: int
    name: str
    data: dict[str, dict[str, float]] = field(default_factory=dict)      # axe -> {libellé: %}
    source: dict[str, str] = field(default_factory=dict)                  # axe -> « Yahoo » / « IA »


# ------------------------------------------------------------------ nettoyage
def clean_parts(parts, axis: str) -> dict[str, float]:
    """Accepte {libellé: %}, rapporte à 100 % maximum, harmonise la casse avec les libellés proposés."""
    if not isinstance(parts, dict):
        return {}
    known = {p.lower(): p for p in VOCAB.get(axis, [])}
    out: dict[str, float] = {}
    for k, v in parts.items():
        try:
            v = float(v)
        except (TypeError, ValueError):
            continue
        k = str(k).strip()
        if v <= 0 or not k:
            continue
        k = known.get(k.lower(), k)
        out[k] = out.get(k, 0.0) + v
    tot = sum(out.values())
    if tot <= 0:
        return {}
    if tot > 100.0 + 1e-6:
        out = {k: v / tot * 100.0 for k, v in out.items()}
    return {k: round(v, 1) for k, v in out.items() if round(v, 1) > 0}


def missing_axes(classif: dict[str, dict[str, float]]) -> list[str]:
    return [k for k in AXIS_KEYS if not classif.get(k)]


# ------------------------------------------------------------------ Yahoo
def yahoo_info(ticker: str) -> dict:
    """Infos Yahoo utiles : type, secteur, pays, et pour un fonds : secteurs et classes d'actifs."""
    import yfinance as yf

    t = yf.Ticker(ticker)
    info = {}
    try:
        info = t.info or {}
    except Exception:  # noqa: BLE001
        info = {}
    out = {"quoteType": info.get("quoteType"), "sector": info.get("sector"), "country": info.get("country")}
    if str(out["quoteType"]).upper() in ("ETF", "MUTUALFUND"):
        try:
            fd = t.funds_data
            sw = getattr(fd, "sector_weightings", None)
            if sw:
                out["sector_weights"] = dict(sw)
            ac = getattr(fd, "asset_classes", None)
            if ac:
                out["asset_classes"] = dict(ac)
        except Exception:  # noqa: BLE001
            pass
    return out


def _zone_of(country: Optional[str]) -> Optional[str]:
    c = (country or "").strip().lower()
    if not c:
        return None
    if c == "france":
        return "France"
    if c in ("united states", "usa"):
        return "États-Unis"
    if c == "canada":
        return "Amérique du Nord"
    if c == "japan":
        return "Japon"
    if c in _EUROPE:
        return "Europe"
    if c in _ASIA:
        return "Asie-Pacifique"
    if c in _EMERGING:
        return "Pays émergents"
    return "Autre"


def from_yahoo(info: dict) -> dict[str, dict[str, float]]:
    """Convertit les infos Yahoo en classification (axes éventuellement manquants)."""
    out: dict[str, dict[str, float]] = {}
    qt = str(info.get("quoteType") or "").upper()
    if qt == "EQUITY":
        out["classe"] = {"Actions": 100.0}
        sec = SECTORS.get(str(info.get("sector") or "").strip().lower())
        if sec:
            out["secteur"] = {sec: 100.0}
        zone = _zone_of(info.get("country"))
        if zone:
            out["zone"] = {zone: 100.0}
    elif qt in ("ETF", "MUTUALFUND"):
        ac = info.get("asset_classes") or {}
        classes: dict[str, float] = {}
        for k, lab in (("stockPosition", "Actions"), ("bondPosition", "Obligations"), ("cashPosition", "Liquidités"),
                       ("otherPosition", "Autre"), ("preferredPosition", "Autre"), ("convertiblePosition", "Autre")):
            v = ac.get(k)
            if isinstance(v, (int, float)) and v > 0:
                classes[lab] = classes.get(lab, 0.0) + v * 100.0
        if classes:
            out["classe"] = classes
        sw = info.get("sector_weights") or {}
        secs: dict[str, float] = {}
        for k, v in sw.items():
            lab = SECTORS.get(str(k).strip().lower())
            if lab and isinstance(v, (int, float)) and v > 0:
                secs[lab] = secs.get(lab, 0.0) + v * 100.0
        if secs:
            out["secteur"] = secs
    return {a: clean_parts(p, a) for a, p in out.items() if clean_parts(p, a)}


# ------------------------------------------------------------------ IA (Gemini)
def _who(url: str) -> str:
    return "Groq" if "groq" in url.lower() else "Gemini"


def _post_json(url: str, headers: dict, body: dict, timeout: float = 60.0) -> dict:
    req = urllib.request.Request(url, data=json.dumps(body).encode("utf-8"), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = json.loads(e.read().decode("utf-8")).get("error", {}).get("message", "")
        except Exception:  # noqa: BLE001
            pass
        raise AutoClassError(f"{_who(url)} a répondu {e.code}. {detail}".strip()) from e
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise AutoClassError(f"Connexion à {_who(url)} impossible : {e}") from e


def build_prompt(items: list[dict], wrap: bool = False) -> str:
    vocab = "\n".join(f"- {k} : {', '.join(v)}" for k, v in VOCAB.items())
    lines = "\n".join(f"{i['id']} | {i['name']} | {i.get('ticker') or '-'}" for i in items)
    return (
        "Tu es un analyste financier. Pour chaque actif ci-dessous (id | nom | ticker Yahoo), donne sa répartition sur trois axes : "
        "classe (classe d'actifs), zone (zone géographique) et secteur (secteur économique). "
        "Chaque axe est un objet {libellé: pourcentage} dont le total fait 100. Pour une action, un seul libellé à 100. "
        "Pour un fonds ou un ETF, estime sa composition réelle (un ETF mixte 60/40 donne Actions 60 et Obligations 40 ; "
        "un fonds diversifié sur plusieurs secteurs donne plusieurs secteurs). "
        "Pour un fonds en euros, la classe est « Fonds en euros ». Pour un ETC or, la classe est « Matières premières / or ». "
        "Utilise de préférence ces libellés, en français :\n" + vocab + "\n"
        "Si tu n'es pas sûr d'un axe, laisse-le vide ({}) plutôt que d'inventer.\n"
        "Réponds uniquement par "
        + ("un objet JSON {\"actifs\": [{\"id\": <id>, \"classe\": {...}, \"zone\": {...}, \"secteur\": {...}}]}"
           if wrap else "un tableau JSON [{\"id\": <id>, \"classe\": {...}, \"zone\": {...}, \"secteur\": {...}}]")
        + "\n\nActifs :\n" + lines)


def parse_ai_response(text: str) -> dict[int, dict[str, dict[str, float]]]:
    t = (text or "").strip()
    if t.startswith("```"):
        t = t.strip("`")
        t = t[t.find("["):] if "[" in t else t
    try:
        data = json.loads(t)
    except ValueError as e:
        raise AutoClassError("La réponse de l'IA n'est pas lisible.") from e
    if isinstance(data, dict):
        data = data.get("actifs") or data.get("assets") or list(data.values())
    out: dict[int, dict[str, dict[str, float]]] = {}
    for row in data if isinstance(data, list) else []:
        if not isinstance(row, dict):
            continue
        try:
            aid = int(row.get("id"))
        except (TypeError, ValueError):
            continue
        parts = {a: clean_parts(row.get(a), a) for a in AXIS_KEYS}
        out[aid] = {a: p for a, p in parts.items() if p}
    return out


def gemini_classify(items: list[dict], key: str, model: str = DEFAULT_MODEL,
                    post: Callable[[str, dict, dict], dict] = _post_json) -> dict[int, dict[str, dict[str, float]]]:
    """Interroge Gemini (seuls les noms et tickers sont envoyés). Retourne {id actif: classification}."""
    if not items:
        return {}
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model.strip() or DEFAULT_MODEL}:generateContent"
    body = {"contents": [{"parts": [{"text": build_prompt(items)}]}],
            "generationConfig": {"temperature": 0, "responseMimeType": "application/json"}}
    resp = post(url, {"Content-Type": "application/json", "x-goog-api-key": key.strip()}, body)
    try:
        text = resp["candidates"][0]["content"]["parts"][0]["text"]
    except (KeyError, IndexError, TypeError) as e:
        raise AutoClassError("Réponse inattendue de Gemini (vide ou bloquée).") from e
    return parse_ai_response(text)


def groq_classify(items: list[dict], key: str, model: str = GROQ_MODEL,
                  post: Callable[[str, dict, dict], dict] = _post_json) -> dict[int, dict[str, dict[str, float]]]:
    """Même chose avec Groq (API compatible OpenAI)."""
    if not items:
        return {}
    body = {"model": model.strip() or GROQ_MODEL, "temperature": 0, "response_format": {"type": "json_object"},
            "messages": [{"role": "user", "content": build_prompt(items, wrap=True)}]}
    resp = post("https://api.groq.com/openai/v1/chat/completions",
                {"Content-Type": "application/json", "Authorization": f"Bearer {key.strip()}"}, body)
    try:
        text = resp["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as e:
        raise AutoClassError("Réponse inattendue de Groq (vide ou bloquée).") from e
    return parse_ai_response(text)


# fournisseur -> (nom affiché, fonction, modèle par défaut)
PROVIDERS = {"gemini": ("Gemini (Google)", gemini_classify, DEFAULT_MODEL), "groq": ("Groq", groq_classify, GROQ_MODEL)}


# ------------------------------------------------------------------ orchestration
def _steps(chain, key: str, model: str, ai: Callable) -> list[tuple[str, Callable, str, str]]:
    """Liste ordonnée des IA à interroger : (nom, fonction, clé, modèle)."""
    if chain is not None:
        return [c for c in chain if c[2].strip()]
    return [("IA", ai, key, model)] if key.strip() else []


def propose(db: Database, assets: list[Asset], key: str = "", model: str = DEFAULT_MODEL,
            yahoo: Callable[[str], dict] = yahoo_info, ai: Callable = gemini_classify,
            progress: Callable[[str], None] = lambda s: None, chain=None) -> tuple[list[Proposal], list[str]]:
    """Propose une classification pour les axes manquants de chaque actif. Retourne (propositions, avertissements)."""
    notes: list[str] = []
    props: dict[int, Proposal] = {}
    for n, a in enumerate(assets, 1):
        current = db.classification(a.id)
        need = missing_axes(current)
        if not need:
            continue
        p = Proposal(a.id, a.name)
        props[a.id] = p
        if a.ticker:
            progress(f"Yahoo {n}/{len(assets)} : {a.ticker}")
            try:
                got = from_yahoo(yahoo(a.ticker))
            except Exception as e:  # noqa: BLE001
                notes.append(f"{a.name} : Yahoo n'a pas répondu ({e}).")
                got = {}
            for ax in need:
                if got.get(ax):
                    p.data[ax] = got[ax]
                    p.source[ax] = "Yahoo"
    steps = _steps(chain, key, model, ai)
    for name, fn, k, m in steps:
        todo = [a for a in assets if a.id in props and any(ax not in props[a.id].data for ax in missing_axes(db.classification(a.id)))]
        if not todo:
            break
        label = "IA" if len(steps) == 1 else f"IA {name}"
        progress(f"{label} : {len(todo)} actif(s)…")
        got: dict = {}
        for i in range(0, len(todo), CHUNK):
            try:
                got.update(fn([{"id": a.id, "name": a.name, "ticker": a.ticker} for a in todo[i:i + CHUNK]], k, m))
            except AutoClassError as e:
                notes.append(str(e) + (" Essai avec l'IA suivante." if name != steps[-1][0] else ""))
                break
        for a in todo:
            for ax in missing_axes(db.classification(a.id)):
                if ax not in props[a.id].data and got.get(a.id, {}).get(ax):
                    props[a.id].data[ax] = got[a.id][ax]
                    props[a.id].source[ax] = label
    todo = [a for a in assets if a.id in props and any(ax not in props[a.id].data for ax in missing_axes(db.classification(a.id)))]
    if todo and not steps:
        notes.append(f"{len(todo)} actif(s) sans réponse de Yahoo : ajoute une clé IA (Outils › Réglages IA) pour les compléter.")
    return [p for p in props.values() if p.data], notes


def ai_config(db: Database) -> tuple[str, str, str]:
    """(fournisseur, clé, modèle) réglés dans Outils › Réglages IA."""
    prov = db.get_meta("ai_provider", "gemini")
    if prov not in PROVIDERS:
        prov = "gemini"
    return prov, db.get_meta(f"{prov}_key", ""), db.get_meta(f"{prov}_model", "") or PROVIDERS[prov][2]


ORDERS = [("gemini", "Gemini seulement"), ("groq", "Groq seulement"), ("gemini,groq", "Gemini, puis Groq si Gemini ne donne rien"),
          ("groq,gemini", "Groq, puis Gemini si Groq ne donne rien"), ("none", "Aucune IA (Yahoo seulement)")]


def ai_chain(db: Database, override: Optional[Callable] = None) -> list[tuple[str, Callable, str, str]]:
    """IA à interroger après Yahoo, dans l'ordre réglé dans Outils › Réglages IA (seules celles qui ont une clé)."""
    order = db.get_meta("ai_order", "")
    if not order:
        prov = db.get_meta("ai_provider", "gemini")
        order = prov if prov in PROVIDERS else "gemini"
    out = []
    for prov in [x for x in order.split(",") if x in PROVIDERS]:
        key = db.get_meta(f"{prov}_key", "")
        if key.strip():
            name, fn, default_model = PROVIDERS[prov]
            out.append((name.split(" ")[0], override or fn, key, db.get_meta(f"{prov}_model", "") or default_model))
    return out


def propose_one(ticker: str, name: str, current: Optional[dict] = None, key: str = "", model: str = DEFAULT_MODEL,
                yahoo: Callable[[str], dict] = yahoo_info, ai: Callable = gemini_classify, chain=None) -> tuple[dict, dict, list[str]]:
    """Proposition pour UN actif pas encore enregistré. Retourne (classification, sources par axe, avertissements)."""
    current = current or {}
    data: dict[str, dict[str, float]] = {}
    source: dict[str, str] = {}
    notes: list[str] = []
    need = missing_axes(current)
    if ticker:
        try:
            got = from_yahoo(yahoo(ticker))
        except Exception as e:  # noqa: BLE001
            got = {}
            notes.append(f"Yahoo n'a pas répondu ({e}).")
        for ax in need:
            if got.get(ax):
                data[ax], source[ax] = got[ax], "Yahoo"
    steps = _steps(chain, key, model, ai)
    for sname, fn, k, m in steps:
        if all(ax in data for ax in need):
            break
        try:
            got = fn([{"id": 0, "name": name, "ticker": ticker}], k, m).get(0, {})
        except AutoClassError as e:
            got = {}
            notes.append(str(e) + (" Essai avec l'IA suivante." if sname != steps[-1][0] else ""))
        label = "IA" if len(steps) == 1 else f"IA {sname}"
        for ax in need:
            if ax not in data and got.get(ax):
                data[ax], source[ax] = got[ax], label
    if any(ax not in data for ax in need) and not steps:
        notes.append("Certains critères restent vides : ajoute une clé IA (Outils › Réglages IA) pour les compléter.")
    return data, source, notes
