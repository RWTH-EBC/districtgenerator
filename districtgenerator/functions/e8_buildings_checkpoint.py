"""Rebuild e8 building archetypes from realized floors and usage state."""

import sys
from importlib.metadata import version
from importlib.util import find_spec
from pathlib import Path

import numpy as np
import pandas as pd

from districtgenerator.functions.e8_checkpoint import (
    StageSpec,
    file_digest,
    state_digest,
)
from districtgenerator.functions.e8_checkpoint_state import attempt, lookup

_USER_STATE = (
    "building", "is_residential", "nb_flats", "nb_rooms", "nb_main_rooms",
    "total_main_area", "annual_el_demand_per_flat", "annual_el_demand",
    "annual_el_demand_zones", "annual_heat_demand", "annual_cooling_demand",
    "lighting_index", "bulbs_power", "nb_occ", "has_ventilation",
    "occ", "dhw", "dhw_minutely", "elec", "gains", "heat", "cooling",
    "EV_carprofile", "EV_carcharging_ondemand", "ev_capacity", "ice_carprofile",
    "individual_car_profiles",
)
_APPLIANCE_STATE = ("data", "calib_cycles", "calib_scalar")
_ENVELOPE_FIELDS = (
    "A", "U", "d", "rho", "cp", "Lambda", "kappa", "g_gl", "epsilon", "alpha_Sc",
    "heating_curve", "heatload", "bivalent", "heatlimit", "coolingload", "C_m",
    "V", "V_dot", "V_dot_infiltration", "eta_temp_vent",
)


_LOAD_FIELDS = ("heatload", "bivalent", "heatlimit", "coolingload", "C_m")


def capture_design_loads(envelope):
    return {key: getattr(envelope, key) for key in _LOAD_FIELDS}


def restore_design_loads(envelope, loads):
    if set(loads) != set(_LOAD_FIELDS) or not all(np.isfinite(value) for value in loads.values()):
        raise ValueError("Invalid normative building loads")
    for key in _LOAD_FIELDS:
        setattr(envelope, key, loads[key])


def capture_user(user):
    """Capture only the known scientific fields and realized appliance configuration."""
    from districtgenerator.classes.users import Users, app_model, wrap

    if type(user) is not Users:
        raise ValueError("Unsupported user class")
    bindings = {"el_wrapper", "SIA2024", "building_zones", "nwg_config"}
    if set(vars(user)) - set(_USER_STATE) - bindings:
        raise ValueError("Unsupported user state")
    state = {key: getattr(user, key) for key in _USER_STATE}
    wrappers = []
    if user.is_residential:
        for wrapper in user.el_wrapper:
            if type(wrapper) is not wrap.ElectricityProfile or type(wrapper.appliances) is not app_model.Appliances:
                raise ValueError("Unsupported residential appliance wrapper")
            if set(vars(wrapper.appliances)) != set(_APPLIANCE_STATE):
                raise ValueError("Unsupported appliance state")
            wrappers.append({
                "lights": wrapper.lightbulbs,
                "appliances": {key: getattr(wrapper.appliances, key) for key in _APPLIANCE_STATE},
            })
    return {"state": state, "residential_wrappers": wrappers}


def restore_user(payload, sia):
    """Bind the allowlisted Users type without drawing occupants or appliances."""
    from districtgenerator.classes.users import (
        GenericNonResidential,
        Users,
        app_model,
        wrap,
    )

    state = payload["state"]
    if set(state) != set(_USER_STATE):
        raise ValueError("Incompatible usage checkpoint fields")
    user = Users.__new__(Users)
    for key in _USER_STATE:
        setattr(user, key, state[key])
    user.SIA2024 = sia
    user.el_wrapper = []
    if user.is_residential:
        entries = payload["residential_wrappers"]
        if len(entries) != user.nb_units:
            raise ValueError("Wrong number of residential appliance configurations")
        for entry in entries:
            if set(entry["appliances"]) != set(_APPLIANCE_STATE):
                raise ValueError("Incompatible appliance checkpoint fields")
            appliances = app_model.Appliances.__new__(app_model.Appliances)
            for key in _APPLIANCE_STATE:
                setattr(appliances, key, entry["appliances"][key])
            user.el_wrapper.append(wrap.ElectricityProfile(appliances, entry["lights"]))
    else:
        user.building_zones = sia[user.building]
        user.nwg_config = GenericNonResidential(user.building)
        user.create_el_wrapper()
    return user


def _envelope_digest(buildings):
    return state_digest([
        (building["unique_name"], building["thermal_model"], building["user"].nb_units,
         {key: getattr(building["envelope"], key, None) for key in _ENVELOPE_FIELDS})
        for building in buildings
    ])


def _installed_package_dir(name: str) -> Path:
    spec = find_spec(name)
    if spec is None or spec.origin is None:
        raise FileNotFoundError(f"Unable to identify source of {name}")
    return Path(spec.origin).parent


def _checkpoint_inputs(data):
    package_root = Path(__file__).resolve().parents[1]
    source_files = (
        "classes/datahandler.py", "classes/users.py", "classes/envelope_5R1C.py",
        "classes/envelope_7R2C.py", "classes/non_residential.py",
        "classes/power_simulation_non_residential.py", "classes/lighting_non_residential.py",
        "functions/SIA.py",
        "functions/e8_buildings_checkpoint.py",
    )
    scenario = Path(data.scenario_file_path) / f"{data.scenario_name}.csv"
    teaser_root = _installed_package_dir("teaser")
    richardson_root = _installed_package_dir("richardsonpy")
    files = {
        "scenario_csv": scenario,
        "sia": package_root / "data" / "SIA2024.xlsx",
        **{f"non_residential/{file.name}": file
           for file in sorted((package_root / "data" / "non_residential").glob("*.json"))},
        **{f"teaser/{file.name}": file for file in sorted(
            (teaser_root / "data" / "input" / "inputdata").glob("*.json"))},
        **{f"richardson/{name}": richardson_root / "inputs" / name
           for name in ("Appliances.csv", "LightBulbs.csv",
                        "constants/ActiveAppliances_wd.csv", "constants/ActiveAppliances_we.csv")},
    }
    sources = {name: file_digest(package_root / name) for name in source_files}
    return files, sources


def run_buildings(data):
    """Restore the realized ordering and draws, rebuilding only known archetypes."""
    store = data._e8_checkpoint_store
    if data.district:
        data.initializeBuildings()
        data.generateBuildings()
        return None
    def inputs():
        return {key: file_digest(path) for key, path in files.items()}

    try:
        files, sources = _checkpoint_inputs(data)
        digests = inputs()
        effective = state_digest((
            data.scenario.to_dict(orient="split"), data.total_building_area,
            data.site.get("T_ground"),
            data.design_building_data, data.physics,
            {key: data.site[key] for key in ("T_e", "T_ne", "T_me", "T_design_cooling", "SunRad", "pressure")},
        ))
    except (OSError, ValueError, TypeError):
        data.initializeBuildings()
        data.generateBuildings()
        return None
    spec = StageSpec(
        "buildings", {"files": digests, "effective": effective},
        {"python": list(sys.version_info[:3]), "packages": {
            name: version(name) for name in ("numpy", "pandas", "openpyxl", "teaser", "richardsonpy")
        }},
        sources,
    )
    cached = lookup(store, spec)
    if cached is not None and inputs() == digests:
        payload = cached.payload
        try:
            district = [
                {"unique_name": entry["name"], "buildingFeatures": pd.Series(
                    entry["features"], name=entry["row_name"], dtype=object,
                )}
                for entry in payload["initialized"]
            ]
            if len({entry["unique_name"] for entry in district}) != len(district):
                raise ValueError("Repeated building identity")
            if set(payload["realization"]) != {entry["unique_name"] for entry in district}:
                raise ValueError("Missing building realizations")
            data.district = district
            data.building_dict = payload["building_dict"]
            data.generateBuildings(realization=payload["realization"])
            if _envelope_digest(data.district) != payload["envelope_sha256"]:
                raise ValueError("Restored envelope state changed")
        except (AttributeError, IndexError, KeyError, TypeError, ValueError) as error:
            data.district = []
            data.building_dict = {}
            attempt(store, spec.name, {}, "incompatible_checkpoint", error)
        else:
            return cached

    data.initializeBuildings()
    initialized = [
        {"name": building["unique_name"], "features": building["buildingFeatures"].to_dict(),
         "row_name": building["buildingFeatures"].name}
        for building in data.district
    ]
    realization = {}
    data.generateBuildings(realization_sink=realization)
    try:
        payload = {
            "initialized": initialized, "building_dict": data.building_dict,
            "realization": realization, "envelope_sha256": _envelope_digest(data.district),
        }
        state_digest(payload)
    except (ValueError, TypeError):
        return None
    if all(entry is not None for entry in realization.values()) and inputs() == digests:
        return store.commit(spec, payload, replace=cached is not None)
    return None
