# -*- coding: utf-8 -*-
"""
Tests for own profile folders (``demands_path``, ``generation_path``) and an already loaded configuration
(``global_config``) of the Datahandler.
"""
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pytest

import districtgenerator.datahandler as datahandler_module
from districtgenerator.buildings.profiles import demand_generation
from districtgenerator.datahandler import Datahandler
from districtgenerator.energy_systems import building_energy_system
from districtgenerator.settings.defaults import load_global_config

TEST_DATA = Path(__file__).parent / "results_data"
SCENARIOS = TEST_DATA / "scenarios"
TEST_ENV = TEST_DATA / ".env.CONFIG.TEST"
SCENARIO = "example_decentral"


def make_datahandler(result_path, **kwargs):
    """Create a Datahandler for the test scenario with its results in result_path."""
    kwargs.setdefault("env_path", str(TEST_ENV))
    return Datahandler(scenario_name=SCENARIO, resultPath=str(result_path),
                       scenario_file_path=str(SCENARIOS), **kwargs)


def test_default_profile_folders_are_in_result_folder(tmp_path):
    data = make_datahandler(tmp_path)

    assert data.demands_path == os.path.join(str(tmp_path), "demands")
    assert data.generation_path == os.path.join(str(tmp_path), "generation")


def test_own_profile_folders_are_used_as_given(tmp_path):
    demands = tmp_path / "own" / "demands_base" / "zone_1"
    generation = tmp_path / "own" / "generation_base__default" / "zone_1"

    data = make_datahandler(tmp_path / "results", demands_path=demands, generation_path=generation)

    assert data.demands_path == str(demands)
    assert data.generation_path == str(generation)
    # The result folder itself is not changed
    assert data.resultPath == str(tmp_path / "results")


def test_demand_workers_use_demands_path(tmp_path):
    demands = tmp_path / "own_demands"
    data = make_datahandler(tmp_path, demands_path=demands)

    assert demand_generation.demand_context(data)["demands_path"] == str(demands)


def test_global_config_replaces_env_file(tmp_path):
    config = load_global_config(str(TEST_ENV))
    config.scenario.fast_el_profiles = True
    config.scenario.random_seed = 7

    # Neither the global config nor the scenario settings for logging may be read from a file again
    with patch.object(datahandler_module, "load_global_config", side_effect=AssertionError("config read")), \
            patch.object(datahandler_module, "Scenario", side_effect=AssertionError("scenario read")):
        data = make_datahandler(tmp_path, env_path=None, global_config=config)

    assert data.fast_el_profiles is True
    assert data.random_seed == 7


def test_without_global_config_env_file_is_read(tmp_path):
    with patch.object(datahandler_module, "load_global_config", wraps=load_global_config) as loader:
        make_datahandler(tmp_path)

    loader.assert_called_once()


def test_decentral_generation_profiles_are_saved_in_generation_path(tmp_path):
    generation = tmp_path / "own_generation"
    building = {
        "unique_name": "zone_1_0_SFH",
        "buildingFeatures": {"heater": "HP", "gamma_PV": 0, "f_PV1": 0.2, "f_PV2": 0.2, "f_STC": 0},
        "envelope": SimpleNamespace(A={"opaque": {"roof": 100.0}}),
        "user": SimpleNamespace(),
    }
    data = SimpleNamespace(district=[building], physics={}, decentral_device_data={}, design_building_data={},
                           time={}, site={}, resultPath=str(tmp_path / "results"),
                           generation_path=str(generation))
    profile = np.arange(4, dtype=float)

    with patch.object(building_energy_system, "BES") as bes, \
            patch.object(building_energy_system.technologies, "get_heating_candidates", return_value=[]), \
            patch.object(building_energy_system.technologies, "calc_pv_and_stc_profile",
                         return_value=(profile, 2 * profile)):
        bes.return_value.designECS.return_value = {}
        building_energy_system.design_decentral_devices(data, saveGenerationProfiles=True)

    assert sorted(os.listdir(generation)) == ["decentralPV_zone_1_0_SFH.csv", "decentralSTC_zone_1_0_SFH.csv"]
    assert not os.path.exists(os.path.join(data.resultPath, "generation"))
    np.testing.assert_allclose(np.loadtxt(generation / "decentralSTC_zone_1_0_SFH.csv"), 2 * profile)


@pytest.mark.parametrize("save", [True, False])
def test_central_generation_profiles_are_saved_in_generation_path(tmp_path, save):
    from districtgenerator.energy_systems import central_energy_system

    generation = tmp_path / "own_generation"
    profile = np.ones(3)
    capacities = {"PV_generation_uncl": profile, "STC_generation_uncl": profile, "WT_generation_uncl": profile}
    data = SimpleNamespace(resultPath=str(tmp_path / "results"), generation_path=str(generation))

    with patch.object(central_energy_system, "CES") as ces:
        ces.return_value.designCES.return_value = capacities
        central_energy_system.design_central_devices(data, saveGenerationProfiles=save)

    if save:
        assert sorted(os.listdir(generation)) == ["centralPV.csv", "centralSTC.csv", "centralWind.csv"]
    else:
        assert not generation.exists()
    assert not os.path.exists(os.path.join(data.resultPath, "generation"))
