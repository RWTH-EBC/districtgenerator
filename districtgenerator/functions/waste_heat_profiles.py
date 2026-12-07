"""One non-leap year of hourly heat available at a configured source."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .waste_heat_families import IndustryProfileMode, NON_PFA_SITE_TYPES
from .waste_heat_paths import DEFAULT_PROFILE_LIBRARY
from .waste_heat_sources import (
    EFFLUENT_MEAN_C,
    EFFLUENT_OUTLET_FLOOR_C,
    REFERENCE_YEAR_HOURS,
    SourceHeatEstimate,
)


PROFILE_LIBRARY_VERSION = 2
MONTH_CALENDAR_HOURS = 24 * np.array([31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31])
_MONTHS = np.repeat(np.arange(12), MONTH_CALENDAR_HOURS)
_HOURS = np.arange(REFERENCE_YEAR_HOURS)
_EFFLUENT_AMPLITUDE_K = 5.0  # reference scenario: 10-20 C
_EFFLUENT_COLD_DAY = 14  # 15 January in the synthetic calendar


@dataclass(frozen=True)
class HourlyWasteHeatStream:
    stream_id: str
    power_kw: np.ndarray
    inlet_temperature_c: np.ndarray
    lower_temperature_c: np.ndarray
    lower_temperature_kind: str | None
    carrier: str | None
    timing_basis: str
    thermal_basis: str | None = None
    carrier_basis: str | None = None
    exceeds_scaled_reported_peak: bool = False

    @property
    def annual_heat_kwh(self) -> float:
        return float(self.power_kw.sum())

    @property
    def is_characterized(self) -> bool:
        active = self.power_kw > 0
        return (self.carrier not in (None, "DIFFUS") and self.lower_temperature_kind is not None
                and np.isfinite(self.inlet_temperature_c).all()
                and np.isfinite(self.lower_temperature_c).all()
                and np.all(self.lower_temperature_c[active] < self.inlet_temperature_c[active]))


@dataclass(frozen=True)
class HourlyWasteHeatProfile:
    site_type: str
    streams: tuple[HourlyWasteHeatStream, ...]
    template_site_id: str | None = None

    @property
    def power_kw(self) -> np.ndarray:
        return np.sum([stream.power_kw for stream in self.streams], axis=0)

    @property
    def annual_heat_kwh(self) -> float:
        return sum(stream.annual_heat_kwh for stream in self.streams)

    @property
    def uncharacterized_heat_kwh(self) -> float:
        return sum(stream.annual_heat_kwh for stream in self.streams if not stream.is_characterized)


def load_pfa_profile_library(path: Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if (not isinstance(data, dict) or data.get("version") not in (1, PROFILE_LIBRARY_VERSION)
            or not isinstance(data.get("templates"), dict)):
        raise ValueError("Unsupported PfA profile library; rebuild it with "
                         "python -m districtgenerator.functions.pfa_profile_library.")
    return data["templates"]


def _constant(value: float | None) -> np.ndarray:
    return np.full(REFERENCE_YEAR_HOURS, np.nan if value is None else value, dtype=float)


def _scale_energy(weights: np.ndarray, annual_kwh: float) -> np.ndarray:
    total = weights.sum()
    if not np.isfinite(total) or total <= 0:
        raise ValueError("Cannot allocate positive annual heat to a profile without positive weights.")
    return (weights / total) * annual_kwh


def _industry_weights(stream: dict, first_weekday: int) -> np.ndarray:
    hours, days = stream["daily_hours"], stream["weekly_days"]
    if not 0 < hours <= 24 or days not in (5, 7):
        raise ValueError("A PfA template needs 0 < daily hours <= 24 and 5 or 7 operating days per week.")
    weekday = (_HOURS // 24 + first_weekday) % 7
    start = 0 if hours > 16 else 6
    active = np.clip(hours - (_HOURS % 24 - start), 0.0, 1.0)
    active[(_HOURS % 24 < start) | (weekday >= days)] = 0.0
    active_hours = np.bincount(_MONTHS, weights=active, minlength=12)
    means = np.asarray(stream["month_mean_kw"], dtype=float)
    if means.shape != (12,) or np.any(~np.isfinite(means)) or np.any(means < 0):
        raise ValueError("A PfA template needs 12 finite nonnegative monthly means.")
    # Use PfA monthly means times calendar hours as relative energy weights,
    # then distribute each weight across that month's modeled operating hours.
    monthly_energy = means * MONTH_CALENDAR_HOURS
    return active * (monthly_energy / active_hours)[_MONTHS]


def _typical_profile_weights(candidates, first_weekday):
    if any("reported_timing" not in site for site in candidates):
        raise ValueError("typical_industry requires a current PfA profile library. Rebuild it with "
                         "python -m districtgenerator.functions.pfa_profile_library.")
    patterns = [site["reported_timing"] for site in candidates]
    daily = [item["daily_hours"] for item in patterns if item["daily_hours"] is not None]
    weekly = [item["weekly_days"] for item in patterns if item["weekly_days"] is not None]
    shares = [item["monthly_energy_shares"] for item in patterns if item["monthly_energy_shares"] is not None]
    hours = float(np.median(daily)) if daily else 24.0
    days = 7 if not weekly or weekly.count(7) > weekly.count(5) else 5
    monthly = np.median(shares, axis=0) if shares else np.zeros(12)
    seasonal = bool(monthly.sum() > 0)
    timing = {
        "daily_hours": hours,
        "weekly_days": days,
        "month_mean_kw": monthly / MONTH_CALENDAR_HOURS if seasonal else np.ones(12),
    }
    basis = "/".join((
        "TYPICAL_INDUSTRY",
        "DAILY_MEDIAN" if daily else "MODEL_DAILY_FALLBACK",
        "WEEKEND_MAJORITY" if weekly and weekly.count(7) != weekly.count(5)
        else "WEEKEND_TIE_NO" if weekly else "MODEL_WEEKLY_FALLBACK",
        "MONTHLY_MEDIAN" if seasonal else "MODEL_NO_SEASONALITY",
    ))
    return _industry_weights(timing, first_weekday), basis


def _industrial_streams(reference, candidates, first_weekday, profile_mode):
    typical = profile_mode == "typical_industry"
    if not candidates:
        if typical:
            raise ValueError(f"No PfA sites for typical_industry and site type {reference.site_type!r}.")
        return (
            HourlyWasteHeatStream(
                "unassigned", _constant(reference.mean_heat_kw), _constant(None), _constant(None),
                None, None, "UNCHARACTERIZED_NO_PFA_TEMPLATE",
            ),
        ), None

    def rank(candidate):
        distance = abs(np.log(candidate["annual_heat_kwh"]) - np.log(reference.annual_heat_kwh))
        return distance, -candidate["evidence_share"], candidate["site_id"]

    usable = [candidate for candidate in candidates if candidate["evidence_share"] > 0]
    selected = min(usable or candidates, key=rank)
    scale = reference.annual_heat_kwh / selected["annual_heat_kwh"]
    if typical:
        typical_weights, typical_basis = _typical_profile_weights(candidates, first_weekday)
    streams = []
    for stream in selected["streams"]:
        weights = typical_weights if typical else _industry_weights(stream, first_weekday)
        power_kw = _scale_energy(weights, stream["annual_heat_kwh"] * scale)
        peak = stream["reported_peak_kw"]
        streams.append(HourlyWasteHeatStream(
            stream["id"], power_kw, _constant(stream["inlet_c"]), _constant(stream["reference_c"]),
            "PFA_HEAT_BALANCE_REFERENCE" if stream["reference_c"] is not None else None,
            stream["carrier"], typical_basis if typical else stream["timing_basis"], stream["reference_basis"],
            carrier_basis=stream["carrier_basis"],
            exceeds_scaled_reported_peak=(not typical and peak is not None
                                          and float(power_kw.max()) > 1.02 * peak * scale),
        ))
    return tuple(streams), selected["site_id"]


def generate_hourly_waste_heat(
    reference: SourceHeatEstimate, *, first_weekday: int = 3, pfa_library: dict | None = None,
    profile_mode: IndustryProfileMode = "reference_site",
) -> HourlyWasteHeatProfile:
    """Generate 8760 hourly means; weekdays use Monday=0 and no daylight-saving shifts."""
    if not isinstance(first_weekday, (int, np.integer)) or not 0 <= first_weekday <= 6:
        raise ValueError("First weekday must be in [0, 6], where Monday is 0.")
    if profile_mode not in ("reference_site", "typical_industry"):
        raise ValueError(f"Unknown waste heat profile mode: {profile_mode!r}.")
    if profile_mode == "typical_industry" and reference.site_type in NON_PFA_SITE_TYPES:
        raise ValueError("typical_industry is only available for PfA-based site types.")

    if reference.site_type in ("data_center_air", "data_center_liquid"):
        stream = HourlyWasteHeatStream(
            reference.site_type, _constant(reference.mean_heat_kw),
            _constant(reference.inlet_temperature_c), _constant(reference.outlet_temperature_c),
            "SOURCE_OUTLET", reference.carrier, "CONSTANT_IT_OPERATION", "REFERENCE_COOLING_CIRCUIT",
        )
        return HourlyWasteHeatProfile(reference.site_type, (stream,))

    if reference.site_type == "wastewater_treatment_effluent":
        phase = 2 * np.pi * (_HOURS - 24 * _EFFLUENT_COLD_DAY) / REFERENCE_YEAR_HOURS
        inlet = EFFLUENT_MEAN_C - _EFFLUENT_AMPLITUDE_K * np.cos(phase)
        cooling = np.maximum(0.0, inlet - EFFLUENT_OUTLET_FLOOR_C)
        if reference.heat_capacity_flow_kw_per_k is None:
            power = _scale_energy(cooling, reference.annual_heat_kwh)
            basis = "SEASONAL_EFFLUENT_DECLARED_ENERGY"
        else:
            power = reference.heat_capacity_flow_kw_per_k * cooling
            basis = "SEASONAL_EFFLUENT_PHYSICAL_FLOW"
        stream = HourlyWasteHeatStream(
            reference.site_type, power, inlet, inlet - cooling,
            "SOURCE_OUTLET", reference.carrier, basis, "REFERENCE_EFFLUENT_TEMPERATURE",
        )
        return HourlyWasteHeatProfile(reference.site_type, (stream,))

    streams, site_id = _industrial_streams(
        reference, (pfa_library or {}).get(reference.site_type), first_weekday, profile_mode,
    )
    return HourlyWasteHeatProfile(reference.site_type, streams, site_id)
