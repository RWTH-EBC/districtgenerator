"""
Saving and loading of generated demand profiles as CSV files.

Each building is stored in up to three files in the demands folder: hourly time series,
minutely DHW time series (optional) and static values such as design loads.

Time series are rounded to 3 decimals. With ``compress=True`` they are written gzip-compressed
(``*.csv.gz``); loading accepts both formats and prefers the compressed file.
"""
import json
import logging
import os

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

#: Naming of buildings and profile files (setting ``PROFILE_NAMES``)
PROFILE_NAMES_SCENARIO = "scenario"  # <scenario>_<id>_<type>, generation files decentralPV_<name>.csv
PROFILE_NAMES_SHORT = "short"        # <id>_<type>, generation files <name>_generationPV.csv
PROFILE_NAMES = (PROFILE_NAMES_SCENARIO, PROFILE_NAMES_SHORT)

#: Columns of the scenario file that are copied into the static file to identify the building
STATIC_ID_COLUMNS = ("gmlId",)

#: Decimals of the saved time series
DECIMALS = 3
GZIP_OPTIONS = {"method": "gzip", "compresslevel": 6}


def building_name(scenario_name, bldg_id, building_type, profile_names=PROFILE_NAMES_SCENARIO, suffix=None):
    """
    Unique name of a building, also used as prefix of its profile files.

    Parameters
    ----------
    scenario_name : str
        Name of the scenario.
    bldg_id : int or str
        Building id from the scenario file.
    building_type : str
        Building type, e.g. 'SFH' or 'MFH+OB'.
    profile_names : str, optional
        'scenario' (default): '<scenario>_<id>_<type>'; 'short': '<id>_<type>'.
    suffix : str, optional
        Appended with '_', e.g. 'Main' or 'Secondary' for the parts of mixed buildings.

    Returns
    -------
    str
    """
    if profile_names not in PROFILE_NAMES:
        raise ValueError(f"Unknown profile_names '{profile_names}', allowed: {PROFILE_NAMES}")
    name = f"{bldg_id}_{building_type}"
    if profile_names == PROFILE_NAMES_SCENARIO:
        name = f"{scenario_name}_{name}"
    if suffix:
        name = f"{name}_{suffix}"
    return name


def generation_file_name(name, kind, profile_names=PROFILE_NAMES_SCENARIO, compress=False):
    """
    File name of a decentral generation profile.

    Parameters
    ----------
    name : str
        Unique building name.
    kind : str
        'PV' or 'STC'.
    profile_names : str, optional
        'scenario' (default): 'decentral<kind>_<name>.csv'; 'short': '<name>_generation<kind>.csv'.
    compress : bool, optional
        Append '.gz' for gzip-compressed files.

    Returns
    -------
    str
    """
    if profile_names not in PROFILE_NAMES:
        raise ValueError(f"Unknown profile_names '{profile_names}', allowed: {PROFILE_NAMES}")
    if profile_names == PROFILE_NAMES_SHORT:
        file_name = f"{name}_generation{kind}.csv"
    else:
        file_name = f"decentral{kind}_{name}.csv"
    return file_name + (".gz" if compress else "")


def save_generation_profile(values, path, name, kind, profile_names=PROFILE_NAMES_SCENARIO, compress=False):
    """
    Save a decentral generation profile (one value per line) and remove the file in the other format.

    Parameters
    ----------
    values : array-like
        Generation profile in W.
    path : str
        Generation folder.
    name : str
        Unique building name.
    kind : str
        'PV' or 'STC'.
    profile_names : str, optional
        See :func:`generation_file_name`.
    compress : bool, optional
        Write a gzip-compressed file.

    Returns
    -------
    str
        Path of the written file.
    """
    os.makedirs(path, exist_ok=True)
    file_path = os.path.join(path, generation_file_name(name, kind, profile_names, compress))
    # np.savetxt compresses automatically because of the .gz suffix; np.loadtxt reads both formats
    np.savetxt(file_path, values, delimiter=';', fmt='%.2f')
    _remove_other_format(file_path)
    return file_path


def _remove_other_format(written_path):
    """
    Remove the file of the same profile in the other format (.csv <-> .csv.gz).

    Loading prefers the compressed file, so a stale .csv.gz next to a newly written .csv
    would otherwise be loaded instead of the new results.
    """
    other = written_path[:-3] if written_path.endswith(".gz") else written_path + ".gz"
    if os.path.exists(other):
        os.remove(other)


def _write_csv(df, path, compress=False):
    """Write a time series DataFrame rounded to DECIMALS, optionally compressed. Returns the written path."""
    file_path = path + (".gz" if compress else "")
    # Rounding instead of a fixed float_format: same precision, but no trailing zeros ("5.0" instead of "5.000")
    df.round(DECIMALS).to_csv(file_path, sep=';', index=False, compression=GZIP_OPTIONS if compress else None)
    _remove_other_format(file_path)
    return file_path


def _existing_csv(path):
    """Path of an existing CSV file: the compressed file if present, otherwise the plain file, otherwise None."""
    for candidate in (path + ".gz", path):
        if os.path.exists(candidate):
            return candidate
    return None


def _static_ids(building_features):
    """Values of STATIC_ID_COLUMNS that are given in the building features."""
    if building_features is None:
        return {}
    ids = {}
    for column in STATIC_ID_COLUMNS:
        value = building_features.get(column) if hasattr(building_features, "get") else None
        if value is not None and not (isinstance(value, float) and np.isnan(value)):
            ids[column] = value
    return ids


def save_profiles(name, elec, dhw, dhw_minutely, occ, gains, EV_carcharging_ondemand,
                           EV_carprofile, ev_capacity, ice_carprofile, nb_units,
                           nb_occ, heatload, bivalent, heatlimit, path, time_cfg,
                           individual_car_profiles=None, compress=False, save_minutely=True,
                           building_features=None):
    """
    Save profiles to csv. Used by the Datahandler and by worker processes.

    Parameters
    ----------
    name : string
        Unique building name.
    elec : list
        Hourly electricity demand in W.
    dhw : list
        Hourly domestic hot water demand in W.
    dhw_minutely : list
        Minutely domestic hot water demand in W.
    occ : list
        Hourly occupancy of persons.
    gains : list
        Hourly internal gains in W.
    EV_carcharging_ondemand : list
        Hourly on-demand EV charging profile in W.
    EV_carprofile : list
        Hourly electricity demand of EV in W.
    ev_capacity : list
        Battery capacities of EVs.
    ice_carprofile : list
        Hourly fuel consumption profile of ICE vehicles.
    nb_units : int
        Number of units (flats) in the building.
    nb_occ : list
        Number of occupants in the building.
    heatload : float
        Design heat load in W.
    bivalent : float
        Bivalent heat load in W.
    heatlimit : float
        Heat limit heat load in W.
    path : string
        Results path.
    time_cfg : dict
        Picklable subset of Datahandler.time (timeResolution, dataLength).
    individual_car_profiles : list, optional
        Per-vehicle profile data.
    compress : bool, optional
        Write the time series gzip-compressed (``*.csv.gz``). The default is False.
    save_minutely : bool, optional
        Write the minutely DHW time series. The default is True.
    building_features : dict or pandas.Series, optional
        Features of the building; the values of ``STATIC_ID_COLUMNS`` (e.g. ``gmlId``) are written into the
        static file if given.

    Returns
    -------
    None.
    """

    os.makedirs(path, exist_ok=True)

    time_resolution = time_cfg["timeResolution"]
    time_horizon = time_cfg["dataLength"]
    num_timesteps = int(time_horizon / time_resolution)

    # timeseries data points
    ts_dict = {
        'timestep': np.arange(num_timesteps) * (time_resolution / 3600),  # Index-Column (hour of the year)
        'elec': elec,
        'dhw': dhw,
        'occ': occ,
        'gains': gains,
        'EV_carprofile': EV_carprofile,
        'EV_carcharging_ondemand': EV_carcharging_ondemand,
        'ice_carprofile': ice_carprofile
    }

    car_info_list = []
    # Prepare individual car profiles for saving
    if individual_car_profiles is not None:
        for i, car in enumerate(individual_car_profiles):
            car_info_list.append({
                "car_id": car.get('car_id'),
                "type": car.get("type"),
                "location": car.get("location"),
                "battery_capacity_wh": car.get("battery_capacity_wh")
            })
            # Create Dataframes for the individual car profiles
            if car['consumption_profile_wh'] is not None:
                ts_dict[f'EV_demand_car_{i}'] = car['consumption_profile_wh']
            if car['on_demand_charging_profile_w'] is not None:
                ts_dict[f'EV_charging_car_{i}'] = car['on_demand_charging_profile_w']
            if car['fuel_profile_l'] is not None:
                ts_dict[f'ICE_fuel_car_{i}'] = car['fuel_profile_l']
            if car['availability_profile'] is not None:
                ts_dict[f'Car_availability_car_{i}'] = car['availability_profile']

    df_ts = pd.DataFrame(ts_dict)
    _write_csv(df_ts, os.path.join(path, f"{name}_timeseries.csv"), compress)

    # Singular Data points (static)
    static_dict = {
        'nb_units': [nb_units],
        'nb_occ': [json.dumps(list(nb_occ) if isinstance(nb_occ, (list, np.ndarray)) else [nb_occ])],
        'ev_capacity': [
            json.dumps(list(ev_capacity) if isinstance(ev_capacity, (list, np.ndarray)) else [ev_capacity])],
        'heatload': [heatload],
        'bivalent': [bivalent],
        'heatlimit': [heatlimit],
        'car_info': [json.dumps(car_info_list)]
    }
    static_dict.update({column: [value] for column, value in _static_ids(building_features).items()})

    df_static = pd.DataFrame(static_dict)
    df_static.to_csv(
        os.path.join(path, f"{name}_static.csv"),
        sep=';',
        index=False,
        float_format='%.3f'
    )

    # Minutely timeseries data points (currently only used for domestic hot water demand)
    if save_minutely and dhw_minutely is not None:
        ts_minutely_dict = {
            'timestep': np.arange(len(dhw_minutely)) * (1 / 60),  # Index-Column (hour of the year)
            'dhw_minutely': dhw_minutely
        }
        _write_csv(pd.DataFrame(ts_minutely_dict), os.path.join(path, f"{name}_timeseries_minutely.csv"), compress)


def save_heating_profile(heat, cooling, name, path, compress=False):
    """
    Save heating demand to csv. Standalone counterpart of
    Datahandler.saveHeatingProfile, usable inside a worker process.

    Parameters
    ----------
    heat : list
        Hourly heating demand in W.
    cooling : list
        Hourly cooling demand in W.
    name : string
        Unique building name.
    path : string
        Results path.
    compress : bool, optional
        Write the time series gzip-compressed (``*.csv.gz``). The default is False.

    Returns
    -------
    None.
    """
    ts_path = os.path.join(path, f"{name}_timeseries.csv")
    existing = _existing_csv(ts_path)
    df_ts = pd.read_csv(existing, sep=';') if existing is not None else pd.DataFrame()

    df_ts['heating'] = heat
    df_ts['cooling'] = cooling
    _write_csv(df_ts, ts_path, compress)


def load_profiles(name, path, time_cfg, gen_cars=True):
    """
    Load profiles from csv. Standalone counterpart of
    Datahandler.loadProfiles, usable inside a worker process.

    Parameters
    ----------
    name : string
        Unique building name.
    path : string
        Results path.
    time_cfg : dict
        Picklable subset of Datahandler.time (timeResolution, dataLength).
    gen_cars : bool, optional
        True to load car profiles, False to return zero profiles.

    Returns
    -------
    tuple
        Same layout as Datahandler.loadProfiles.

    Notes
    -----
    Time series are read from ``*.csv.gz`` if present, otherwise from ``*.csv``. The minutely DHW file is
    optional (see ``SAVE_MINUTELY_PROFILES``); without it, ``dhw_minutely`` is None. It is only needed for the
    DHW design with ``DHW_DESIGN=minutely``.
    """
    ts_path = os.path.join(path, f"{name}_timeseries.csv")
    static_path = os.path.join(path, f"{name}_static.csv")
    ts_minutely_path = os.path.join(path, f"{name}_timeseries_minutely.csv")

    error_msg = "Before loading profiles, please make sure to generate them first by setting calcUserProfiles to True in the generateDistrictComplete function. If you have already generated the profiles, please check if the files exist in the specified path."

    ts_file = _existing_csv(ts_path)
    if ts_file is None: raise FileNotFoundError(f"Timeseries file not found: {ts_path}(.gz) \n{error_msg}")
    if not os.path.exists(static_path): raise FileNotFoundError(f"Static file not found: {static_path} \n{error_msg}")

    df_ts = pd.read_csv(ts_file, sep=";")
    df_static = pd.read_csv(static_path, sep=";")

    elec = df_ts['elec'].to_numpy()
    dhw = df_ts['dhw'].to_numpy()
    occ = df_ts['occ'].to_numpy()
    gains = df_ts['gains'].to_numpy()

    ts_minutely_file = _existing_csv(ts_minutely_path)
    if ts_minutely_file is not None:
        dhw_minutely = pd.read_csv(ts_minutely_file, sep=";")['dhw_minutely'].to_numpy()
    else:
        logger.debug(f"No minutely DHW profile of {name} in {path}")
        dhw_minutely = None

    nb_flats = int(df_static['nb_units'].iloc[0])
    nb_main_rooms = nb_flats
    heatload = float(df_static['heatload'].iloc[0])
    bivalent = float(df_static['bivalent'].iloc[0])
    heatlimit = float(df_static['heatlimit'].iloc[0])

    nb_occ = np.array(json.loads(df_static['nb_occ'].iloc[0]))
    ev_capacity = np.array(json.loads(df_static['ev_capacity'].iloc[0]))
    car_info_list = json.loads(df_static['car_info'].iloc[0])

    # Load car profiles
    individual_car_profiles = []
    if gen_cars:  # Only load car profiles if cars are supposed to be generated
        EV_carprofile = df_ts['EV_carprofile'].to_numpy()
        EV_carcharging_ondemand = df_ts['EV_carcharging_ondemand'].to_numpy()
        ice_carprofile = df_ts['ice_carprofile'].to_numpy()

        for i, info in enumerate(car_info_list):
            car_profile = {
                'car_id': info['car_id'],
                'type': info['type'],
                'location': info['location'],
                'battery_capacity_wh': info['battery_capacity_wh'],
                'consumption_profile_wh': df_ts[
                    f'EV_demand_car_{i}'].to_numpy() if f'EV_demand_car_{i}' in df_ts.columns and not df_ts[
                    f'EV_demand_car_{i}'].isnull().all() else None,
                'on_demand_charging_profile_w': df_ts[
                    f'EV_charging_car_{i}'].to_numpy() if f'EV_charging_car_{i}' in df_ts.columns and not df_ts[
                    f'EV_charging_car_{i}'].isnull().all() else None,
                'fuel_profile_l': df_ts[
                    f'ICE_fuel_car_{i}'].to_numpy() if f'ICE_fuel_car_{i}' in df_ts.columns and not df_ts[
                    f'ICE_fuel_car_{i}'].isnull().all() else None,
                'availability_profile': df_ts[
                    f'Car_availability_car_{i}'].to_numpy() if f'Car_availability_car_{i}' in df_ts.columns and not
                df_ts[f'Car_availability_car_{i}'].isnull().all() else None
            }
            individual_car_profiles.append(car_profile)
    else:
        # if no cars are generated, return zero profiles
        length = int(time_cfg["dataLength"] / time_cfg["timeResolution"])
        EV_carprofile = np.zeros(length)
        EV_carcharging_ondemand = np.zeros(length)
        ice_carprofile = np.zeros(length)

    return (elec, dhw, dhw_minutely, occ, gains, EV_carcharging_ondemand, EV_carprofile, ice_carprofile,
            nb_flats, nb_main_rooms, nb_occ, ev_capacity, heatload, bivalent, heatlimit, individual_car_profiles)


def load_heating_profiles(name, path):
    """
    Load heating/cooling profiles from csv. Standalone counterpart of
    Datahandler.loadHeatingProfiles, usable inside a worker process.

    Parameters
    ----------
    name : string
        Unique building name.
    path : string
        Results path.

    Returns
    -------
    tuple of np.ndarray
        (heat, cooling)
    """
    ts_path = os.path.join(path, f"{name}_timeseries.csv")
    ts_file = _existing_csv(ts_path)
    if ts_file is None:
        raise FileNotFoundError(f"Timeseries file not found: {ts_path}(.gz)")
    df_ts = pd.read_csv(ts_file, sep=";")
    return df_ts['heating'].to_numpy(), df_ts['cooling'].to_numpy()
