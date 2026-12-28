"""Prix du courant proposés par défaut (ct/kWh). L'utilisateur peut toujours les remplacer par les siens."""

from http_cache import ApiError, get_json

LINDAS = "https://lindas.admin.ch/query"
IDENTIFY = "https://api3.geo.admin.ch/rest/services/api/MapServer/identify"
YEAR = 2026
BUY_DEFAULT = 28.0  # remplacé par le tarif de la commune dès que l'ElCom répond
# Prix de marché de référence du photovoltaïque publiés par l'OFEN, quatre derniers trimestres connus au 28.12.2026
# (T4 2025, puis T1 à T3 2026). C'est ce que le distributeur doit payer à défaut d'accord.
QUARTERS = {1: 10.27, 2: 3.90, 3: 8.54, 4: 10.25}
MINIMUM, MINIMUM_KW = 6.0, 30  # rétribution minimale sous 30 kW ; supposée appliquée trimestre par trimestre


def national_sell(sold: dict[int, float], kwp: float) -> float:
    """Prix moyen du surplus selon la règle nationale, pondéré par les kWh vendus à chaque trimestre."""
    floor = MINIMUM if kwp < MINIMUM_KW else 0
    total = sum(sold.values())
    price = {q: max(p, floor) for q, p in QUARTERS.items()}
    return sum(price[q] * sold.get(q, 0) for q in price) / total if total else sum(price.values()) / 4


def commune(lat: float, lon: float) -> tuple[int, str]:
    """Numéro OFS et nom de la commune (swisstopo)."""
    d = 0.01
    data = get_json(IDENTIFY, {"geometry": f"{lon:.5f},{lat:.5f}", "geometryType": "esriGeometryPoint", "sr": 4326, "tolerance": 0,
                               "layers": "all:ch.swisstopo.swissboundaries3d-gemeinde-flaeche.fill", "returnGeometry": "false",
                               "imageDisplay": "100,100,96", "mapExtent": f"{lon - d},{lat - d},{lon + d},{lat + d}"},
                    source="swisstopo", cooldown=300)
    found = [r["attributes"] for r in data["results"] if r["attributes"].get("is_current_jahr", True)]
    if not found:
        raise ApiError("swisstopo", "commune")
    return int(found[0]["gde_nr"]), found[0]["gemname"]


def commune_buy(ofs: int, year: int = YEAR) -> float:
    """Tarif total du ménage type H4, produit standard (ElCom), en ct/kWh. Moyenne si la commune a plusieurs distributeurs."""
    query = f"""PREFIX d: <https://energy.ld.admin.ch/elcom/electricityprice/dimension/>
SELECT (AVG(?t) AS ?total) WHERE {{
 ?o d:municipality <https://ld.admin.ch/municipality/{ofs}> ; d:period "{year}"^^<http://www.w3.org/2001/XMLSchema#gYear> ;
    d:category <https://energy.ld.admin.ch/elcom/electricityprice/category/H4> ;
    d:product <https://energy.ld.admin.ch/elcom/electricityprice/product/standard> ; d:total ?t . }}"""
    data = get_json(LINDAS, {"query": query}, source="ElCom", cooldown=300,
                    accept="application/sparql-results+json")
    try:
        return round(float(data["results"]["bindings"][0]["total"]["value"]), 1)
    except (KeyError, IndexError, ValueError) as e:
        raise ApiError("ElCom", "format") from e
