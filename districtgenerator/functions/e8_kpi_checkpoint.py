"""Typed scientific KPI state for e8, independent of presentation settings."""

import sys
from importlib.metadata import version
from pathlib import Path

import numpy as np

from districtgenerator.functions.e8_checkpoint import (
    StageSpec,
    file_digest,
    state_digest,
)
from districtgenerator.functions.e8_checkpoint_state import lookup

_KPI_FIELDS = (
    "W_dem_GCP_year",
    "W_dem_buildings_year",
    "W_inj_GCP_year",
    "W_inj_buildings_year",
    "annual_fixed_costs_central",
    "annual_fixed_costs_central_unsubsidized",
    "annual_fixed_costs_decentral",
    "annual_fixed_costs_decentral_unsubsidized",
    "avg_co2_emissions",
    "avg_operationCosts",
    "biomass_year",
    "biomethane_year",
    "central_individual_devices_annualized_cost",
    "co2emissions",
    "dcf_year",
    "decentral_individual_devices_annualized_cost",
    "demandCoverFactor",
    "detailed_costs_year",
    "districtHeat_year",
    "el_dem_buildings",
    "el_dem_eh",
    "el_inj_buildings",
    "el_inj_eh",
    "energy_autonomy",
    "energy_autonomy_year",
    "gas_year",
    "gasoline_costs",
    "hydrogen_year",
    "industry_kpis_enabled",
    "industry_kpis_static",
    "industry_kpis_year",
    "lcoh_year_building",
    "lcoh_year_eh",
    "oil_year",
    "operationCosts",
    "peakDemand",
    "peakInjection",
    "peakToValley",
    "residualLoad",
    "scf_year",
    "sum_res_inj",
    "sum_res_load",
    "supplyCoverFactor",
    "total_EV_demand",
    "total_EV_peak",
    "total_ICE_fuel_liters",
    "total_W_dem_GCP",
    "total_W_dem_buildings",
    "total_W_inj_GCP",
    "total_W_inj_buildings",
    "total_area_mixed",
    "total_biomass",
    "total_biomethane",
    "total_co2_all",
    "total_co2_biom",
    "total_co2_biomethane",
    "total_co2_dem_grid",
    "total_co2_district_heat",
    "total_co2_gas",
    "total_co2_hydrogen",
    "total_co2_oil",
    "total_co2_waste",
    "total_cooling_demand",
    "total_cooling_peak",
    "total_dhw_demand",
    "total_dhw_peak",
    "total_districtHeat",
    "total_electricity_demand",
    "total_electricity_peak",
    "total_gas",
    "total_heat_peak",
    "total_heating_demand",
    "total_hydrogen",
    "total_oil",
    "total_operation_costs",
    "total_waste",
    "totalarea_non_residential",
    "totalarea_residential",
    "totalcoolingload",
    "totalheatload",
    "totalnumberflats",
    "totalnumberocc",
    "waste_year",
)
_COVER_FACTORS = ("dcf_year", "scf_year")
_YEAR_SERIES = ("sum_res_load", "sum_res_inj", "residualLoad", "operationCosts", "co2emissions",
                "detailed_costs_year", "energy_autonomy_year", "lcoh_year_building", "lcoh_year_eh")
_USER_FIELDS = ("elec", "dhw", "heat", "cooling", "ice_carprofile", "EV_carprofile", "ev_capacity",
                "elec_cluster", "nb_units", "nb_occ", "nb_res_flats", "nb_res_occ", "net_building_demand")


def _dependencies(data):
    industry = getattr(data, "industry_optimization", None)
    return {
        "operation": state_digest(data.resultsOptimization),
        "district": state_digest([
            {
                "name": building["unique_name"],
                "features": {key: building["buildingFeatures"][key] for key in ("heater", "area", "building")},
                "capacities": building["capacities"],
                "heatload_W": building["envelope"].heatload,
                "heating_curve": getattr(building["envelope"], "heating_curve", None),
                "profiles_and_use": {key: getattr(building["user"], key, None) for key in _USER_FIELDS},
            }
            for building in data.district
        ]),
        "central": state_digest((data.centralDevices.get("capacities", {}), data.central_device_data)),
        "scenario": state_digest((data.building_dict, data.scenario[
            ["id", "heater", "f_PV1", "f_PV2", "f_STC", "f_BAT"]
        ].to_dict(orient="split"))),
        "economics_and_sizing": state_digest((data.ecoData, data.all_sim_ecoData,
                                              data.decentral_device_data, data.physics)),
        "network": state_digest((data.heat_grid_data, None if industry is None else industry["source_input"])),
        "periods": state_digest((data.time, data.clusters, data.clusterWeights, data.clusterAssignments)),
    }


def kpi_state(kpis):
    """Use numeric arrays to preserve undefined scalar coverage ratios."""
    state = {key: getattr(kpis, key) for key in vars(kpis) if key in _KPI_FIELDS}
    for key in _COVER_FACTORS:
        state[key] = {year: np.asarray(value) for year, value in state[key].items()}
    return state


def _valid(state, data):
    if not isinstance(state, dict) or set(state) != set(_KPI_FIELDS):
        return False
    years = set(data.ecoData["interpolation_points"])
    if any(not isinstance(state[field], dict) or set(state[field]) != years for field in _YEAR_SERIES):
        return False
    if any(not isinstance(state[key], dict) or set(state[key]) != years
           or any(not isinstance(value, np.ndarray) or value.shape != () or value.dtype.kind != "f"
                  for value in state[key].values())
           for key in _COVER_FACTORS):
        return False
    shape = (len(data.clusters), data.time["clusterLength"] // data.time["timeResolution"])
    return all(isinstance(array, np.ndarray) and array.shape == shape
               for field in _YEAR_SERIES[:3] for array in state[field].values())


def run_kpis(data, kpi_class):
    """Restore a live KPI instance and bind its process-local scientific inputs."""
    store = data._e8_checkpoint_store
    source_root = Path(__file__).resolve().parents[1]
    sources = ("classes/KPIs.py", "functions/e8_kpi_checkpoint.py")
    try:
        inputs = _dependencies(data)
    except (ValueError, KeyError, TypeError):
        data.KPIs = kpi_class(data)
        data.KPIs.calculateAllKPIs(data)
        return
    spec = StageSpec(
        "kpi_science", inputs,
        {"python": list(sys.version_info[:3]), "runtime": {name: version(name) for name in ("numpy", "pandas")}},
        {name: file_digest(source_root / name) for name in sources},
    )
    cached = lookup(store, spec)
    if cached is not None and _valid(cached.payload, data):
        kpis = kpi_class.__new__(kpi_class)
        kpis._bind_inputs(data)
        for key, value in cached.payload.items():
            if key in _COVER_FACTORS:
                value = {year: ratio[()] for year, ratio in value.items()}
            setattr(kpis, key, value)
    else:
        kpis = kpi_class(data)
        kpis.calculateAllKPIs(data, save=False)
        if set(vars(kpis)) == set(_KPI_FIELDS) | {"inputData"}:
            state = kpi_state(kpis)
            if _valid(state, data):
                try:
                    state_digest(state)
                except (ValueError, TypeError):
                    pass
                else:
                    store.commit(spec, state, replace=cached is not None)
    data.KPIs = kpis
    kpis.saveKPIs(
        scenario_name=data.scenario_name, result_path=data.resultPath,
        buildings=data.district, file_format=data.report_config["kpi_save_type"],
    )
