"""Typed weather, calendar and ground-temperature checkpoint for e8."""

from __future__ import annotations

import sys
from importlib.metadata import version
from pathlib import Path

import numpy as np

from districtgenerator.functions.e8_checkpoint import StageSpec, file_digest
from districtgenerator.functions.e8_checkpoint_state import attempt, lookup

_WEATHER_FIELDS = (
    "SunDirect", "SunDiffuse", "SunTotal", "T_e", "wind_speed",
    "r_humidity", "pressure", "ssw", "SunRad",
)
_SITE_FIELDS = _WEATHER_FIELDS + ("altitude", "location", "T_ne", "T_me", "T_design_cooling")
_SOIL_SETTINGS = ("asphaltlayer", "k_soil", "d_asph", "grid_depth")


def _validate(payload, time):
    steps = time["dataLength"] // time["timeResolution"]
    if payload["timeSteps"] != steps or set(payload["site"]) != set(_SITE_FIELDS):
        raise ValueError("Invalid environment fields or time axis")
    for field in _WEATHER_FIELDS:
        array = payload["site"][field]
        shape = (5, steps) if field == "SunRad" else (steps,)
        if array.shape != shape or not np.isfinite(array).all():
            raise ValueError(f"Invalid weather profile: {field}")
    soil = payload["T_soil"]
    if soil.shape != (steps,) or not np.isfinite(soil).all():
        raise ValueError("Invalid soil temperature profile")
    site = payload["site"]
    if not np.array_equal(site["SunTotal"], site["SunDirect"] + site["SunDiffuse"]):
        raise ValueError("Invalid global horizontal irradiation")
    latitude, longitude = site["location"]
    if (not -90 <= latitude <= 90 or not -180 <= longitude <= 180
            or not all(np.isfinite(site[key]) for key in ("altitude", "T_ne", "T_me", "T_design_cooling"))
            or not all(type(day) is int and 1 <= day <= 365 for day in payload["holidays"])):
        raise ValueError("Invalid location or holiday calendar")


def run_environment(data, weather_path, postcode_digest, calculate):
    """Reuse weather, location, calendar and soil outputs with exact input bytes."""
    store = data._e8_checkpoint_store
    root = Path(data.filePath)
    files = {"TRY": weather_path, "site_table": root / "site_data_with_KLZ.txt"}
    source_root = Path(__file__).resolve().parents[1]
    sources = (
        "classes/datahandler.py", "classes/solar.py", "functions/heating_network_simple.py",
        "functions/e8_environment_checkpoint.py",
    )
    configuration = {
        "site": {key: data.site[key] for key in ("TRYYear", "TRYType", "zip", "Location", "timeZone", "albedo")},
        "time": {key: data.time[key] for key in ("dataLength", "dataResolution", "timeResolution")},
        "soil": {key: data.heat_grid_data[key] for key in _SOIL_SETTINGS},
        "python": list(sys.version_info[:3]),
        "packages": {name: version(name) for name in ("numpy", "scipy", "pandas", "openpyxl", "holidays")},
    }

    def inputs():
        return {key: file_digest(path) for key, path in files.items()}

    digests = inputs()
    spec = StageSpec(
        "environment", {**digests, "postcode_table": postcode_digest}, configuration,
        {name: file_digest(source_root / name) for name in sources},
    )
    cached = lookup(store, spec)
    if cached is not None:
        try:
            _validate(cached.payload, data.time)
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            attempt(store, spec.name, {}, "corrupt_checkpoint", error)
        else:
            if inputs() == digests and file_digest(root / "plz_geocoord_matched.xlsx") == postcode_digest:
                state = cached.payload
                data.site.update(state["site"])
                data.time["timeSteps"] = state["timeSteps"]
                data.calendar["holidays"] = state["holidays"]
                data.heat_grid_data["T_soil"] = state["T_soil"]
                return

    calculate()
    if inputs() != digests or file_digest(root / "plz_geocoord_matched.xlsx") != postcode_digest:
        return
    state = {
        "site": {key: value for key, value in data.site.items() if key in _SITE_FIELDS},
        "timeSteps": data.time["timeSteps"],
        "holidays": data.calendar["holidays"],
        "T_soil": data.heat_grid_data["T_soil"],
    }
    try:
        _validate(state, data.time)
    except (ValueError, TypeError, AttributeError):
        return
    store.commit(spec, state, replace=cached is not None)
