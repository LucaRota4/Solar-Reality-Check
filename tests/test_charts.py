"""Section « année réelle » : toutes les langues et tous les choix de journée s'affichent sans erreur."""
import unittest

from streamlit.testing.v1 import AppTest


def page():
    import numpy as np
    import pandas as pd
    import streamlit as st

    from charts import real_year, source_help
    from i18n import t

    hours = pd.date_range("2023-01-01", "2025-01-01", freq="h", tz="Europe/Zurich", inclusive="left")
    s = pd.Series(np.clip(np.sin((hours.hour - 6) / 12 * np.pi), 0, None) * (1 + hours.dayofyear % 7), index=hours)
    real_year(s, {2023: "PVGIS", 2024: "Open-Meteo"})
    source_help()
    for key in ("note_basic", "note_fallback"):
        st.caption(t(key, loss=14, wp=430, l=1.7, w=1.1, a=2016, b=2025))
    st.caption(t("eval_note", src="PVGIS", lim="x") + t("src_fallback") + t("loading_production"))


class ChartsTest(unittest.TestCase):
    def test_languages_and_days(self):
        for lang in ("fr", "de", "it", "en"):
            for year in (2023, 2024):
                for kind in ("day_sunny", "day_typical", "day_grey", "day_date"):
                    at = AppTest.from_function(page, default_timeout=30)
                    at.session_state["lang"], at.session_state["real_year"] = lang, year
                    at.session_state["real_day"], at.session_state["real_month"] = kind, 2
                    at.run()
                    self.assertFalse(at.exception, f"{lang} {year} {kind} {at.exception}")


if __name__ == "__main__":
    unittest.main()
