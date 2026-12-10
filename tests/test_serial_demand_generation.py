# -*- coding: utf-8 -*-
"""
Tests of the serial demand generation (PARALLELIZATION=none).

Run with: python -m pytest tests/test_serial_demand_generation.py
"""
import os
import tempfile
import threading
from concurrent.futures import as_completed
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

from districtgenerator import Datahandler
from districtgenerator.buildings.profiles.demand_generation import PARALLELIZATION_OPTIONS, SerialExecutor
from districtgenerator.utilities.log import reset_logging
from test_results import OVERRIDES, REFERENCE, RTOL_PROFILES, SCENARIOS, TEST_DATA, demand_profiles

#: Building of the e5 scenario that is generated serially: the SFH with one flat is the fastest one
BUILDING_ID = 0


def test_serial_executor_runs_in_calling_thread():
    calls = []
    with SerialExecutor() as executor:
        futures = [executor.submit(lambda x: calls.append(threading.current_thread()) or x * 2, x) for x in (1, 2, 3)]
        results = sorted(future.result() for future in as_completed(futures))
    assert results == [2, 4, 6]
    assert calls == [threading.current_thread()] * 3


def test_serial_executor_raises_worker_errors_on_result():
    def fail():
        raise ValueError("worker failed")

    future = SerialExecutor().submit(fail)
    with pytest.raises(ValueError, match="worker failed"):
        future.result()


def test_none_is_an_option():
    assert "none" in PARALLELIZATION_OPTIONS


def test_e5_serial_matches_reference():
    """The serial run gives the reference profiles (process pool) of one building of the e5 scenario.

    The seeds are derived per building id, so one building alone gives the same profiles as in the whole district.
    Only one building is generated to keep the test short.
    """
    scenario = pd.read_csv(SCENARIOS / "example_decentral.csv", sep=";")
    with tempfile.TemporaryDirectory() as tmp:
        scenario[scenario["id"] == BUILDING_ID].to_csv(Path(tmp) / "serial_one_building.csv", sep=";", index=False)
        try:
            with patch.dict(os.environ, {**OVERRIDES, "PARALLELIZATION": "none"}):
                data = Datahandler(scenario_name="serial_one_building", resultPath=str(Path(tmp) / "results"),
                                   scenario_file_path=tmp, env_path=str(TEST_DATA / ".env.CONFIG.TEST"))
                data.generateEnvironment()
                data.initializeBuildings()
                data.generateBuildings()
                data.generateDemands(calcUserProfiles=True, saveUserProfiles=False)
        finally:
            reset_logging()  # Close log files, otherwise Windows cannot delete the temporary folder
    assert data.parallelization == "none"
    actual = demand_profiles(data)
    expected = pd.read_csv(REFERENCE / "e5_profiles.csv", index_col=0)
    expected = expected[[column for column in expected.columns if column.startswith(f"{BUILDING_ID}_")]]
    assert list(actual.columns) == list(expected.columns)
    np.testing.assert_allclose(actual.to_numpy(dtype=float), expected.to_numpy(dtype=float),
                               rtol=RTOL_PROFILES, atol=1e-9)
