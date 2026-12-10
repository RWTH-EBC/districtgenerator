"""Design and evaluate the G20 district and export its energy certificate."""

from pathlib import Path

from districtgenerator.classes import Datahandler
from districtgenerator.functions.e8_checkpoint import E8CheckpointStore, writer_lock
from districtgenerator.functions.e8_pdf_checkpoint import export_certificate
from districtgenerator.functions.ehdo_local_appsi import local_mode, local_mode_override


def example8_scenario_evaluation(
    *,
    industry_settings: dict[str, str] | None = None,
    checkpoint_dir: Path | None = None,
    ehdo_solver_mode: str | None = None,
):
    """Run e8 with optional checkpoints and a per-run local EHDO solver choice."""
    with local_mode_override(ehdo_solver_mode):
        if ehdo_solver_mode == "lp-checkpoint" and local_mode() == "lp-checkpoint" and checkpoint_dir is None:
            raise ValueError("ehdo_solver_mode='lp-checkpoint' requires checkpoint_dir")
        return _run_scenario(industry_settings, checkpoint_dir)


def _run_scenario(industry_settings, checkpoint_dir):
    # Initialize District
    data = Datahandler(scenario_name = "district_F_seed_1_buildings_30_industrie_G20", env_path=".env.CONFIG.PAPER")

    if data.pyomo_config["solver_name"] == "gurobi":
        data.pyomo_config["solver_options"] = {
            **data.pyomo_config["solver_options"],
            "threads": 12,
        }

    # We directly generate a complete district.
    # This includes the use of the EHDO tool to obtain an optimized energy central for neighborhoods.
    # EHDO is a tool for planning and designing complex energy systems.
    # Its key feature is the coupling of different sectors (e.g., electricity, heating, cooling).
    # In the early planning phases of energy supply concepts for neighborhoods,
    # the tool provides an initial assessment of the optimal system configuration, sizing,
    # and economic efficiency.
    # As input, EHDO requires data on energy demands and location (weather),
    # which are provided directly from the output of the district generator.
    # Additional information about the technologies to be considered for the dimensioning
    # of the energy central and the economic parameters are read from additional
    # .csv and .json data sources.

    topology_option = data.heat_grid_data["topology_option"]
    if industry_settings is not None:
        data.heat_grid_data["industrial_mode_settings"] = industry_settings.copy()

    if checkpoint_dir is None:
        return _evaluate(data, topology_option)

    scenario = data.scenario_name
    if not isinstance(scenario, str):
        raise ValueError("An e8 scenario name is required for checkpoints")
    store = E8CheckpointStore(checkpoint_dir, scenario)
    scratch_lock = Path.cwd() / "optimization_results" / ".e8-writer"
    with writer_lock(scratch_lock), store.writer():
        data._e8_checkpoint_store = store
        try:
            return _evaluate(data, topology_option)
        finally:
            del data._e8_checkpoint_store


def _evaluate(data, topology_option):
    data.generateDistrictComplete(calcUserProfiles=False, saveUserProfiles=False, topology_option = topology_option, gen_cars=True)

    if getattr(data, "industry_optimization", None) is not None:
        capacities = data.centralDevices.get("capacities", {})

        print("\n[WH1-CHECK] Auslegung der Industrie-Wärmepumpe:")
        print(
            "  Ausgelegte Leistung [kW]:",
            capacities.get("industry_hp_capacity_kW", "NICHT VORHANDEN")
        )
        print(
            "  Jährliche Kapazitätskosten [EUR/a]:",
            capacities.get("industry_hp_annuity_EUR_a", "NICHT VORHANDEN")
        )

    # Calculation of the devices' optimal operation
    data.optimizationClusters()

    #if (
    #        data.heat_grid_data.get("heatgrid_generation") == "4G"
    #        and getattr(data, "industry_optimization", None) is not None
    #):
    #    pruefe_industrie_optimierung(data)

    # Calculation of the key performance indicators using the devices' operation profiles of clustered time periods
    data.calculateKPIs()

    # Create a certificate (PDF) which summarizes the district parameters and calculated KPIs
    if data.KPIs is None:
        raise RuntimeError("Scenario evaluation did not create KPI results.")
    export_certificate(data)
    print("Congratulations! You calculated an optimized device operation for the selected neighborhood!")
    return data


if __name__ == '__main__':
    # None uses the run configuration. Set one of: "legacy", "lp-checkpoint",
    # "standard", "sampled", "strict". The LP checkpoint mode requires a directory.
    data = example8_scenario_evaluation(
        ehdo_solver_mode="legacy",
        checkpoint_dir=None,  # Example: Path("optimization_results/e8_checkpoints")
    )


