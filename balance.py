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
