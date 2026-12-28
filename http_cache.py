"""Requêtes HTTP JSON avec cache disque (dossier cache/, ignoré par git).

Les données utilisées sont historiques (cadastre solaire, météo passée) : une fois
téléchargées, elles ne changent pas, donc le cache n'expire pas.
"""
import hashlib
import json
import time
from pathlib import Path

import requests

CACHE_DIR = Path(__file__).parent / "cache"
TIMEOUT = 60
_down: dict[str, tuple[float, str]] = {}  # source en panne -> (fin de la pause, détail)


class ApiError(RuntimeError):
    """Une API externe est indisponible ou a refusé la requête."""

    def __init__(self, source: str, detail: str):
        super().__init__(f"{source}: {detail}")
        self.source, self.detail = source, detail


def fetch(url: str, params: dict | None = None, source: str = "API", cooldown: float = 0,
          accept: str = "*/*") -> requests.Response:
    """Requête sans cache. cooldown : après une panne, durée (s) pendant laquelle on échoue tout de suite
    au lieu de réessayer."""
    until, detail = _down.get(source, (0, ""))
    if time.monotonic() < until:
        raise ApiError(source, detail)
    try:
        r = requests.get(url, params=params, timeout=TIMEOUT, headers={"Accept": accept})
    except requests.RequestException as e:
        raise _outage(source, type(e).__name__, cooldown) from e
    if not r.ok:
        try:
            detail = r.json().get("message") or r.json().get("reason") or r.text[:200]
        except ValueError:
            detail = r.text[:200]
        detail = f"{r.status_code} {detail}"
        raise _outage(source, detail, cooldown) if r.status_code >= 500 else ApiError(source, detail)
    return r


def _outage(source: str, detail: str, cooldown: float) -> ApiError:
    if cooldown:
        _down[source] = (time.monotonic() + cooldown, detail)
    return ApiError(source, detail)


def get_json(url: str, params: dict | None = None, source: str = "API", cooldown: float = 0,
             shrink=None, accept: str = "*/*") -> dict | list:
    """JSON avec cache disque. shrink : réduit la réponse avant de la mettre en cache."""
    key = hashlib.sha1(json.dumps([url, sorted((params or {}).items())], default=str).encode()).hexdigest()
    path = CACHE_DIR / f"{key}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    r = fetch(url, params, source, cooldown, accept)
    try:
        data = r.json()
    except ValueError as e:  # page de maintenance servie avec un code 200 (vu sur PVGIS)
        raise _outage(source, "maintenance", cooldown) from e
    if shrink:
        data = shrink(data)
    CACHE_DIR.mkdir(exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")
    return data
