# -*- coding: utf-8 -*-
"""
The daily DHW volume follows the number of occupants; the occupancy profile only shapes the timing (#195).
"""
from unittest import mock

import numpy as np
import pytest

from districtgenerator.buildings.profiles import profiles as profiles_module
from districtgenerator.buildings.profiles.profiles import Profiles


class StopAfterCall(Exception):
    """Raised by the fake OpenDHW to stop after the arguments are recorded."""


def profiles(building, number_occupants, occ_profile):
    """Profiles object with only the attributes generate_dhw_profile needs (no richardsonpy / SIA data)."""
    p = Profiles.__new__(Profiles)
    p.building = building
    p.is_residential = building in {"SFH", "TH", "MFH", "AB"}
    p.number_occupants = number_occupants
    p.number_occupants_building = number_occupants
    p.initial_day = 0
    p.nb_days = 365
    p.time_resolution = 3600
    p.occ_profile = occ_profile
    p.occ_profile_building = occ_profile
    return p


def opendhw_arguments(p):
    """Keyword arguments of the OpenDHW call of generate_dhw_profile."""
    fake = mock.Mock(side_effect=StopAfterCall)
    with mock.patch.object(profiles_module.OpenDHW, "generate_dhw_profile", fake), pytest.raises(Exception):
        p.generate_dhw_profile(building={"buildingFeatures": {"mean_drawoff_dhw": 40}}, holidays=[])
    return fake.call_args.kwargs


@pytest.mark.parametrize("building", ["SFH", "MFH", "OB"])
def test_volume_follows_number_of_occupants_not_mean_presence(building):
    # 4 occupants, present 70 % of the time on average
    occ_profile = np.tile(np.r_[np.full(17, 4.0), np.full(7, 0.0)], 365) * 0.7 / (17 / 24)
    kwargs = opendhw_arguments(profiles(building, 4, occ_profile))

    assert kwargs["occupancy"] == 4
    assert kwargs["mean_drawoff_vol_per_day"] == 40
    # the profile is still passed to OpenDHW for the timing of the draw-offs
    assert kwargs["occupancy_profile"] is not None
    assert len(kwargs["occupancy_profile"]) == 365 * 24 * 60


def test_without_profile_number_of_occupants():
    kwargs = opendhw_arguments(profiles("SFH", 3, None))
    assert kwargs["occupancy"] == 3
    assert kwargs["occupancy_profile"] is None


def test_unoccupied_building_has_no_dhw():
    p = profiles("SFH", 2, np.zeros(8760))
    with mock.patch.object(profiles_module.OpenDHW, "generate_dhw_profile") as fake:
        result = p.generate_dhw_profile(building={"buildingFeatures": {"mean_drawoff_dhw": 40}}, holidays=[])
    fake.assert_not_called()
    assert not result["dhw_power_timeseries_W"].any() and len(result["dhw_power_timeseries_W"]) == 8760
