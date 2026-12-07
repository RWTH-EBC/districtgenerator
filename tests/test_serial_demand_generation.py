# -*- coding: utf-8 -*-
"""
Tests of the serial demand generation (PARALLELIZATION=none).

Run with: python -m pytest tests/test_serial_demand_generation.py
"""
import tempfile
import threading
from concurrent.futures import as_completed

import numpy as np
import pandas as pd
import pytest

from districtgenerator.buildings.profiles.demand_generation import PARALLELIZATION_OPTIONS, SerialExecutor
from test_results import REFERENCE, RTOL_PROFILES, demand_profiles, run_example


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
    """With a random seed, the serial run gives the same demand profiles as the reference (process pool)."""
    with tempfile.TemporaryDirectory() as result_path:
        data = run_example("e5_generate_demands", "example5_generate_demands", result_path,
                           {"PARALLELIZATION": "none"})
    assert data.parallelization == "none"
    expected = pd.read_csv(REFERENCE / "e5_profiles.csv", index_col=0)
    actual = demand_profiles(data)
    assert list(actual.columns) == list(expected.columns)
    np.testing.assert_allclose(actual.to_numpy(dtype=float), expected.to_numpy(dtype=float),
                               rtol=RTOL_PROFILES, atol=1e-9)
