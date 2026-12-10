"""Checkpoint deterministic manual-heater sizing and PV/STC generation."""

import re
import sys
from importlib.metadata import version
from pathlib import Path

import numpy as np

from districtgenerator.functions.e8_checkpoint import (
    StageSpec,
    file_digest,
    read_artifact,
    restore_artifact,
    state_digest,
)
from districtgenerator.functions.e8_checkpoint_state import lookup

_BES_FIELDS = ("design_load_heating", "bivalent_load_heating", "design_load_cooling", "design_load_dhw")
_GENERATION = ("generationPV", "generationSTC")


def run_decentral_design(data, calculate, save_exports):
    names = [building["unique_name"] for building in data.district]
    if len(set(names)) != len(names) or not all(re.fullmatch(r"[a-zA-Z0-9_.+-]+", name) for name in names):
        calculate()
        return
    directory = Path(data.resultPath) / "generation"
    expected_exports = {
        f"decentral{device}_{name}.csv" for name in names for device in ("PV", "STC")
    } if save_exports else set()
    source_root = Path(__file__).resolve().parents[1]
    sources = (
        "classes/datahandler.py", "classes/solar.py", "classes/system.py",
        "functions/e8_decentral_checkpoint.py",
    )
    try:
        prepared = state_digest([
            {
                "name": building["unique_name"],
                "features": {key: building["buildingFeatures"][key] for key in (
                    "heater", "cooling", "gamma_PV", "f_PV1", "f_PV2", "f_STC", "f_TES", "f_BAT",
                )},
                "DHW_W_minute": building["user"].dhw_minutely,
                "EV_Wh": building["user"].ev_capacity,
                "roof_m2": building["envelope"].A["opaque"]["roof"],
                "heat_W": building["envelope"].heatload,
                "heatlimit_W": building["envelope"].heatlimit,
                "cooling_W": building["envelope"].coolingload,
            }
            for building in data.district
        ])
        site = state_digest({key: data.site[key] for key in (
            "SunDirect", "SunDiffuse", "T_e", "T_ne", "timeZone", "location", "altitude", "albedo",
        )})
        devices = state_digest((data.decentral_device_data, data.design_building_data, data.physics))
    except (ValueError, TypeError):
        calculate()
        return
    spec = StageSpec(
        "decentral_design", {"environment": site, "buildings_and_profiles": prepared, "devices": devices},
        {
            "time": {key: data.time[key] for key in ("timeResolution", "timeSteps")},
            "python": list(sys.version_info[:3]),
            "numpy": version("numpy"), "exports": bool(save_exports),
        },
        {name: file_digest(source_root / name) for name in sources},
    )
    store = data._e8_checkpoint_store
    cached = lookup(store, spec)
    steps = data.time["timeSteps"]
    if cached is not None:
        state = cached.payload
        if ([entry["name"] for entry in state["buildings"]] == names
                and set(state["exports"]) == expected_exports
                and all(_valid(entry, steps) for entry in state["buildings"])):
            for name in sorted(expected_exports):
                restore_artifact(directory / name, state["exports"][name])
            for building, entry in zip(data.district, state["buildings"], strict=True):
                bes = data._new_bes()
                for key in _BES_FIELDS:
                    setattr(bes, key, entry["bes"][key])
                building["bes_obj"] = bes
                building["cluster_meta"] = data.cluster_meta
                building["buildingFeatures"]["heater"] = entry["heater"]
                for key in (*_GENERATION, "capacities"):
                    building[key] = entry[key]
            return

    calculate()
    entries = [
        {
            "name": building["unique_name"], "heater": building["buildingFeatures"]["heater"],
            "bes": {key: getattr(building["bes_obj"], key) for key in _BES_FIELDS},
            **{key: building[key] for key in (*_GENERATION, "capacities")},
        }
        for building in data.district
    ]
    if all(_valid(entry, steps) for entry in entries):
        store.commit(spec, {
            "buildings": entries,
            "exports": {name: read_artifact(directory / name) for name in sorted(expected_exports)},
        }, replace=cached is not None)


def _valid(entry, steps):
    return (
        isinstance(entry["capacities"], dict) and set(entry["bes"]) == set(_BES_FIELDS)
        and all(np.isfinite(value) for value in entry["bes"].values())
        and all(
            isinstance(entry[key], np.ndarray) and entry[key].shape == (steps,)
            and np.isfinite(entry[key]).all() for key in _GENERATION
        )
    )
