"""Independent road-topology and hydraulic checkpoints for e8."""

import re
import sys
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

import matplotlib

from districtgenerator.functions.e8_checkpoint import (
    StageSpec,
    _regular,
    file_digest,
    read_artifact,
    restore_artifact,
    state_digest,
)
from districtgenerator.functions.e8_checkpoint_state import lookup

_COMPARISON = "vergleich_stuetzjahre_gegen_jahr_0.json"
_MAPS = (
    "pipeline_velocity_postopt", "pipeline_pressure_gradient_postopt",
    "pipeline_energy_density_postopt", "pipeline_heat_loss_density_postopt",
    "pipeline_flow_reversal_postopt", "industrie_und_pumpen_postopt",
    "beispielwoche_industrie_pumpen",
)
_YEAR_FILES = ("rohrwerte_postopt.csv", "jahresuebersicht_postopt.json") + tuple(
    f"{stem}.{extension}" for stem in _MAPS for extension in ("png", "svg")
)


def run_hydraulics(data, calculate):
    """Run after all operating units have passed their existing verification."""
    store = getattr(data, "_e8_checkpoint_store", None)
    if (store is None or getattr(data, "heat_grid_data", {}).get("heatgrid_generation") != "4G"
            or not isinstance(getattr(data, "industry_optimization", None), dict)):
        calculate(data)
        return

    years = sorted(int(year) for year in data.resultsOptimization)
    destination = (Path(data.resultPath) / "network" /
                   f"{data.scenario_name}_road_2leiter_industrie" / "nach_betriebsoptimierung")
    param = data._industry_network_plot_param
    dependencies = {
        "operation": state_digest({
            year: {cluster: result["industrial_wh"] for cluster, result in clusters.items()}
            for year, clusters in data.resultsOptimization.items()
        }),
        "network": state_digest({
            "pipe_parameters": {field: param[field] for field in (
                "building_massflow_HX", "heat_loss_substation", "pipe_dict", "Q_by_node",
            )},
            "grid": {field: data.heat_grid_data.get(field) for field in (
                "fluid", "pump", "dp_substation", "dp_energy_hub", "dp_industry",
                "pump_safety_factor", "k_soil", "T_supply_EH", "T_return_EH", "T_soil",
            )},
            "pipes": {key: {field: pipe.get(field) for field in (
                "from", "to", "from_pos", "to_pos", "length", "DN", "zeta",
            )} for key, pipe in data.pipeline.items()},
            "topology": data.pipeline_topology,
        }),
        "periods": state_digest((data.clusters, data.clusterWeights, data.time)),
    }
    source_dir = Path(__file__).parent
    spec = StageSpec(
        "hydraulic_postprocessing", dependencies,
        {
            "python": list(sys.version_info[:3]),
            "packages": {name: version(name) for name in ("numpy", "matplotlib", "networkx", "fluids")},
            "backend": matplotlib.get_backend(),
        },
        {name: file_digest(source_dir / name) for name in (
            Path(__file__).name, "heating_network_2leiter_industrie.py",
            "heating_network_2leiter.py",
        )},
    )

    def export_names(state):
        return {_COMPARISON} | {
            f"jahr_{year}/{name}" for year in years
            if state[year]["plots_created"] for name in _YEAR_FILES
        }

    def publish(payload):
        for name, content in payload["exports"].items():
            restore_artifact(destination / name, content)
        for year in years:
            if payload["years"][year]["plots_created"]:
                continue
            folder = destination / f"jahr_{year}"
            try:
                _regular(folder, directory=True)
            except FileNotFoundError:
                continue
            for name in _YEAR_FILES:
                path = folder / name
                try:
                    _regular(path)
                except FileNotFoundError:
                    continue
                path.unlink()
        data.industry_hydraulic_results = payload["years"]

    cached = lookup(store, spec)
    if cached is not None:
        payload = cached.payload
        if (set(payload["years"]) == set(years)
                and set(payload["exports"]) == export_names(payload["years"])):
            publish(payload)
            return

    with TemporaryDirectory(prefix=".hydraulics-", dir=store.root) as temporary:
        root = Path(temporary)
        state = {}
        calculate(data, output_root=root, result_sink=state)
        exports = {name: read_artifact(root / name) for name in sorted(export_names(state))}
        payload = {"years": state, "exports": exports}
        publish(payload)
        store.commit(spec, payload, replace=cached is not None)


def run_road_topology(data, calculate):
    directory = Path(data.scenario_file_path)
    geometry = directory / f"{data.scenario_name}.json"
    parameters = data.site["district_parameters"]
    district_type = parameters["district_type"]
    if not geometry.is_file() or not re.fullmatch(r"[a-zA-Z0-9_-]+", district_type):
        calculate()
        return

    connected = [(building["unique_name"], building["buildingFeatures"]["position"])
                 for building in data.district if building["buildingFeatures"]["heater"] in
                 ("heat_grid", "heat_grid_OEB", "heat_grid_BEB", "heat_grid_BHP")]
    suffix = f"road_{district_type}_buildings_{len(connected)}"
    names = (f"topology_{suffix}.json", f"pipeline_layout_{suffix}.png",
             f"pipeline_layout_{suffix}.svg")
    source_root = Path(__file__).resolve().parents[1]
    sources = (
        "classes/datahandler.py", "functions/design_network_with_road.py",
        f"functions/{Path(__file__).name}",
    )
    geometry_digest = file_digest(geometry)
    spec = StageSpec(
        "road_topology",
        {"geometry": geometry_digest, "ordered_connections": state_digest(connected)},
        {
            "parameters": state_digest(parameters),
            "python": list(sys.version_info[:3]),
            "packages": {name: version(name) for name in ("numpy", "networkx", "shapely", "matplotlib")},
        },
        {name: file_digest(source_root / name) for name in sources},
    )
    store = data._e8_checkpoint_store
    cached = lookup(store, spec)
    if cached is not None and file_digest(geometry) == geometry_digest:
        state = cached.payload
        if set(state["exports"]) == set(names) and _valid_tree(state["nodes"], state["edges"]):
            for name in names:
                restore_artifact(directory / name, state["exports"][name])
            data.pipeline_nodes = state["nodes"]
            data.pipeline_topology = state["edges"]
            return

    calculate()
    if (file_digest(geometry) == geometry_digest and all((directory / name).is_file() for name in names)
            and _valid_tree(data.pipeline_nodes, data.pipeline_topology)):
        store.commit(spec, {
            "nodes": data.pipeline_nodes, "edges": data.pipeline_topology,
            "exports": {name: read_artifact(directory / name) for name in names},
        }, replace=cached is not None)


def _valid_tree(nodes, edges):
    """Check that the directed edge map covers each declared node exactly once."""
    if not isinstance(nodes, dict) or not isinstance(edges, dict) or "EH1" not in nodes:
        return False
    seen = set()
    remaining = ["EH1"]
    while remaining:
        node = remaining.pop()
        if node in seen or node not in nodes:
            return False
        seen.add(node)
        remaining.extend(edges.get(node, []))
    return seen == set(nodes) and set(edges) <= seen
