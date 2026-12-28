"""Production et consommation comparées minute par minute (tout en kW, un point par minute)."""
import numpy as np

import load


def balance(pv: np.ndarray, use: np.ndarray) -> dict:
    """kWh consommés sur place, vendus et achetés."""
    own = np.minimum(pv, use).sum() / 60
    made, used = pv.sum() / 60, use.sum() / 60
    return {"own": own, "sold": made - own, "bought": used - own, "made": made, "used": used,
            "own_share": own / made if made else 0, "cover": own / used if used else 0}


def by_hour(x: np.ndarray) -> np.ndarray:
    return x.reshape(-1, 60).mean(axis=1)


def shift_gains(cal, home: dict, parts: dict, pv: np.ndarray, hour: float = 12) -> dict:
    """kWh consommés sur place en plus par an si chaque poste déplaçable démarrait à `hour`, un à la fois."""
    use = sum(parts.values())
    now = balance(pv, use)["own"]
    gains = {}
    for name in ("boiler", "ev"):
        if name in parts:
            gains[name] = load.big_load(cal, home, name, start=hour)
    for i, d in enumerate(home["devices"]):
        if not d["home"]:  # lancé avec un départ différé, donc déplaçable
            gains["device", i] = load.appliance(cal, home["presence"], {**d, "times": [hour] * len(d["times"])}, i)
    return {k: balance(pv, use - parts[k] + moved)["own"] - now for k, moved in gains.items()}


HOURS = np.arange(6, 22.01, 0.5)  # heures de départ essayées : pas de machine qui démarre en pleine nuit


def from_roof(cal, days, power: np.ndarray, free: np.ndarray, hours=HOURS) -> np.ndarray:
    """kWh par an que le toit fournirait à un poste, pour chaque heure de départ. free : ce que le reste de la maison laisse."""
    out = np.zeros(len(hours))
    steps = np.arange(len(power))
    for i, h in enumerate(hours):
        start = cal.pos[days, int(h)]
        at = (start[start >= 0] + round(h % 1 * 60))[:, None] + steps
        out[i] = np.minimum(power, free[np.minimum(at, len(free) - 1)]).sum() / 60
    return out


def _movable(cal, home: dict) -> dict:
    """Postes qu'on peut décaler : (jours, puissance d'un cycle, heure actuelle, heures possibles)."""
    out = {}
    for i, d in enumerate(home["devices"]):
        if not d["home"] and len(d["times"]) == 1:  # départ différé possible, un seul lancement par jour
            out["device", i] = load.run_days(cal, d, i), load.cycle(d["shape"], d["kwh"], d["minutes"]), d["times"][0], HOURS
    if home["boiler"]["on"]:
        b = home["boiler"]
        out["boiler"] = np.arange(cal.days), load.charge_power(b["kwh"], b["kw"]), b["start"], HOURS
    if home["ev"]["on"]:
        b = home["ev"]  # la voiture ne charge que si quelqu'un est à la maison
        hours = [h for h in HOURS if all(load.is_home(home["presence"], w, h) for w in b["days"])]
        if hours:
            out["ev"] = (np.flatnonzero(np.isin(cal.weekday, b["days"])), load.charge_power(load.ev_kwh(b), b["kw"]), b["start"],
                         np.array(hours))
    return out


def best_plan(cal, home: dict, parts: dict, pv: np.ndarray, least: float = 5) -> list[dict]:
    """Meilleure heure de chaque poste déplaçable, l'un après l'autre : chacun tient compte de ceux déjà déplacés.

    Gains en kWh par an fournis en plus par le toit ; ils s'additionnent."""
    use, todo, plan = sum(parts.values()), _movable(cal, home), []
    while todo:
        tries = {}
        for k, (days, power, now, hours) in todo.items():
            free = np.maximum(0, pv - (use - parts[k]))
            gains = from_roof(cal, days, power, free, hours)
            before = np.minimum(parts[k], free).sum() / 60
            i = int(gains.argmax())
            tries[k] = gains[i] - before, float(hours[i])
        k = max(tries, key=lambda x: tries[x][0])
        gain, hour = tries[k]
        if gain < least:
            break
        moved = (load.big_load(cal, home, k, start=hour) if isinstance(k, str) else
                 load.appliance(cal, home["presence"], {**home["devices"][k[1]], "times": [hour]}, k[1]))
        use = use - parts[k] + moved
        plan.append({"key": k, "from": todo.pop(k)[2], "to": hour, "gain": gain})
    return plan
