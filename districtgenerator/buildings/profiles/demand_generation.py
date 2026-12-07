"""
Generation of the demand profiles of all buildings, sequentially, in threads or in processes.
"""
import contextlib
import logging
import multiprocessing as mp
import time
import warnings
from collections import Counter
from concurrent.futures import Future, ProcessPoolExecutor, ThreadPoolExecutor, as_completed

from districtgenerator.buildings import thermal
from districtgenerator.buildings.profiles.users import warm_up_fast_el_profiles
from districtgenerator.buildings.typology import mixed_use
from districtgenerator.file_io import profile_reuse, profile_store
from districtgenerator.utilities.log import progress_bar, progress_level, worker_logging
from districtgenerator.utilities.randomness import seeded_demand_worker

logger = logging.getLogger(__name__)

#: Values of PARALLELIZATION for the demand generation of the buildings
PARALLELIZATION_OPTIONS = ("multiprocessing", "threading", "none")


class SerialExecutor:
    """
    Executor without pool: ``submit`` runs the function at once in the calling thread.

    Same interface as ``ProcessPoolExecutor``/``ThreadPoolExecutor`` (context manager, ``submit`` returning a
    finished ``Future``), so the demand generation uses the same code for all PARALLELIZATION options. Used when
    the caller already runs several districts in parallel processes (pools must not be nested) and for debugging.
    """

    def submit(self, function, *args, **kwargs):
        future = Future()
        try:
            future.set_result(function(*args, **kwargs))
        except Exception as error:  # re-raised by future.result(), as with a pool
            future.set_exception(error)
        return future

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


def demand_context(data):
    """
    Picklable subset of the Datahandler state needed by a demand worker.

    Parameters
    ----------
    data : Datahandler
        Datahandler of the district.

    Returns
    -------
    dict
        Site, calendar, time and device data, demand folder and random settings.
    """
    return {"site": data.site,
            "calendar": data.calendar,
            "time": data.time,
            "decentral_device_data": data.decentral_device_data,
            "demands_path": data.demands_path,
            "initial_day": data.initial_day,
            "random_seed": data.random_seed,
            "flat_parallelization": data.flat_parallelization,
            "flat_max_workers": data.flat_max_workers,
            "compress_profiles": data.compress_profiles,
            "save_minutely_profiles": data.save_minutely_profiles,
            "design_building_data": data.design_building_data}


@seeded_demand_worker
def run_demand_worker(context, building, calcUserProfiles, saveUserProfiles, gen_cars=True, allow_hybrid=False):
    """
    Generate or load all demand profiles of one building.

    Used in threads and in worker processes. All required data is passed via
    `context`, which keeps the pickled payload small and avoids pickling the
    whole Datahandler.

    Parameters
    ----------
    context : dict
        Picklable subset of Datahandler state (site, calendar, time,
        decentral_device_data, demands_path, initial_day, design_building_data,
        user_profiles_path and user_profiles_map of a base run).
    building : dict
        Single building entry from self.district.
    calcUserProfiles : bool
    saveUserProfiles : bool
    gen_cars : bool
    allow_hybrid : bool, optional
        compas: load the building instead of calculating it if its files are already in the demands folder.

    Returns
    -------
    dict
        Result payload merged back into self.district in the main process.
    """
    warnings.filterwarnings("ignore", category=FutureWarning)
    logger.debug(f'Starting demand calculation of building {building["unique_name"]}')

    site = context["site"]
    calendar = context["calendar"]
    time_cfg = context["time"]
    decentral_device_data = context["decentral_device_data"]
    demands_path = context["demands_path"]
    initial_day = context["initial_day"]

    # compas: load existing files (hybrid) and take user profiles of a base run
    if not calcUserProfiles:
        profile_reuse.check_loaded_files(building, demands_path, context.get("scenario_name"))
    calculate = calcUserProfiles and not (allow_hybrid and profile_reuse.has_own_files(building, demands_path))
    source = "calculated" if calculate else "loaded"
    base_name = None
    if calculate and context.get("user_profiles_map"):
        base_name = profile_reuse.base_profile_name(building, context["user_profiles_map"])

    if calculate and base_name is not None and profile_reuse.take_base_user_profiles(
            building, base_name, context["user_profiles_path"], time_cfg, gen_cars):
        source = "base"

    if calculate:
        if source != "base":
            building["user"].calcProfiles(site=site,
                                          holidays=calendar["holidays"],
                                          time_resolution=time_cfg["timeResolution"],
                                          time_horizon=time_cfg["dataLength"],
                                          building_devices_data=decentral_device_data,
                                          building=building,
                                          path=demands_path,
                                          initial_day=initial_day,
                                          gen_cars=gen_cars,
                                          parallelization=context.get("flat_parallelization", "none"),
                                          max_workers=context.get("flat_max_workers", 4))

        if saveUserProfiles:
            profile_store.save_profiles(name=building["unique_name"],
                                   elec=building["user"].elec,
                                   dhw=building["user"].dhw,
                                   dhw_minutely=building["user"].dhw_minutely,
                                   occ=building["user"].occ,
                                   gains=building["user"].gains,
                                   EV_carcharging_ondemand=building["user"].EV_carcharging_ondemand,
                                   EV_carprofile=building["user"].EV_carprofile,
                                   nb_units=building["user"].nb_units,
                                   nb_occ=building["user"].nb_occ,
                                   ev_capacity=building["user"].ev_capacity or [0],
                                   ice_carprofile=building["user"].ice_carprofile,
                                   heatload=building["envelope"].heatload,
                                   bivalent=building["envelope"].bivalent,
                                   heatlimit=building["envelope"].heatlimit,
                                   path=demands_path,
                                   time_cfg=time_cfg,
                                   individual_car_profiles=building["user"].individual_car_profiles,
                                   compress=context.get("compress_profiles", False),
                                   save_minutely=context.get("save_minutely_profiles", True),
                                   building_features=building["buildingFeatures"])
    else:
        (building["user"].elec, building["user"].dhw, building["user"].dhw_minutely,
         building["user"].occ, building["user"].gains,
         building["user"].EV_carcharging_ondemand, building["user"].EV_carprofile,
         building["user"].ice_carprofile, building["user"].nb_flats, building["user"].nb_main_rooms,
         building["user"].nb_occ, building["user"].ev_capacity, building["envelope"].heatload,
         building["envelope"].bivalent, building["envelope"].heatlimit,
         building["user"].individual_car_profiles) = profile_store.load_profiles(
            building["unique_name"], demands_path, time_cfg, gen_cars=gen_cars)
        logger.debug(f"Loaded demand profiles of building {building['unique_name']} from {demands_path}")

    # checking the choosen buidling model and adding further model parameters depending on gains and weather
    thermal.prepare_simulation(building["envelope"], building.get("thermal_model"), site, building["user"].gains)

    night_setback = building["buildingFeatures"]["night_setback"]
    is_cooled = building["buildingFeatures"]["cooling"]

    if calculate:
        building["user"].calcHeatingProfile(site=site,
                                             envelope=building["envelope"],
                                             thermal_model=building["thermal_model"],
                                             night_setback=night_setback,
                                             is_cooled=is_cooled,
                                             calendar=calendar,
                                             time_resolution=time_cfg["timeResolution"],
                                             initial_day=initial_day)

        if saveUserProfiles:
            profile_store.save_heating_profile(heat=building["user"].heat,
                                          cooling=building["user"].cooling,
                                          name=building["unique_name"],
                                          path=demands_path,
                                          compress=context.get("compress_profiles", False))
    else:
        heat, cooling = profile_store.load_heating_profiles(name=building["unique_name"], path=demands_path)
        building["user"].heat = heat
        building["user"].cooling = cooling

    return {
        "unique_name": building["unique_name"],
        "elec": building["user"].elec,
        "dhw": building["user"].dhw,
        "dhw_minutely": building["user"].dhw_minutely,
        "cooling": building["user"].cooling,
        "heating": building["user"].heat,
        "occ": building["user"].occ,
        "EV_carcharging_ondemand": building["user"].EV_carcharging_ondemand,
        "EV_carprofile": building["user"].EV_carprofile,
        "ev_capacity": getattr(building["user"], "ev_capacity", None),
        "ice_carprofile": building["user"].ice_carprofile,
        "gains": building["user"].gains,
        "nb_units": building["user"].nb_units,
        "nb_occ": building["user"].nb_occ,
        "individual_car_profiles": getattr(building["user"], "individual_car_profiles", []),
        "envelope": building["envelope"],
        "night_setback": building["buildingFeatures"]["night_setback"],
        "user_profiles_source": source,
    }


def generate_demands(data, calcUserProfiles=True, saveUserProfiles=True, max_workers=None, gen_cars=True,
                     allow_hybrid=False, user_profiles_path=None):
    """
    Generate demand profiles for all buildings.

    Parameters
    ----------
    calcUserProfiles : bool, optional
        Whether user profiles should be calculated.
    saveUserProfiles : bool, optional
        Whether generated user profiles should be saved.
    max_workers : int, optional
        Maximum number of parallel workers. If None, BUILDING_MAX_WORKERS from the config is used.
    gen_cars : bool, optional
        Whether car profiles should be generated.
    allow_hybrid : bool, optional
        compas: with calcUserProfiles, buildings whose files are already in the demands folder (same gmlId) are
        loaded and only the others calculated. The default is False.
    user_profiles_path : str, optional
        compas: demands folder of a base run. With calcUserProfiles, the user profiles of residential buildings
        are taken from there (matched by gmlId), heating and cooling are calculated with the current envelope.
        The default is None (calculate all user profiles).

    Notes
    -----
    PARALLELIZATION from the config selects a process pool ('multiprocessing'), a thread pool ('threading') or
    no pool ('none', one building after another in the calling process).
    """

    if max_workers is None:
        max_workers = data.building_max_workers

    data.buildings_total = len(data.district)
    data.buildings_completed = 0
    data.save_progress()
    results = []

    # ------------------------------------------------------------------
    # Select parallelization method
    # ------------------------------------------------------------------
    # The same worker and context are used in threads and in processes
    context = demand_context(data)
    context["scenario_name"] = data.scenario_name
    # compas: base run profiles by gmlId, read once per district (the file names depend on the input order)
    context["user_profiles_path"] = user_profiles_path
    context["user_profiles_map"] = profile_reuse.map_profiles(user_profiles_path) if user_profiles_path else {}
    if user_profiles_path:
        logger.info(f"Base user profiles: {len(context['user_profiles_map'])} buildings found in {user_profiles_path}")
    action = "Calculating" if calcUserProfiles else "Loading"
    workers = "one after another" if data.parallelization == "none" else f"{max_workers} workers"
    logger.info(f"{action} demands of {data.buildings_total} buildings with {data.parallelization} ({workers}).")
    start_time = time.perf_counter()
    with contextlib.ExitStack() as stack:
        if data.parallelization == "multiprocessing":
            warm_up_fast_el_profiles(data.fast_el_profiles)
            # "spawn" is required on Windows and safest cross-platform
            mp_ctx = mp.get_context("spawn")
            # Log records of the worker processes are sent to this process and end up in the same handlers.
            # The listener is entered first, so it stops only after the pool has been shut down.
            initializer, initargs = stack.enter_context(worker_logging(mp_ctx))
            executor = ProcessPoolExecutor(max_workers=max_workers, mp_context=mp_ctx,
                                           initializer=initializer, initargs=initargs)
        elif data.parallelization == "threading":
            executor = ThreadPoolExecutor(max_workers=max_workers)
        elif data.parallelization == "none":
            executor = SerialExecutor()
        else:
            raise ValueError(f"Unknown parallelization '{data.parallelization}'. "
                             f"Options: {list(PARALLELIZATION_OPTIONS)}")

        # ------------------------------------------------------------------
        # Execute workers
        # ------------------------------------------------------------------
        ex = stack.enter_context(executor)
        # The bar is updated here in the main thread when a building is finished, for threads and processes alike
        bar = stack.enter_context(progress_bar(total=data.buildings_total, desc="Demands", unit="building"))
        future_map = {ex.submit(run_demand_worker, context, building, calcUserProfiles, saveUserProfiles, gen_cars,
                                allow_hybrid):
                      building["unique_name"] for building in data.district}
        for fut in as_completed(future_map):
            unique_name = future_map[fut]
            result = fut.result()

            data.buildings_completed += 1
            results.append(result)
            data.save_progress()

            bar.set_postfix_str(unique_name, refresh=False)
            bar.update(1)
            # With a progress bar this message is DEBUG, otherwise it shows the progress on INFO
            logger.log(progress_level(),
                       f"Demands of building {data.buildings_completed}/{data.buildings_total} done "
                       f"({data.buildings_completed / data.buildings_total * 100:.0f} %): {unique_name}")

    # ------------------------------------------------------------------
    # Write results back to district
    # ------------------------------------------------------------------
    for result in results:
        building = next(b for b in data.district if b["unique_name"] == result["unique_name"])

        building["user"].elec = result["elec"]
        building["user"].dhw = result["dhw"]
        building["user"].dhw_minutely = result.get("dhw_minutely")
        building["user"].cooling = result["cooling"]
        building["user"].heat = result["heating"]
        building["user"].occ = result["occ"]
        building["user"].EV_carcharging_ondemand = (result["EV_carcharging_ondemand"])
        building["user"].EV_carprofile = result["EV_carprofile"]
        building["user"].ev_capacity = result.get("ev_capacity")
        building["user"].ice_carprofile = result["ice_carprofile"]
        building["user"].gains = result["gains"]
        building["user"].nb_units = result["nb_units"]
        building["user"].nb_occ = result["nb_occ"]
        building["user"].individual_car_profiles = result.get("individual_car_profiles", [],)
        building["envelope"] = result["envelope"]
        building_features = building["buildingFeatures"].copy()
        building_features["night_setback"] = result["night_setback"]
        building["buildingFeatures"] = building_features

    data.save_progress()
    logger.info(f"Demands of {data.buildings_total} buildings generated in {time.perf_counter() - start_time:.0f} s.")
    if allow_hybrid or user_profiles_path:
        sources = Counter(result.get("user_profiles_source") for result in results)
        logger.info(f"User profiles of {data.scenario_name}: {sources['calculated']} calculated, "
                    f"{sources['base']} taken from the base run, {sources['loaded']} loaded from own files.")
    # Combine demand profiles for mixed-use buildings
    mixed_use.combine_mixed_building_demands(data, saveUserProfiles)