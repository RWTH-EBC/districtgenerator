# -*- coding: utf-8 -*-
"""
Tests of the reuse of saved demand profiles (file_io/profile_reuse.py, compas, aix-heat-dev):
allow_hybrid (load existing buildings, calculate the others) and user_profiles_path (user profiles of a base run).
"""
import logging
from types import SimpleNamespace

import numpy as np
import pytest

from districtgenerator.file_io import profile_reuse, profile_store

TIME_CFG = {"timeResolution": 3600, "dataLength": 24 * 3600}


def save(path, name, gml_id=None, steps=24, nb_units=2, nb_occ=(2, 3)):
    """Save a small set of profiles; gml_id=None writes a static file without gmlId (older runs)."""
    values = np.arange(steps, dtype=float)
    features = {"gmlId": gml_id} if gml_id is not None else None
    profile_store.save_profiles(name=name, elec=values + 1, dhw=values + 2, dhw_minutely=None, occ=values + 3,
                                gains=values + 4, EV_carcharging_ondemand=values * 0, EV_carprofile=values * 0,
                                ev_capacity=[0], ice_carprofile=values * 0, nb_units=nb_units, nb_occ=list(nb_occ),
                                heatload=1000.0, bivalent=500.0, heatlimit=300.0, path=str(path),
                                time_cfg={"timeResolution": 3600, "dataLength": steps * 3600},
                                save_minutely=False, building_features=features)
    profile_store.save_heating_profile(heat=values, cooling=values, name=name, path=str(path))


def building(name, building_type="MFH", **features):
    user = SimpleNamespace(elec=None, dhw=None, dhw_minutely=None, occ=None, gains=None, EV_carcharging_ondemand=None,
                           EV_carprofile=None, ice_carprofile=None, nb_flats=None, nb_main_rooms=None, nb_occ=None,
                           ev_capacity=None, individual_car_profiles=None)
    return {"unique_name": name, "buildingFeatures": {"id": 0, "building": building_type, **features}, "user": user}


# --- identity ---

@pytest.mark.parametrize("features, expected", [({"id": 3, "gmlId": "DENW_1"}, "DENW_1"), ({"id": 3}, "3"),
                                                ({"id": 3, "gmlId": float("nan")}, "3"), ({"id": 3, "gmlId": ""}, "3")])
def test_building_identity(features, expected):
    assert profile_reuse.building_identity(features) == expected


def test_map_profiles_separates_mixed_parts(tmp_path):
    save(tmp_path, "0_MFH+RETAIL", "DENW_1")
    save(tmp_path, "0_MFH_Main", "DENW_1")
    save(tmp_path, "0_RETAIL_Secondary", "DENW_1")
    save(tmp_path, "1_SFH", "DENW_2")
    save(tmp_path, "2_SFH")  # older file without gmlId: not mapped
    assert profile_reuse.map_profiles(str(tmp_path)) == {
        ("DENW_1", ""): "0_MFH+RETAIL", ("DENW_1", "main"): "0_MFH_Main",
        ("DENW_1", "secondary"): "0_RETAIL_Secondary", ("DENW_2", ""): "1_SFH"}


def test_map_profiles_missing_folder(tmp_path):
    assert profile_reuse.map_profiles(str(tmp_path / "missing")) == {}
    assert profile_reuse.map_profiles(None) == {}


# --- allow_hybrid ---

def test_has_own_files(tmp_path):
    save(tmp_path, "0_SFH", "DENW_1")
    assert profile_reuse.has_own_files(building("0_SFH", gmlId="DENW_1"), str(tmp_path))
    assert not profile_reuse.has_own_files(building("1_SFH", gmlId="DENW_1"), str(tmp_path))


def test_files_of_another_building_are_recalculated(tmp_path, caplog):
    save(tmp_path, "0_SFH", "DENW_1")
    with caplog.at_level(logging.WARNING, logger="districtgenerator.file_io.profile_reuse"):
        assert not profile_reuse.has_own_files(building("0_SFH", gmlId="DENW_9"), str(tmp_path))
    assert "belong to gmlId DENW_1, not DENW_9" in caplog.text


def test_files_without_gml_id_are_accepted(tmp_path):
    save(tmp_path, "0_SFH")
    assert profile_reuse.has_own_files(building("0_SFH", gmlId="DENW_1"), str(tmp_path))


def test_static_without_timeseries_is_not_used(tmp_path):
    save(tmp_path, "0_SFH", "DENW_1")
    (tmp_path / "0_SFH_timeseries.csv").unlink()
    assert not profile_reuse.has_own_files(building("0_SFH", gmlId="DENW_1"), str(tmp_path))


def test_pure_load_mode_refuses_files_of_another_building(tmp_path):
    save(tmp_path, "0_SFH", "DENW_1")
    profile_reuse.check_loaded_files(building("0_SFH", gmlId="DENW_1"), str(tmp_path), "zone")
    with pytest.raises(ValueError, match="belong to gmlId DENW_1, but the building has gmlId DENW_9"):
        profile_reuse.check_loaded_files(building("0_SFH", gmlId="DENW_9"), str(tmp_path), "zone")


# --- user profiles of a base run ---

def test_base_profile_name_residential_only(tmp_path):
    save(tmp_path, "5_MFH", "DENW_1")
    save(tmp_path, "6_OB", "DENW_2")
    profiles_map = profile_reuse.map_profiles(str(tmp_path))
    assert profile_reuse.base_profile_name(building("0_MFH", gmlId="DENW_1"), profiles_map) == "5_MFH"
    assert profile_reuse.base_profile_name(building("1_OB", "OB", gmlId="DENW_2"), profiles_map) is None
    assert profile_reuse.base_profile_name(building("2_MFH", gmlId="DENW_3"), profiles_map) is None


def test_base_profile_name_of_mixed_part(tmp_path):
    save(tmp_path, "0_MFH+RETAIL", "DENW_1")
    save(tmp_path, "0_MFH_Main", "DENW_1")
    profiles_map = profile_reuse.map_profiles(str(tmp_path))
    part = building("3_MFH_Main", gmlId="DENW_1", mixed_role="main")
    assert profile_reuse.base_profile_name(part, profiles_map) == "0_MFH_Main"


def test_take_base_user_profiles(tmp_path):
    save(tmp_path, "5_MFH", "DENW_1")
    target = building("0_MFH", gmlId="DENW_1")
    assert profile_reuse.take_base_user_profiles(target, "5_MFH", str(tmp_path), TIME_CFG, gen_cars=True)
    user = target["user"]
    np.testing.assert_allclose(user.elec, np.arange(24) + 1)
    np.testing.assert_allclose(user.occ, np.arange(24) + 3)
    assert user.nb_flats == 2
    assert user.nb_occ == [2, 3]


def test_base_profiles_with_other_resolution_are_not_taken(tmp_path, caplog):
    save(tmp_path, "5_MFH", "DENW_1", steps=48)
    target = building("0_MFH", gmlId="DENW_1")
    with caplog.at_level(logging.WARNING, logger="districtgenerator.file_io.profile_reuse"):
        assert not profile_reuse.take_base_user_profiles(target, "5_MFH", str(tmp_path), TIME_CFG, gen_cars=True)
    assert "48 time steps instead of 24" in caplog.text
    assert target["user"].elec is None
