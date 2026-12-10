"""Restore a completed two-supplier 4G network and rebuild its industry bridge."""

import hashlib
import json
import re
import sys
from copy import copy
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

import matplotlib
import numpy as np

from districtgenerator.functions import heating_network_2leiter as single
from districtgenerator.functions import heating_network_2leiter_industrie as industry
from districtgenerator.functions.e8_checkpoint import (
    StageSpec,
    file_digest,
    read_artifact,
    restore_artifact,
    state_digest,
)
from districtgenerator.functions.e8_checkpoint_state import attempt, lookup
from districtgenerator.functions.industrie_optimierung_bridge import (
    load_industry_bridge,
)

_BOUNDS = "industrie_quellen_optimierer_grenzen_8760.npz"
_SERIES = "industrie_mehrquellen_zeitreihen_8760.npz"
_REQUIRED = {_BOUNDS, _SERIES, "topologie_2leiter_industrie.json", "industrie_mehrquellen_bericht.json"}
_PARAM_PATHS = ("dir_result", "industry_optimizer_bounds_file")
_USER_FIELDS = ("net_building_demand", "dhw_grid_preheat", "dhw_booster_demand", "bhp_source_heat")
_SETTING_NAMES = (
    ("heat_mode", "INDUSTRY_HEAT_MODE", "heat"),
    ("dispatch_mode", "INDUSTRY_DISPATCH_MODE", "dispatch"),
    ("tes_mode", "INDUSTRY_TES_MODE", "tes"),
    ("eh_peak_reserve_mode", "INDUSTRY_EH_PEAK_RESERVE_MODE", "eh_peak"),
    ("dualsource_mode", "INDUSTRY_DUALSOURCE_MODE", "dual"),
)
_EXPORT_NAME = re.compile(r"[a-zA-Z0-9_.-]+\.(?:png|svg|npz|json)")


def _folder(result_path, scenario):
    return Path(result_path) / "network" / f"{scenario}_road_2leiter_industrie"


def _source_inputs(data):
    scenario_path = Path(data.scenario_file_path) / f"{data.scenario_name}.json"
    try:
        geometry = scenario_path.read_bytes()
    except FileNotFoundError:
        return None
    sites = json.loads(geometry).get("values", {}).get("industrial_sites", [])
    if len(sites) != 1:
        return None
    site = sites[0]
    return {
        "scenario": scenario_path,
        **{role: industry._safe_scenario_file(scenario_path.parent, site[role])
           for role in ("profile_file", "sources_file")},
    }, hashlib.sha256(geometry).hexdigest()


def _resolved_settings(data):
    settings = data.heat_grid_data.get("industrial_mode_settings", {})
    if set(settings) - {name for name, *_ in _SETTING_NAMES}:
        return None
    resolved = {}
    for key, preset_name, kind in _SETTING_NAMES:
        supplied = settings.get(key)
        preset = getattr(industry, preset_name)
        if supplied is None and preset is None and kind not in industry._PROMPT_CACHE:
            return None
        resolved[key] = industry._choose_setting(supplied, preset, kind)
    return resolved


def _inputs(data):
    return state_digest({
        "buildings": [
            {
                "name": item["unique_name"],
                "heater": item["buildingFeatures"]["heater"],
                "position": item["buildingFeatures"]["position"],
                "heat_W": item["user"].heat, "dhw_W": item["user"].dhw,
                "generation_STC_W": item["generationSTC"],
                "heating_curve": item["envelope"].heating_curve,
                "capacities": item["capacities"],
                "design_loads_W": (item["bes_obj"].design_load_heating, item["bes_obj"].design_load_dhw),
            }
            for item in data.district
        ],
        "topology": (data.pipeline_nodes, data.pipeline_topology),
        "clustering": (data.clusters, data.clusterWeights, data.clusterAssignments),
        "site": data.site, "time": data.time, "calendar": data.calendar, "economics": data.ecoData,
        "grid": {key: value for key, value in data.heat_grid_data.items() if key != "industrial_mode_settings"},
        "physics": data.physics, "devices": data.decentral_device_data,
        "pipe_catalogs": {key: table.to_dict(orient="split") for key, table in data.pipe_data_all.items()},
    })


def _capture(data, exports):
    return {
        "nodes": data.pipeline_nodes, "edges": data.pipeline_topology, "pipes": data.pipeline,
        "grid": data.heat_grid_data,
        "hydraulics": {key: None if key in _PARAM_PATHS else value
                       for key, value in data._industry_network_plot_param.items()},
        "buildings": [
            {
                "name": building["unique_name"], "capacities": building["capacities"],
                "user": {field: getattr(building["user"], field)
                         for field in _USER_FIELDS if hasattr(building["user"], field)},
            }
            for building in data.district
        ],
        "exports": exports,
    }


def _validate(payload, data):
    if not _REQUIRED <= set(payload["exports"]) or any(
        _EXPORT_NAME.fullmatch(name) is None for name in payload["exports"]
    ):
        raise ValueError("Incomplete industrial network exports")
    if [building["name"] for building in payload["buildings"]] != [
        building["unique_name"] for building in data.district
    ]:
        raise ValueError("Invalid industrial network building order")
    if not {"EH1", "WH1"} <= set(payload["nodes"]):
        raise ValueError("Missing industrial network supply nodes")
    if {(pipe["from"], pipe["to"]) for pipe in payload["pipes"].values()} != {
        (parent, child) for parent, children in payload["edges"].items() for child in children
    }:
        raise ValueError("Invalid industrial network directed edges")
    series = [payload["grid"][field] for field in (
        "T_supply_EH", "T_return_EH", "T_soil", "P_pump", "total_losses_heating_network",
        "industrial_connection_heat_loss_kW", "industrial_connection_nominal_loss_kW",
    )]
    series.extend(pipe["flow"] for pipe in payload["pipes"].values())
    if any(array.shape != (8760,) or not np.isfinite(array).all() for array in series):
        raise ValueError("Invalid industrial network time axes")
    for entry in payload["buildings"]:
        if set(entry["user"]) - set(_USER_FIELDS):
            raise ValueError("Unexpected industrial building fields")
        if any(value.shape != (8760,) or not np.isfinite(value).all() for value in entry["user"].values()):
            raise ValueError("Invalid industrial building time axes")


def _bind_paths(param, destination):
    param["dir_result"] = str(destination)
    param["industry_optimizer_bounds_file"] = str(destination / _BOUNDS)


def _restore(data, payload, temporary, destination):
    staged = copy(data)
    staged.resultPath = temporary
    staged.heat_grid_data = dict(payload["grid"])
    if "industrial_mode_settings" in data.heat_grid_data:
        staged.heat_grid_data["industrial_mode_settings"] = data.heat_grid_data["industrial_mode_settings"]
    else:
        staged.heat_grid_data.pop("industrial_mode_settings", None)
    scratch = _folder(temporary, data.scenario_name)
    for name in (_BOUNDS, _SERIES):
        restore_artifact(scratch / name, payload["exports"][name])
    # Use the same typed pipe-catalog selection and bridge reader as a cold run.
    hydraulic = dict(payload["hydraulics"])
    selected = {}
    single.update_pipe_data_selection(staged, selected, float(np.max(hydraulic["T_sup_design_base"])))
    if any(state_digest(selected[key]) != state_digest(hydraulic[key]) for key in ("pipe_class", "pipe_dict")):
        raise ValueError("Industrial checkpoint pipe catalog differs from the active catalog")
    industry_state = load_industry_bridge(staged)
    if industry_state is None:
        raise ValueError("Industrial checkpoint did not yield a bridge")
    for name, content in payload["exports"].items():
        restore_artifact(destination / name, content)

    data.heat_grid_data = staged.heat_grid_data
    data.industry_optimization = industry_state
    data.pipe_data = staged.pipe_data
    data.pipeline_nodes = payload["nodes"]
    data.pipeline_topology = payload["edges"]
    data.pipeline = payload["pipes"]
    for building, entry in zip(data.district, payload["buildings"], strict=True):
        building["capacities"] = entry["capacities"]
        for key, value in entry["user"].items():
            setattr(building["user"], key, value)
    _bind_paths(hydraulic, destination)
    data._industry_network_plot_param = hydraulic


def run_industrial_network(data, calculate):
    """Reuse the scientific network only together with its original NPZ bytes."""
    store = getattr(data, "_e8_checkpoint_store", None)
    if store is None or data.heat_grid_data.get("heatgrid_generation") != "4G":
        calculate()
        return
    selection = _source_inputs(data)
    if selection is None:
        calculate()
        return
    files, geometry_digest = selection
    settings = _resolved_settings(data)
    if settings is None or industry.INDUSTRY_THERMAL_MODEL not in ("legacy", "deterministic"):
        calculate()
        return

    def hashes():
        return {key: file_digest(path) for key, path in files.items()}

    try:
        digests = hashes()
        prepared = _inputs(data)
    except (ValueError, KeyError, TypeError):
        calculate()
        return
    if digests["scenario"] != geometry_digest:
        calculate()
        return
    source_dir = Path(__file__).parent
    spec = StageSpec(
        "industrial_network", {"files": digests, "prepared": prepared},
        {
            "industry_options": settings,
            "thermal_and_device_presets": {
                key: getattr(industry, key) for key in (
                    "INDUSTRY_THERMAL_MODEL", "INDUSTRY_HP_ETA_CARNOT", "INDUSTRY_HP_MAX_OUTPUT_KW",
                    "INDUSTRY_HP_EVAP_APPROACH_K", "INDUSTRY_HP_COND_APPROACH_K",
                )
            },
            "python": list(sys.version_info[:3]), "backend": matplotlib.get_backend(),
            "packages": {name: version(name) for name in ("numpy", "pandas", "fluids", "networkx", "matplotlib")},
        },
        {
            name: file_digest(source_dir / name) for name in (
                "e8_industry_checkpoint.py", "heating_network_2leiter.py",
                "heating_network_2leiter_industrie.py", "industrie_optimierung_bridge.py",
                "industrie_deterministisch.py",
            )
        } | {"datahandler.py": file_digest(source_dir.parent / "classes" / "datahandler.py")},
    )
    cached = lookup(store, spec)
    original_path = data.resultPath
    destination = _folder(original_path, data.scenario_name)
    with TemporaryDirectory(prefix=".industrial-network-", dir=store.root) as temporary:
        if cached is not None and hashes() == digests:
            try:
                _validate(cached.payload, data)
                _restore(data, cached.payload, temporary, destination)
            except (ValueError, KeyError, TypeError, AttributeError) as error:
                attempt(store, spec.name, {}, "incompatible_checkpoint", error)
            else:
                return

        data.resultPath = temporary
        try:
            calculate()
        finally:
            data.resultPath = original_path
        if data.industry_optimization is None:
            return
        _bind_paths(data._industry_network_plot_param, destination)
        folder = _folder(temporary, data.scenario_name)
        exports = {
            path.name: read_artifact(path) for path in sorted(folder.iterdir())
            if _EXPORT_NAME.fullmatch(path.name)
        }
        for name, content in exports.items():
            restore_artifact(destination / name, content)
        payload = _capture(data, exports)
        if hashes() == digests:
            try:
                _validate(payload, data)
                state_digest(payload)
            except (ValueError, TypeError, AttributeError):
                return
            store.commit(spec, payload, replace=cached is not None)
