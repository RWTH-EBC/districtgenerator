# -*- coding: utf-8 -*-
"""
Tests of the pipe selection of the simple thermal network and of PIPE_SIZE_FALLBACK (compas, aix-heat-dev).
"""
import logging

import pandas as pd
import pytest

from districtgenerator.energy_systems.heating_network import select_pipe
from districtgenerator.settings.defaults import HeatGridConfig

PIPES = pd.DataFrame({"Nominal diameter (DN)": [50, 100, 150],
                      "Outer diameter (pipe) (mm)": [60.3, 114.3, 168.3]})


def test_switch_is_off_by_default():
    assert HeatGridConfig().pipe_size_fallback is False


@pytest.mark.parametrize("diameter, expected", [(10, 50), (50, 50), (51, 100), (149.5, 150)])
def test_smallest_sufficient_pipe(diameter, expected):
    assert select_pipe(PIPES, diameter, "heating network dist")["Nominal diameter (DN)"] == expected


def test_too_large_diameter_raises_without_fallback():
    with pytest.raises(ValueError, match="No pipe large enough for heating network dist: DN 180"):
        select_pipe(PIPES, 180, "heating network dist")


def test_too_large_diameter_uses_largest_pipe_with_fallback(caplog):
    with caplog.at_level(logging.WARNING, logger="districtgenerator.energy_systems.heating_network"):
        pipe = select_pipe(PIPES, 180, "heating network dist", fallback=True)
    assert pipe["Nominal diameter (DN)"] == 150
    assert "required DN 180 exceeds the largest pipe" in caplog.text
