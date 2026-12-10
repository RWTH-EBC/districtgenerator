"""Post-recombination state for e8's existing workbook profile-loading mode."""

import sys
from contextlib import closing
from copy import deepcopy
from importlib.metadata import version
from pathlib import Path

import numpy as np
import openpyxl
import pandas as pd

from districtgenerator.functions.e8_checkpoint import (
    StageSpec,
    file_digest,
    state_digest,
)
from districtgenerator.functions.e8_checkpoint_state import attempt, lookup

_STEP_PROFILES = (
    "elec", "dhw", "heat", "cooling", "occ", "gains",
    "EV_carcharging_ondemand", "EV_carprofile", "ice_carprofile",
)
_USER_FIELDS = (*_STEP_PROFILES, "dhw_minutely", "nb_flats", "nb_main_rooms",
                "nb_occ", "ev_capacity", "individual_car_profiles")
_MIXED_FIELDS = ("nb_res_flats", "nb_res_occ", "nb_nonres_flats", "nb_nonres_occ")
_LOADS = ("heatload", "bivalent", "heatlimit", "coolingload")
_NORMATIVE = {
    "5R1C": (
        "C_m", "A_m", "A_tot", "Delta_theta_er", "F_F", "F_r", "F_sh_gl",
        "H_tr_em", "H_tr_is", "H_tr_ms", "H_tr_w", "H_ve", "I_sol", "b_floor",
        "b_tr", "h_is", "h_ms", "h_r", "lambda_at", "phi_ia", "phi_m", "phi_st",
    ),
    "7R2C": (
        "Aaw_opaque", "Aaw_tot", "Araum_opaque", "Araum_tot", "C1AW", "C1IW",
        "Htr_op", "Htr_w", "R1AW", "R1IW", "RalphaStarAW", "RalphaStarIL",
        "RalphaStarIW", "RgesAW", "RrestAW", "UA_tot", "ext_roof_area",
        "ext_wall_glazed_area", "ext_wall_opaque_area", "Q_il_kon", "Q_il_str",
        "internal_gains", "theta_eq_tot",
    ),
}
_CAR_PROFILES = ("consumption_profile_wh", "on_demand_charging_profile_w",
                 "fuel_profile_l", "availability_profile")
_CAR_FIELDS = {*_CAR_PROFILES, "car_id", "type", "location", "battery_capacity_wh"}

_WORKBOOK_HEADERS = {
    "Electricity": "Electricity Demand (W)",
    "Hot Water": "Drinking Hot Water Demand (W)",
    "Hot Water Minute": "Drinking Hot Water Demand Minute Resolution (W)",
    "Occupancy": "Number of Occupants",
    "Internal Gains": "Internal Gains (W)",
    "EV_demand_agg": "Total Electric Vehicle Energy Demand (Wh)",
    "EV_charging_agg": "Total Electric Vehicle Charging Power on-Demand (W)",
    "ICE_fuel_agg": "Total ICE Fuel consumption per timestep (L)",
    "heating": "Heating in W",
    "cooling": "Cooling in W",
}


def _verify_workbook_units(files, gen_cars):
    headers = dict(_WORKBOOK_HEADERS)
    if not gen_cars:
        for sheet in ("EV_demand_agg", "EV_charging_agg", "ICE_fuel_agg"):
            del headers[sheet]
    for path in files:
        with closing(openpyxl.load_workbook(path, read_only=True, data_only=True)) as workbook:
            for sheet, expected in headers.items():
                if workbook[sheet]["A1"].value != expected:
                    raise ValueError(f"Unsupported demand units in {sheet}")


def _profile(array, steps):
    return isinstance(array, np.ndarray) and array.shape == (steps,) and np.isfinite(array).all()


def _capture(data, originals, main_by_parent):
    entries = []
    for building in data.district:
        features = building["buildingFeatures"]
        mixed = bool(features.get("is_mixed_combined", False))
        original = main_by_parent[features["original_bldg_id"]] if mixed else building["unique_name"]
        user = building["user"]
        model = originals[original]["thermal_model"]
        user_fields = (*_USER_FIELDS, *_MIXED_FIELDS) if mixed else _USER_FIELDS
        use = {key: getattr(user, key) for key in user_fields}
        use["individual_car_profiles"] = [
            {**car, "battery_capacity_wh": np.asarray(car["battery_capacity_wh"])}
            for car in use["individual_car_profiles"]
        ]
        envelope = {key: getattr(building["envelope"], key)
                    for key in ("A", *_LOADS, *_NORMATIVE[model])}
        entries.append({
            "name": building["unique_name"], "prototype": original,
            "original_id": features["original_bldg_id"],
            "features": features.to_dict(), "row_name": features.name,
            "envelope": envelope, "use": use, "mixed": mixed,
        })
    return {"buildings": entries, "building_dict": data.building_dict,
            "buildings_total": data.buildings_total, "buildings_completed": data.buildings_completed}


def _validated_entries(state, originals, main_by_parent, steps, minutes):
    entries = state["buildings"]
    if len(entries) != len({entry["name"] for entry in entries}):
        raise ValueError("Repeated building identity in demand checkpoint")
    if len(originals) != state["buildings_total"] or state["buildings_completed"] != len(originals):
        raise ValueError("Incomplete building demands")
    if state["building_dict"] != {entry["original_id"]: index for index, entry in enumerate(entries)}:
        raise ValueError("Incorrect building-to-profile mapping")
    for entry in entries:
        name = entry["name"]
        features = entry["features"]
        original_id = entry["original_id"]
        mixed = entry["mixed"]
        prototype = entry["prototype"]
        if (original_id != features["original_bldg_id"]
                or bool(features.get("is_mixed_combined", False)) != mixed
                or prototype != (main_by_parent[original_id] if mixed else name)):
            raise ValueError("Misaligned demand prototype")
        model = originals[prototype]["thermal_model"]
        use = entry["use"]
        if (set(use) != set(_USER_FIELDS) | (set(_MIXED_FIELDS) if mixed else set())
                or set(entry["envelope"]) != {"A", *_LOADS, *_NORMATIVE[model]}):
            raise ValueError("Incompatible demand fields")
        if (not all(_profile(use[key], steps) for key in _STEP_PROFILES)
                or not _profile(use["dhw_minutely"], minutes)):
            raise ValueError("Demand profiles do not match their time axes")
        if any(not np.isfinite(entry["envelope"][key]) for key in _LOADS):
            raise ValueError("Invalid design load")
        for car in use["individual_car_profiles"]:
            if set(car) != _CAR_FIELDS or car["battery_capacity_wh"].shape != ():
                raise ValueError("Invalid individual vehicle metadata")
            if any(car[key] is not None and not _profile(car[key], steps) for key in _CAR_PROFILES):
                raise ValueError("Vehicle profile does not match the demand time axis")
    return entries


def _restore(data, state, entries, originals):
    district = []
    for entry in entries:
        prototype = originals[entry["prototype"]]
        mixed = entry["mixed"]
        user = deepcopy(prototype["user"]) if mixed else prototype["user"]
        envelope = deepcopy(prototype["envelope"]) if mixed else prototype["envelope"]
        for key, value in entry["use"].items():
            if key == "individual_car_profiles":
                value = [{**car, "battery_capacity_wh": car["battery_capacity_wh"].item()}
                         for car in value]
            setattr(user, key, value)
        for key, value in entry["envelope"].items():
            setattr(envelope, key, value)
        building = {
            "unique_name": entry["name"],
            "buildingFeatures": pd.Series(entry["features"], name=entry["row_name"], dtype=object),
            "user": user, "envelope": envelope,
        }
        if not mixed:
            building["thermal_model"] = prototype["thermal_model"]
        district.append(building)
    data.district = district
    data.building_dict = state["building_dict"]
    data.buildings_completed = state["buildings_completed"]
    data.buildings_total = state["buildings_total"]
    data.save_progress()


def run_loaded_demands(data, building_record, *, gen_cars):
    """Reuse complete workbook-derived demands and normative thermal outputs."""
    store = data._e8_checkpoint_store
    originals = {building["unique_name"]: building for building in data.district}
    main_by_parent = {
        building["buildingFeatures"]["original_bldg_id"]: name
        for name, building in originals.items() if building["buildingFeatures"].get("mixed_role") == "main"
    }

    def calculate():
        data.generateDemands(False, False, gen_cars=gen_cars)

    if building_record is None or any(Path(name).name != name for name in originals):
        calculate()
        return
    folder = Path(data.resultPath) / "demands"

    def inputs():
        return {name: file_digest(folder / f"{name}.xlsx") for name in originals}

    try:
        digests = inputs()
    except OSError:
        calculate()
        return
    time = data.time
    steps = time["dataLength"] // time["timeResolution"]
    minutes = time["dataLength"] // 60
    package = Path(__file__).resolve().parents[1]
    sources = (
        "classes/datahandler.py", "classes/envelope_5R1C.py", "classes/envelope_7R2C.py",
        "functions/e8_demands_checkpoint.py",
    )
    spec = StageSpec(
        "demands", {"workbooks": digests, "environment": state_digest(data.site)},
        {
            "gen_cars": gen_cars, "step_seconds": time["timeResolution"],
            "steps": steps, "minute_steps": minutes, "python": list(sys.version_info[:3]),
            "packages": {name: version(name) for name in ("numpy", "pandas", "openpyxl")},
        },
        {name: file_digest(package / name) for name in sources},
        (building_record,),
    )
    cached = lookup(store, spec)
    if cached is not None and inputs() == digests:
        try:
            entries = _validated_entries(cached.payload, originals, main_by_parent, steps, minutes)
        except (ValueError, KeyError, TypeError, AttributeError) as error:
            attempt(store, spec.name, {}, "incompatible_checkpoint", error)
        else:
            _restore(data, cached.payload, entries, originals)
            return
    calculate()
    if inputs() == digests:
        try:
            _verify_workbook_units((folder / f"{name}.xlsx" for name in originals), gen_cars)
            payload = _capture(data, originals, main_by_parent)
            _validated_entries(payload, originals, main_by_parent, steps, minutes)
            state_digest(payload)
        except (ValueError, KeyError, TypeError, AttributeError):
            return
        if inputs() == digests:
            store.commit(spec, payload, replace=cached is not None)
