"""
Reuse of saved demand profiles (compas, aix-heat-dev).

- ``allow_hybrid``: buildings whose profiles are already in the demands folder are loaded, the others calculated.
- ``user_profiles_path``: the user profiles (occupancy, electricity, DHW, gains, cars, flats, occupants) of
  residential buildings are taken from a base run, e.g. another retrofit variant of the same district; heating
  and cooling are calculated with the current envelope.

Buildings are matched by the ``gmlId`` stored in ``<name>_static.csv`` (the ``id`` if the scenario has no gmlId),
because the file names depend on the order of the buildings in the scenario, which can change between runs.
"""
import logging
import os

import numpy as np
import pandas as pd

from districtgenerator.file_io import profile_store

logger = logging.getLogger(__name__)

STATIC_SUFFIX = "_static.csv"
# Suffixes of the parts of mixed buildings (see buildings/typology/mixed_use.py) and their mixed_role
MIXED_PART_SUFFIXES = {"main": "_Main", "secondary": "_Secondary"}
RESIDENTIAL_TYPES = ("SFH", "TH", "MFH", "AB")


def building_identity(features):
    """Identity of a building as stored in the gmlId column of its static file: the gmlId, otherwise the id."""
    gml_id = features.get("gmlId")
    if gml_id is None or (isinstance(gml_id, float) and np.isnan(gml_id)) or str(gml_id).strip() == "":
        return str(features.get("id"))
    return str(gml_id)


def mixed_part(features):
    """'main' or 'secondary' for a part of a mixed building, '' otherwise."""
    role = features.get("mixed_role", "")
    return role if role in MIXED_PART_SUFFIXES else ""


def static_file(path, name):
    """Path of the static file of a building."""
    return os.path.join(path, f"{name}{STATIC_SUFFIX}")


def read_static_identity(static_path):
    """
    Identity (gmlId column) stored in a static file.

    Returns
    -------
    str or None
        None if the file is missing or unreadable or has no gmlId (files of older runs); such files are
        accepted without check.
    """
    try:
        df = pd.read_csv(static_path, sep=";", dtype=str)
    except (OSError, ValueError, pd.errors.ParserError):
        return None
    if "gmlId" not in df.columns or df.empty or pd.isna(df["gmlId"].iloc[0]):
        return None
    return df["gmlId"].iloc[0]


def _part_of_name(name):
    """Mixed part encoded in a profile name ('main', 'secondary' or '')."""
    for role, suffix in MIXED_PART_SUFFIXES.items():
        if name.endswith(suffix):
            return role
    return ""


def map_profiles(path):
    """
    Profiles of a base run by building identity.

    Parameters
    ----------
    path : str
        Demands folder of the base run.

    Returns
    -------
    dict
        ``{(identity, mixed part): profile name}`` for all static files with a gmlId. Parts of mixed buildings
        and the combined building share the gmlId, so the part is part of the key. Empty if the folder is missing.
    """
    mapping = {}
    if not path or not os.path.isdir(path):
        return mapping
    for file_name in sorted(os.listdir(path)):
        if not file_name.endswith(STATIC_SUFFIX):
            continue
        name = file_name[:-len(STATIC_SUFFIX)]
        identity = read_static_identity(os.path.join(path, file_name))
        if identity is not None:
            mapping[(identity, _part_of_name(name))] = name
    return mapping


def check_loaded_files(building, path, scenario_name=None):
    """
    Stop if the saved files of a building belong to another building (pure load mode, no recalculation possible).

    Raises
    ------
    ValueError
        If the gmlId in the static file differs from the identity of the building.
    """
    stored = read_static_identity(static_file(path, building["unique_name"]))
    identity = building_identity(building["buildingFeatures"])
    if stored is not None and stored != identity:
        raise ValueError(f"District {scenario_name}: the files of building {building['unique_name']} belong to "
                         f"gmlId {stored}, but the building has gmlId {identity}. Recalculate the demands "
                         f"(calcUserProfiles=True).")


def has_own_files(building, path):
    """
    True if the demands folder holds the files of this building (``allow_hybrid``).

    Files of another building with the same name (other order of the buildings) are not used; the building is
    then recalculated.
    """
    name = building["unique_name"]
    static_path = static_file(path, name)
    if not os.path.exists(static_path) or profile_store._existing_csv(
            os.path.join(path, f"{name}_timeseries.csv")) is None:
        return False
    stored = read_static_identity(static_path)
    identity = building_identity(building["buildingFeatures"])
    if stored is not None and stored != identity:
        logger.warning(f"Files of {name} belong to gmlId {stored}, not {identity}: recalculating this building.")
        return False
    return True


def base_profile_name(building, profiles_map):
    """
    Name of the base run profiles of a residential building, or None (not residential or not in the base run).
    """
    if building["buildingFeatures"]["building"] not in RESIDENTIAL_TYPES:
        # Lighting and appliances of non-residential buildings depend on the retrofit level: always recalculated
        return None
    features = building["buildingFeatures"]
    name = profiles_map.get((building_identity(features), mixed_part(features)))
    if name is None:
        logger.debug(f"No base user profiles for {building['unique_name']} "
                     f"(gmlId {building_identity(features)}): calculating them.")
    return name


def take_base_user_profiles(building, base_name, path, time_cfg, gen_cars):
    """
    Take the user profiles of a base run; the envelope values (heatload, bivalent, heatlimit) of the current
    building are kept.

    Returns
    -------
    bool
        False if the base profiles do not fit the time resolution; the caller calculates the profiles then.
    """
    (elec, dhw, dhw_minutely, occ, gains, ev_ondemand, ev_profile, ice_profile, nb_flats, nb_main_rooms, nb_occ,
     ev_capacity, _heatload, _bivalent, _heatlimit, car_profiles) = profile_store.load_profiles(
        base_name, path, time_cfg, gen_cars=gen_cars)

    expected_steps = int(time_cfg["dataLength"] / time_cfg["timeResolution"])
    if len(elec) != expected_steps:
        logger.warning(f"Base user profiles {base_name} have {len(elec)} time steps instead of {expected_steps}: "
                       f"calculating {building['unique_name']} instead.")
        return False

    user = building["user"]
    user.elec, user.dhw, user.dhw_minutely, user.occ, user.gains = elec, dhw, dhw_minutely, occ, gains
    user.EV_carcharging_ondemand, user.EV_carprofile, user.ice_carprofile = ev_ondemand, ev_profile, ice_profile
    user.nb_flats, user.nb_main_rooms = nb_flats, nb_main_rooms
    # Plain Python types, so that save_profiles can serialize them to JSON
    user.nb_occ = [int(x) for x in nb_occ]
    user.ev_capacity = [float(x) for x in ev_capacity]
    user.individual_car_profiles = car_profiles
    logger.debug(f"User profiles of {building['unique_name']} taken from base run ({base_name}).")
    return True
