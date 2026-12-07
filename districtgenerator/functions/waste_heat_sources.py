"""Reference source potentials, before the heat network and any heat pump."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

from .waste_heat_families import ANNUAL_HEAT, POPULATION_EQUIVALENT, SITE_TYPES

if TYPE_CHECKING:
    from districtgenerator.data_handling.config import PhysicsConfig, WasteHeatConfig


REFERENCE_YEAR_HOURS = 8760

# Generic reference values for the treated effluent, not site-specific limits.
# 15 C: mean of the 10-20 C seasonal reference range reported for the Roeti effluent.
# https://www.abfall-sh.ch/roeti/content/anlage/fernwaerme/
# 10 C modelled outlet floor: Rheinbach heat plan (2026), section 4.3.6.3;
# FiW et al. (2000), section 4.1.2.11. See docs/waste_heat_profiles.md.
# 150 L/(EW*d): hydraulic sizing proxy inspired by AbwV Annex 1, not a measured flow.
# https://www.gesetze-im-internet.de/abwv/anhang_1.html
EFFLUENT_MEAN_C = 15.0
EFFLUENT_OUTLET_FLOOR_C = 10.0
EFFLUENT_L_PER_PE_DAY = 150.0


@dataclass(frozen=True)
class SourceHeatEstimate:
    """Thermal estimate at the source, with temperatures on the source side."""

    site_type: str
    size_input: str
    carrier: str | None
    mean_heat_kw: float
    annual_heat_kwh: float
    inlet_temperature_c: float | None
    outlet_temperature_c: float | None
    mean_flow_m3_h: float | None = None
    it_power_kw: float | None = None
    heat_capacity_flow_kw_per_k: float | None = None


@dataclass(frozen=True)
class _DataCenterReference:
    carrier: str
    inlet_c: float
    outlet_c: float


# Air: UBA Texte 69/2024 cold aisle 26 C and 12 K rise.
# https://www.umweltbundesamt.de/publikationen/umweltzeichen-blauer-engel-fuer-rechenzentren
# Liquid: UBA warm-water example (55 C hot / 45 C cold).
# https://www.umweltbundesamt.de/themen/klima-energie/fluorierte-treibhausgase-fckw/natuerliche-kaeltemittel-in-stationaeren-anlagen/anwendungen/rechenzentrumsklimatisierung
_DATA_CENTERS = {
    "data_center_air": _DataCenterReference("LUFT", 38.0, 26.0),
    "data_center_liquid": _DataCenterReference("WASSER", 55.0, 45.0),
}


def _declared_heat(
    site_type: str, annual_heat_kwh: float, carrier: str | None = None,
    inlet_c: float | None = None, outlet_c: float | None = None,
) -> SourceHeatEstimate:
    return SourceHeatEstimate(
        site_type, ANNUAL_HEAT.key, carrier, annual_heat_kwh / REFERENCE_YEAR_HOURS,
        annual_heat_kwh, inlet_c, outlet_c,
    )


def _data_center_heat(
    site_type: str, size: float, size_input: str, variant: _DataCenterReference
) -> SourceHeatEstimate:
    if size_input == ANNUAL_HEAT.key:
        # The annual heat is already specified at the source collection point.
        return _declared_heat(site_type, size, variant.carrier, variant.inlet_c, variant.outlet_c)

    # IT electrical power equals generated heat (Socci et al., 2024, Sec. 2,
    # https://doi.org/10.1016/j.energy.2024.134013). Full collection in the
    # selected source stream is an idealized model assumption.
    return SourceHeatEstimate(
        site_type, size_input, variant.carrier, size, size * REFERENCE_YEAR_HOURS,
        variant.inlet_c, variant.outlet_c, it_power_kw=size,
    )


def _wastewater_heat(
    site_type: str, size: float, size_input: str, physics: PhysicsConfig
) -> SourceHeatEstimate:
    delta_t = max(0.0, EFFLUENT_MEAN_C - EFFLUENT_OUTLET_FLOOR_C)
    outlet_c = EFFLUENT_MEAN_C - delta_t
    if size_input == ANNUAL_HEAT.key:
        return _declared_heat(site_type, size, "WASSER", EFFLUENT_MEAN_C, outlet_c)

    flow_m3_h = size
    if size_input == POPULATION_EQUIVALENT.key:
        flow_m3_h = size * (EFFLUENT_L_PER_PE_DAY / (1000.0 * 24.0))

    heat_capacity = physics.rho_water * physics.c_p_water
    if not math.isfinite(heat_capacity) or physics.rho_water <= 0 or physics.c_p_water <= 0:
        raise ValueError("Effluent heat requires positive finite water properties.")
    # Water density in kg/m3 and specific heat in kJ/(kg K).
    heat_capacity_flow = flow_m3_h / 3600.0 * heat_capacity
    mean_heat_kw = heat_capacity_flow * delta_t
    return SourceHeatEstimate(
        site_type, size_input, "WASSER", mean_heat_kw, mean_heat_kw * REFERENCE_YEAR_HOURS,
        EFFLUENT_MEAN_C, outlet_c, mean_flow_m3_h=flow_m3_h,
        heat_capacity_flow_kw_per_k=heat_capacity_flow,
    )


def estimate_reference_source_heat(
    config: WasteHeatConfig, physics: PhysicsConfig
) -> SourceHeatEstimate | None:
    """Use the declared annual heat or estimate it from a physical size input.

    Annual heat is a reference-year estimate at the specified mean operating
    conditions, not an hourly integration. Distance is irrelevant at this
    boundary. For industry, carrier and temperatures stay open until a
    representative site's individual streams are assigned.
    """
    site_type = config.site_type
    if site_type is None or config.size is None:
        return None

    site = SITE_TYPES[site_type]
    size_input = config.size_input or site.standard.key
    if site_type in _DATA_CENTERS:
        return _data_center_heat(site_type, config.size, size_input, _DATA_CENTERS[site_type])
    if site_type == "wastewater_treatment_effluent":
        return _wastewater_heat(site_type, config.size, size_input, physics)
    return _declared_heat(site_type, config.size)
