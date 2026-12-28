"""Données & méthode : sources utilisées et hypothèses de calcul."""
import streamlit as st

from i18n import t

st.markdown(f'<div class="eyebrow">{t("nav_data")}</div>', unsafe_allow_html=True)
st.title(t("data_title"))

st.subheader(t("data_sources"))
st.markdown(
    f"- [sonnendach.ch](https://www.uvek-gis.admin.ch/BFE/sonnendach/) · {t('src_cadastre')}\n"
    f"- [PVGIS](https://re.jrc.ec.europa.eu/pvg_tools/) · {t('src_pvgis')}\n"
    f"- [Open-Meteo](https://open-meteo.com/en/docs/historical-weather-api) · {t('src_meteo')}\n"
    f"- [MeteoSwiss](https://opendatadocs.meteoswiss.ch/) · {t('src_station')}\n"
    f"- [ElCom](https://www.elcom.admin.ch/) · {t('src_elcom')}\n"
    f"- [ElCom](https://www.strompreis.elcom.admin.ch/) · [OFEN](https://www.bfe.admin.ch/) · {t('src_prices')}\n"
    "- [SWISSIMAGE](https://www.swisstopo.admin.ch/) · © swisstopo"
)

st.subheader(t("src_diff_title"))
st.markdown(t("src_diff"))

st.subheader(t("data_method"))
st.markdown(t("method_text"))
