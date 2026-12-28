"""Consommation d'un foyer, minute par minute, sur une année réelle.

La facture annuelle sert de cadre : les appareils décrits en sont déduits, et le reste (veille, frigo, lumière,
écrans...) est réparti selon la présence. Seuls les gros consommateurs déclarés « en plus » s'ajoutent au total.
"""
import numpy as np
import pandas as pd

# Forme d'un cycle : (part de la durée, puissance relative). Hypothèses : seuls kWh et durée sont réglés.
SHAPES = {
    "constant": [(1, 1)],
    "heat_start": [(0.08, 0.05), (0.2, 1), (0.6, 0.08), (0.12, 0.25)],  # lave-linge : chauffe, lavage, essorage
    "heat_twice": [(0.1, 0.03), (0.15, 1), (0.35, 0.05), (0.15, 1), (0.25, 0.02)],  # lave-vaisselle
    "pulsed": [(0.25, 1)] + [(0.05, 0), (0.075, 1)] * 6,  # plaque ou four : chauffe puis thermostat
}
# Logements types de l'ElCom (Wegleitung zur Tarifdeklaration 2027, H1, H2, H4, H5, H7)
DWELLINGS = {
    "h1": {"annual": 1600, "boiler": False, "hp": False},
    "h2": {"annual": 2500, "boiler": False, "hp": False},
    "h4": {"annual": 4500, "boiler": False, "hp": False},
    "h5": {"annual": 7500, "boiler": True, "hp": False},
    "h7": {"annual": 13000, "boiler": True, "hp": True},
}
SEASONS = {"all": range(1, 13), "summer": range(5, 10), "winter": (10, 11, 12, 1, 2, 3, 4)}  # mois d'utilisation d'un appareil
HEATING_LIMIT = 15  # °C : au-dessus, la pompe à chaleur ne chauffe pas la maison
# Poids du reste de la consommation. Calé pour que le ménage H4 par défaut, toujours présent, retrouve la répartition
# horaire de l'ElCom (à moins de 20 % près par tranche, voir tests/test_load.py).
# Le soir ne pèse pas plus : la cuisson et les machines de la liste d'appareils l'expliquent déjà.
STANDBY, AWAKE, EVENING = 1.0, 1.7, 1.0


class Calendar:
    """Repère les minutes d'une année suisse (changements d'heure compris)."""

    def __init__(self, hours: pd.DatetimeIndex):
        self.hours = hours
        self.n = len(hours) * 60
        day = hours.dayofyear.to_numpy() - 1
        self.days = int(day.max()) + 1
        self.pos = np.full((self.days, 24), -1)  # position de la minute 0 de chaque heure ; -1 si elle n'existe pas
        self.pos[day[::-1], hours.hour.to_numpy()[::-1]] = np.arange(len(hours))[::-1] * 60  # garde la 1re en octobre
        self.month = hours.month.to_numpy()[np.searchsorted(day, np.arange(self.days))]
        self.weekday = np.array([(hours[0].dayofweek + d) % 7 for d in range(self.days)])
        self.minute_day = np.repeat(day, 60)
        self.minute_hour = np.repeat(hours.hour.to_numpy(), 60) + np.tile(np.arange(60) / 60, len(hours))

    def at(self, day: int, hour: float) -> int:
        h = int(hour)
        p = self.pos[day, h]
        return -1 if p < 0 else int(p + round((hour - h) * 60))


def cycle(shape: str, kwh: float, minutes: float) -> np.ndarray:
    """Puissance (kW) de chaque minute d'un cycle ; la somme vaut kwh."""
    minutes = max(1, round(minutes))
    parts = SHAPES[shape]
    ends = np.cumsum([p for p, _ in parts]) / sum(p for p, _ in parts)
    which = np.searchsorted(ends, (np.arange(minutes) + 0.5) / minutes)
    w = np.array([v for _, v in parts], dtype=float)[np.minimum(which, len(parts) - 1)]
    return w / w.sum() * kwh * 60


def is_home(presence: list[dict], weekday: int, hour: float) -> bool:
    p = presence[weekday]
    return not (p["away"] and p["leave"] <= hour < p["back"])


def _add(out: np.ndarray, start: int, power: np.ndarray):
    if 0 <= start < len(out):
        end = min(len(out), start + len(power))
        out[start:end] += power[:end - start]


def run_days(cal: Calendar, d: dict, offset: float = 0) -> np.ndarray:
    """Jours de l'année où l'appareil tourne. `every` peut être décimal : 3 fois par semaine = tous les 7/3 jours."""
    every = max(1, d["every"])
    first = d.get("phase", offset) % every
    days = np.floor(first + np.arange(int(cal.days / every) + 2) * every).astype(int)
    days = days[days < cal.days]
    return days[np.isin(cal.month[days], list(SEASONS[d.get("season", "all")]))]


def appliance(cal: Calendar, presence, d: dict, offset: int = 0) -> np.ndarray:
    """Un appareil lancé tous les `every` jours aux heures `times`. `home` : seulement si quelqu'un est là."""
    out, power = np.zeros(cal.n), cycle(d["shape"], d["kwh"], d["minutes"])
    for day in run_days(cal, d, offset):
        for h in d["times"]:
            if not d["home"] or is_home(presence, cal.weekday[day], h):
                _add(out, cal.at(day, h), power)
    return out


def charge_power(kwh: float, kw: float) -> np.ndarray:
    full, rest = divmod(kwh / kw * 60, 1)
    return np.append(np.full(int(full), kw), kw * rest)


def charge(cal: Calendar, kwh: float, kw: float, start: float, days=range(7)) -> np.ndarray:
    """Charge à puissance fixe jusqu'à l'énergie voulue (chauffe-eau, voiture)."""
    out = np.zeros(cal.n)
    power = charge_power(kwh, kw)
    for day in range(cal.days):
        if cal.weekday[day] in days:
            _add(out, cal.at(day, start), power)
    return out


def heat_pump(kwh: float, temp: np.ndarray) -> np.ndarray:
    """Énergie annuelle répartie selon le froid (degrés sous la limite de chauffage)."""
    cold = np.repeat(np.maximum(0, HEATING_LIMIT - temp), 60)
    return cold / cold.sum() * kwh * 60 if cold.sum() else cold


def rest(cal: Calendar, home: dict, kwh: float) -> np.ndarray:
    """Ce que les appareils n'expliquent pas : veille en continu, davantage quand on est là et réveillé."""
    hour, wd = cal.minute_hour, cal.weekday[cal.minute_day]
    w = np.where((hour >= home["wake"]) & (hour < home["sleep"]), AWAKE, STANDBY)
    w[(hour >= 18) & (w == AWAKE)] = EVENING
    for i, p in enumerate(home["presence"]):
        if p["away"]:
            w[(wd == i) & (hour >= p["leave"]) & (hour < p["back"])] = STANDBY
    w = w * (1 + 0.08 * np.cos(2 * np.pi * (cal.minute_day - 15) / 365))  # un peu plus en hiver (lumière)
    return w / w.sum() * max(0, kwh) * 60


def big_load(cal: Calendar, home: dict, name: str, temp=None, start: float | None = None) -> np.ndarray:
    b = home[name]
    if name == "heat_pump":
        return heat_pump(b["kwh"], temp)
    if name == "boiler":
        return charge(cal, b["kwh"], b["kw"], b["start"] if start is None else start)
    return charge(cal, ev_kwh(b), b["kw"], b["start"] if start is None else start, b["days"])


def ev_kwh(b: dict) -> float:
    """Énergie d'une charge : les km de la semaine répartis sur les jours de charge."""
    return b["km"] * b["kwh100"] / 100 / max(1, len(b["days"]))


BIG = ("boiler", "heat_pump", "ev")


def simulate(cal: Calendar, home: dict, temp: np.ndarray) -> tuple[dict, float]:
    """Puissance (kW) par minute de chaque poste, et kWh que la facture n'arrive pas à couvrir (0 si tout va bien).

    Clés : ("device", i), "boiler", "heat_pump", "ev", "rest"."""
    parts = {("device", i): appliance(cal, home["presence"], d, i) for i, d in enumerate(home["devices"])}
    parts |= {name: big_load(cal, home, name, temp) for name in BIG if home[name]["on"]}
    included = sum(p.sum() for k, p in parts.items() if k not in BIG or home[k]["included"]) / 60
    left = home["annual"] - included
    parts["rest"] = rest(cal, home, left)
    return parts, max(0.0, -left)
