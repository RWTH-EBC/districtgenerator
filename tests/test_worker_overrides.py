# -*- coding: utf-8 -*-
"""
Tests of the arguments max_workers, flat_max_workers and fast_el_profiles of generateDistrictComplete (#191).

Explicit values override the config, None keeps the values from the config.
Run with: python -m pytest tests/test_worker_overrides.py
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from districtgenerator.buildings.profiles import demand_generation
from districtgenerator.datahandler import Datahandler

STEPS = ("generateEnvironment", "initializeBuildings", "generateBuildings", "generateDemands",
         "designDecentralDevices", "prepareClusteringInputs")


def run_complete(fast_el_profiles_config=False, **kwargs):
    """
    Run generateDistrictComplete with all steps mocked.

    Returns the Datahandler, the mock of generateDemands and the value of fast_el_profiles
    at the time generateBuildings was called.
    """
    data = Datahandler.__new__(Datahandler)  # no config files needed
    data.design_energy_hub = False
    data.district = []
    data.fast_el_profiles = fast_el_profiles_config
    mocks = {name: MagicMock() for name in STEPS}
    seen = {}
    mocks["generateBuildings"].side_effect = lambda: seen.setdefault("fast", data.fast_el_profiles)
    with patch.multiple(data, **mocks, create=True), \
            patch("districtgenerator.datahandler.heating_network.has_thermal_grid", return_value=False):
        data.generateDistrictComplete(**kwargs)
    return data, mocks["generateDemands"], seen["fast"]


def test_complete_passes_worker_numbers():
    _, generate_demands, _ = run_complete(max_workers=2, flat_max_workers=3)
    kwargs = generate_demands.call_args.kwargs
    assert kwargs["max_workers"] == 2
    assert kwargs["flat_max_workers"] == 3


def test_complete_defaults_keep_config():
    data, generate_demands, fast = run_complete(fast_el_profiles_config=True)
    kwargs = generate_demands.call_args.kwargs
    assert kwargs["max_workers"] is None
    assert kwargs["flat_max_workers"] is None
    assert fast is True
    assert data.fast_el_profiles is True


@pytest.mark.parametrize("config, value", [(False, True), (True, False)])
def test_complete_fast_el_profiles_overrides_config(config, value):
    """The override is set before the users are created in generateBuildings."""
    data, _, fast = run_complete(fast_el_profiles_config=config, fast_el_profiles=value)
    assert fast is value
    assert data.fast_el_profiles is value


def run_generate_demands(**kwargs):
    """Run generate_demands for an empty district; return the worker context and the executor mock."""
    data = SimpleNamespace(district=[], building_max_workers=4, flat_max_workers=4, flat_parallelization="threading",
                           parallelization="threading", fast_el_profiles=False, save_progress=lambda: None)
    context = {"flat_max_workers": data.flat_max_workers}
    with patch.object(demand_generation, "demand_context", return_value=context), \
            patch.object(demand_generation, "ThreadPoolExecutor") as executor, \
            patch.object(demand_generation.mixed_use, "combine_mixed_building_demands"):
        demand_generation.generate_demands(data, **kwargs)
    return context, executor


def test_generate_demands_uses_config_without_arguments():
    context, executor = run_generate_demands()
    assert executor.call_args.kwargs["max_workers"] == 4
    assert context["flat_max_workers"] == 4


def test_generate_demands_overrides_config():
    context, executor = run_generate_demands(max_workers=2, flat_max_workers=3)
    assert executor.call_args.kwargs["max_workers"] == 2
    assert context["flat_max_workers"] == 3
