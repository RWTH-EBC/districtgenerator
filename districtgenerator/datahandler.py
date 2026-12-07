# -*- coding: utf-8 -*-
"""
The Datahandler runs the workflow of the districtgenerator step by step.

It holds the configuration and the district, and delegates each step to its domain package:

1. ``environment``: weather, site conditions, solar irradiance and soil temperature
2. ``buildings``: typology, thermal models and occupant-dependent demand profiles
3. ``energy_systems``: decentral and central devices, heat grid
4. ``time_series``: typical periods for the optimizations
5. ``optimization``: dimensioning and operation of the energy systems
6. ``analysis``: KPIs, plots and the certificate
"""
import logging
import json
import os
import warnings

from districtgenerator.analysis.kpis import KPIs
from districtgenerator.analysis import plots
from districtgenerator.buildings import district as district_buildings
from districtgenerator.buildings.district import parse_position  # noqa: F401, kept for existing imports
from districtgenerator.buildings.profiles import demand_generation
from districtgenerator.buildings.typology import mixed_use, sia2024
from districtgenerator.settings.defaults import GlobalConfig, Scenario, load_global_config, resolve_config_file
from districtgenerator.economics import price_paths
from districtgenerator.energy_systems import building_energy_system, central_energy_system, heating_network
from districtgenerator.environment import site as site_conditions
from districtgenerator.environment import soil, solar, weather
from districtgenerator.optimization import operation
from districtgenerator.file_io import district_store, profile_store
from districtgenerator.time_series import clustering
from districtgenerator.utilities.log import LOG_SUBFOLDER, setup_logging, use_log_dir
from districtgenerator.utilities.paths import (DATA_DIR, PACKAGE_DIR, RESULTS_DIR, CONFIGS_DIR, SCENARIOS_DIR,
                                               REFERENCE_DIR, PROJECT_CONFIGS, PROJECT_SCENARIOS,
                                               PROJECT_RESULTS, RESULT_DEMANDS, RESULT_GENERATION)

logger = logging.getLogger(__name__)


class Datahandler:
    """
    Runs the workflow of the districtgenerator and holds the configuration and the district.

    Each public method is one workflow step and delegates the work to its domain package.

    Attributes
    ----------
    site:
        Dict for site data, e.g. weather.
    time:
        Dict for time settings.
    district:
        List of all buildings within district.
    scenario_name:
        Name of scenario file.
    scenario:
        Scenario data.
    counter:
        Dict for counting number of equal building types.
    srcPath:
        Package folder of the districtgenerator (``PACKAGE_DIR``).
    filePath:
        Data folder of the package (``DATA_DIR``).
    project_path:
        Project folder with the subfolders ``configs``, ``scenarios`` and ``results``, or None.
    demands_path:
        Folder of the demand profiles (``<resultPath>/demands`` by default).
    generation_path:
        Folder of the generation profiles (``<resultPath>/generation`` by default).
    """

    def __init__(self, scenario_name = None, resultPath = None,  scenario_file_path = None,
                 srcPath = None, filePath = None,
                 env_path = None, project_path = None, demands_path = None, generation_path = None,
                 global_config: GlobalConfig = None):
        """
        Constructor of Datahandler class.

        Parameters
        ----------
        scenario_name : str, optional
            Name of the scenario file. If none given, takes scenario_name from globalConfig else "example".
        resultPath : str, optional
            Path to save results. If None, it defaults to '<project_path>/results' or ``RESULTS_DIR``.
        scenario_file_path : str, optional
            Folder of the scenario file. If None, it defaults to '<project_path>/scenarios' or ``SCENARIOS_DIR``
            (``data/inputs/scenarios``).
        srcPath : str, optional
            Deprecated and ignored. The package folder is always ``PACKAGE_DIR``.
        filePath : str, optional
            Deprecated and ignored.
        env_path : str, optional
            Path to the environment configuration file. Relative paths are searched first in
            '<project_path>/configs' (if given) and then in ``CONFIGS_DIR`` (``data/inputs/configs``).
            If None, the defaults from defaults.py are used.
        project_path : str, optional
            Own project folder outside the package, e.g. when the districtgenerator is installed with pip.
            It has the same subfolders as ``data/inputs``: ``configs`` and ``scenarios``, plus ``results``.
            Explicitly given ``scenario_file_path`` and ``resultPath`` take precedence.
        demands_path : str, optional
            Folder for saving and loading the demand profiles. If None, it defaults to '<resultPath>/demands'.
        generation_path : str, optional
            Folder for the generation profiles. If None, it defaults to '<resultPath>/generation'.
        global_config : GlobalConfig, optional
            Already loaded configuration, e.g. from :func:`load_global_config` with own changes. If given, it is
            used instead of reading ``env_path``. Its sections are used by reference, so pass a copy
            (``global_config.model_copy(deep=True)``) if the object is shared with other Datahandlers.

        Returns
        -------
        None.
        """

        # All input data comes from one folder, custom data folders are no longer supported
        for name, value in (("srcPath", srcPath), ("filePath", filePath)):
            if value is not None:
                warnings.warn(f"'{name}' is deprecated and ignored, use 'project_path' for own input data.",
                              DeprecationWarning, stacklevel=2)
        srcPath = PACKAGE_DIR
        filePath = DATA_DIR

        self.initial_day = None
        self.district = []
        self.scenario_name = None
        self.scenario = None
        self.total_building_area = None
        # Config data
        self.site = {}
        self.time = {}
        self.design_building_data = {}
        self.physics = {}
        self.decentral_device_data = {}
        self.params_ehdo_technical = {}
        self.params_ehdo_model = {}
        self.central_device_data = {}
        self.centralDevices = {}
        self.calendar = {}
        self.ecoData = {}
        self.all_sim_ecoData = {} # Later overwriten with the calculated economic data for the simulated years
        self.heat_grid_data = {}
        self.pipe_data = {}
        self.pyomo_config = {}
        self.report_config = {}
        # Additional attributes
        self.counter = {}
        self.building_dict = {} # Dictionary to store Residential Building IDs
        self.srcPath = srcPath
        self.filePath = filePath

        self.project_path = os.fspath(project_path) if project_path is not None else None
        if self.project_path is not None and not os.path.isdir(self.project_path):
            raise FileNotFoundError(f"Project folder '{self.project_path}' not found.")

        if scenario_file_path is not None:
            self.scenario_file_path = scenario_file_path
        elif self.project_path is not None:
            self.scenario_file_path = os.path.join(self.project_path, PROJECT_SCENARIOS)
        else:
            self.scenario_file_path = SCENARIOS_DIR

        if resultPath is not None:
            self.resultPath = resultPath
        elif self.project_path is not None:
            self.resultPath = os.path.join(self.project_path, PROJECT_RESULTS)
            os.makedirs(self.resultPath, exist_ok=True)
        else:
            self.resultPath = RESULTS_DIR

        # Own folders for the profiles are used as given, otherwise subfolders of the result folder
        self.demands_path = (os.fspath(demands_path) if demands_path is not None
                             else os.path.join(self.resultPath, RESULT_DEMANDS))
        self.generation_path = (os.fspath(generation_path) if generation_path is not None
                                else os.path.join(self.resultPath, RESULT_GENERATION))

        # Relative config names are searched in the project first, then in the package
        self.config_dirs = [CONFIGS_DIR]
        if self.project_path is not None:
            self.config_dirs.insert(0, os.path.join(self.project_path, PROJECT_CONFIGS))

        self.load_all_data(env_path=env_path, scenario_name=scenario_name, global_config=global_config)

        self.KPIs = None
        self.buildings_completed = 0
        self.buildings_total = 0
        self.progress_file = os.path.join(self.resultPath, 'progress.json')

    def get_progress(self):
        return {
            'completed': self.buildings_completed,
            'total': self.buildings_total,
            'percentage': (self.buildings_completed / max(self.buildings_total, 1)) * 100,
        }

    def save_progress(self):
        if self.progress_file:
            progress_data = self.get_progress()

            try:
                with open(self.progress_file, 'w') as f:
                    json.dump(progress_data, f)
            except Exception as e:
                logger.warning(f"Could not save the calculation progress to {self.progress_file}: {e}")

    def setup_logging_from_config(self, env_path, scenario_config: Scenario = None):
        """
        Set up logging from the config and put the default log file into the result folder.

        If DG_LOG_LEVEL or DG_LOG_FILE is set in the config, :func:`districtgenerator.setup_logging` is called.
        A relative DG_LOG_FILE is placed in the result folder. If both are empty, the logging setup of the
        application is not changed. In both cases a default log file of ``setup_logging`` (without an explicit
        ``log_file``) is moved to ``<result folder>/logs``.

        Parameters
        ----------
        env_path : str, optional
            Path or name of the environment configuration file, see :func:`load_global_config`.
        scenario_config : Scenario, optional
            Already loaded scenario settings. If given, ``env_path`` is not read.
        """
        log_dir = os.path.join(self.resultPath, LOG_SUBFOLDER)
        if scenario_config is None:
            scenario_config = Scenario(_env_file=resolve_config_file(env_path, self.config_dirs))
        log_level, log_file = scenario_config.dg_log_level, scenario_config.dg_log_file
        if log_level is not None or log_file is not None:
            if log_file is not None and not os.path.isabs(log_file):
                log_file = os.path.join(self.resultPath, log_file)
            setup_logging(level=log_level or "INFO", log_file=log_file or None)
        use_log_dir(log_dir)

    def load_all_data(self, env_path, scenario_name, global_config: GlobalConfig = None):
        """
        Load all data needed for district generation from configuration files.

        Parameters
        ----------
        env_path : str, optional
            Path to the environment configuration file. If None, it defaults to the global configuration file.
        scenario_name : str, optional
            Name of the scenario file
        global_config : GlobalConfig, optional
            Already loaded configuration. If given, ``env_path`` is not read.

        Returns
        -------
        None.
        """
        # --- 0. Set up logging if the config asks for it, so that all following messages are included ---
        #        The default log file of setup_logging() is placed in <result folder>/logs
        self.setup_logging_from_config(env_path,
                                       scenario_config=global_config.scenario if global_config is not None else None)

        # --- 1. Load all configs into the dictionaries of the Datahandler ---
        if global_config is None:
            global_config = load_global_config(env_file=env_path, config_dirs=self.config_dirs)
        sections = (
            (self.site, global_config.location),                        # site and weather
            (self.time, global_config.time),                            # time resolution and clustering
            (self.design_building_data, global_config.design_building), # buildings, envelopes and systems
            (self.physics, global_config.physics),                      # building physics
            (self.decentral_device_data, global_config.decentral),      # decentral devices
            (self.params_ehdo_model, global_config.ehdo),               # energy hub model
            (self.ecoData, global_config.eco),                          # prices and CO2 factors
            (self.central_device_data, global_config.central),          # central devices
            (self.calendar, global_config.calendar),                    # holidays and calendar
            (self.pyomo_config, global_config.pyomo),                   # solver settings
            (self.report_config, global_config.report),                 # KPI and certificate output
            (self.heat_grid_data, global_config.heatgrid),              # heat grid design
        )
        for target, section in sections:
            target.update(section.__dict__)

        self.scenario_name = scenario_name or global_config.scenario.scenario_name or "example_decentral"
        self.parallelization = global_config.scenario.parallelization
        self.random_seed = global_config.scenario.random_seed
        self.geometry_seed_from_gml_id = global_config.scenario.geometry_seed_from_gml_id
        self.pv_roof_segments = global_config.scenario.pv_roof_segments
        self.flat_parallelization = global_config.scenario.flat_parallelization
        self.flat_max_workers = global_config.scenario.flat_max_workers
        self.fast_el_profiles = global_config.scenario.fast_el_profiles
        self.profile_names = global_config.scenario.profile_names
        self.compress_profiles = global_config.scenario.compress_profiles
        self.save_minutely_profiles = global_config.scenario.save_minutely_profiles
        self.building_max_workers = global_config.scenario.building_max_workers
        self.design_energy_hub = global_config.scenario.design_energy_hub

        # --- 2. Load the scenario file with one row per building ---
        self.scenario = district_buildings.load_scenario(self.scenario_file_path, self.scenario_name,
                                                         self.design_building_data)

        # --- 3. Load the pipe catalogue of the selected heat grid generation ---
        self.pipe_file_path = os.path.join(REFERENCE_DIR, 'energy_systems')
        self.pipe_data = heating_network.load_pipe_data(self.heat_grid_data["generation"], self.pipe_file_path)

        # Prices and CO2 factors for each simulated year used in the optimizations
        self.all_sim_ecoData = self.calculate_ecoData_per_cluster()
        # Read and restructure SIA 2024 building-use data from the package data
        self.SIA2024 = sia2024.read_SIA_data()

    def generateEnvironment(self):
        """
        Load physical district environment - site and weather.

        Returns
        -------
        None.
        """
        logger.info(f"Loading site and weather data for postal code {self.site.get('zip')}.")
        weather.load_weather(self)
        site_conditions.load_site_conditions(self)
        solar.calculate_surface_irradiance(self)

        # calculate the soil temperature profile
        dt = self.time["timeResolution"] / self.time["dataResolution"]
        soil.calculate_soil_temperature(self, dt)

    def is_mixed_building(self, building_type):
        """
        Check if a building type is a mixed-use building (contains "+").

        Parameters
        ----------
        building_type : str
            The building type string (e.g., "MFH+RETAIL").

        Returns
        -------
        bool
            True if the building type contains "+", False otherwise.
        """
        return mixed_use.is_mixed_building(building_type)

    def initializeBuildings(self):
        """
        Fill district with buildings from scenario file.

        Parameters
        ----------
        scenario_name: string, optional
            Name of scenario file to be read. The default is 'example'.

        Returns
        -------
        None.
        """
        district_buildings.initialize_buildings(self)
        logger.info(f"Initialized {len(self.district)} buildings of scenario '{self.scenario_name}' "
                    f"from {self.scenario_file_path}.")

    def split_mixed_buildings(self):
        """
        Splits mixed-use buildings into main and secondary building parts.
        """
        mixed_use.split_mixed_buildings(self)

    def generateBuildings(self):
        """
        Load building envelope and user data.

        Returns
        -------
        None.
        """
        logger.info(f"Generating envelopes and users of {len(self.district)} buildings.")
        district_buildings.generate_buildings(self)

    def generateDemands(self, calcUserProfiles=True, saveUserProfiles=True, max_workers=None, gen_cars=True,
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
            If None, BUILDING_MAX_WORKERS from the config is used.
        gen_cars : bool, optional
            Whether car profiles should be generated.
        allow_hybrid : bool, optional
            compas: load buildings whose files are already in the demands folder, calculate the others.
        user_profiles_path : str, optional
            compas: demands folder of a base run whose user profiles are reused for residential buildings.
        """
        demand_generation.generate_demands(self, calcUserProfiles=calcUserProfiles, saveUserProfiles=saveUserProfiles,
                                           max_workers=max_workers, gen_cars=gen_cars, allow_hybrid=allow_hybrid,
                                           user_profiles_path=user_profiles_path)

    def generateDistrictComplete(self, calcUserProfiles=True, saveUserProfiles=True, gen_cars=True, designEnergyhub=None,
                                 allow_hybrid=False, user_profiles_path=None):
        """
        All in one solution for district and demand generation.
        Within a clustered time series, data points are aggregated across different time periods
        based on the k-medoids method.

        Parameters
        ----------

        calcUserProfiles: bool, optional
            True: calculate new user profiles.
            False: load user profiles from file.
            The default is True.
        saveUserProfiles: bool, optional
            True for saving calculated user profiles in workspace (Only taken into account if calcUserProfile is True).
            The default is True.
        gen_cars: bool, optional
            True for generating car profiles, False to skip this step (Only taken into account if calcUserProfile is True).
        designEnergyhub: bool or None, optional
            Request energy-hub design without a thermal network. None uses
            DESIGN_ENERGY_HUB from the configuration (default False).
            An explicit True or False overrides the configuration; a heat-grid
            connection always triggers energy-hub design.
        allow_hybrid: bool, optional
            compas: with calcUserProfiles, load buildings whose files are already in the demands folder (same
            gmlId) and calculate only the others. The default is False.
        user_profiles_path: str, optional
            compas: demands folder of a base run (e.g. another retrofit variant of the district). With
            calcUserProfiles, the user profiles of residential buildings are taken from there, matched by gmlId;
            heating and cooling are calculated with the current envelope. The default is None.

        Returns
        -------
        None.
        """
        if designEnergyhub is None:
            designEnergyhub = self.design_energy_hub

        self.generateEnvironment()
        self.initializeBuildings()
        self.generateBuildings()
        self.generateDemands(calcUserProfiles, saveUserProfiles, gen_cars=gen_cars, allow_hybrid=allow_hybrid,
                             user_profiles_path=user_profiles_path)
        self.designDecentralDevices(saveGenerationProfiles=True)

        # Central energy supply: a thermal network, an energy hub, or both
        if heating_network.has_thermal_grid(self.district) or designEnergyhub:
            heating_network.design_thermal_network(self)
            self.designCentralDevices(saveGenerationProfiles=True)
            self.applyCentralDesignClusteringToOperationProfiles()
        else:
            logger.info("No building is connected to a thermal network and no energy hub is requested: skipping the design of central devices.")
            self.centralDevices = {}
            self.prepareClusteringInputs()

    def saveProfiles(self, name, elec, dhw, dhw_minutely, occ, gains, EV_carcharging_ondemand,
                     EV_carprofile, ev_capacity, ice_carprofile, nb_units,
                     nb_occ, heatload, bivalent, heatlimit, path,
                     individual_car_profiles=None): #TODO: Check why coolingload is not saved here. Similary about dhwpower
        """
        Save profiles to csv.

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
        car : list
            Hourly electricity demand of EV in W.
        nb_flats : int
            Number of flats in the building.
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

        Returns
        -------
        None.
        """
        profile_store.save_profiles(name=name, elec=elec, dhw=dhw, dhw_minutely=dhw_minutely, occ=occ, gains=gains,
                                    EV_carcharging_ondemand=EV_carcharging_ondemand, EV_carprofile=EV_carprofile,
                                    ev_capacity=ev_capacity, ice_carprofile=ice_carprofile, nb_units=nb_units,
                                    nb_occ=nb_occ, heatload=heatload, bivalent=bivalent, heatlimit=heatlimit,
                                    path=path, time_cfg=self.time, individual_car_profiles=individual_car_profiles,
                                    compress=self.compress_profiles, save_minutely=self.save_minutely_profiles)

    def saveHeatingProfile(self, heat, cooling, name, path):
        """
        Save heating demand to csv.

        Parameters
        ----------
        heat: list
            Hourly heating demand in W.
        cooling: list
            Hourly cooling demand in W.
        name : string
            Unique building name.
        path : string
            Results path.

        Returns
        -------
        None.
        """
        profile_store.save_heating_profile(heat=heat, cooling=cooling, name=name, path=path,
                                           compress=self.compress_profiles)

    def loadProfiles(self, name, path, gen_cars=True):
        """
        Load profiles from csv.

        Parameters
        ----------
        name : string
            Unique building name.
        path : string
            Results path.

        Returns
        -------
        None.
        """
        return profile_store.load_profiles(name, path, self.time, gen_cars=gen_cars)

    def loadHeatingProfiles(self, name, path):
        """
        Load profiles from csv.

        Parameters
        ----------
        name : string
            Unique building name.
        path : string
            Results path.

        Returns
        -------
        None.
        """
        return profile_store.load_heating_profiles(name=name, path=path)

    def designDecentralDevices(self, saveGenerationProfiles=True):
        """
        Calculate capacities, generation profiles of renewable energies and EV load profiles for decentral devices.

        Parameters
        ----------
        saveGenerationProfiles : bool, optional
            True: save decentral PV and STC profiles as CSV-file.
            False: don't save decentral PV and STC profiles as CSV-file.
            The default is True.

        Returns
        -------
        None.
        """
        building_energy_system.design_decentral_devices(self, saveGenerationProfiles=saveGenerationProfiles)

    def designCentralDevices(self, saveGenerationProfiles):
        """
        Calculate capacities and generation profiles of renewable energies for central devices.

        Parameters
        ----------
        saveGenerationProfiles : bool, optional
            True: save central PV, STC and WT profiles as CSV-file.
            False: don't save central PV, STC and WT profiles as CSV-file.
            The default is True.


        Returns
        -------
        None.
        """
        central_energy_system.design_central_devices(self, saveGenerationProfiles)

    def prepareClusteringInputs(self):
        """
        Prepare and cluster building-level demand and environmental data.
        """
        logger.info(f"Clustering the profiles of all buildings into {self.time['clusterNumber']} typical periods for the optimization.")
        self.clusterProfiles(centralEnergySupply=False)


    def applyCentralDesignClusteringToOperationProfiles(self):
        """
        Reuse the design-stage clustering (already computed while dimensioning the
        central devices) as the operational clustering, instead of independently
        re-clustering the per-building profiles a second time.
        """
        clustering.apply_design_clustering(self)

    def clusterProfiles(self, centralEnergySupply):
        """
        Perform time series aggregation for profiles by using the k-medoids clustering algorithm.

        Returns
        -------
        None.
        """

        (self.clusters, self.clusterAssignments, self.clusterWeights,
         self.site, self.district, self.heat_grid_data) = (clustering.clustering_processing(self.time, self.site, self.district,
                                                                                            self.heat_grid_data, self.centralDevices,
                                                                                            self.pyomo_config, centralEnergySupply))

        for building in self.district:
            envelope = building.get("envelope")
            if envelope is not None and hasattr(envelope, "compute_heating_curve"):
                envelope.compute_heating_curve(self.site, mode="clustered")

    def saveDistrict(self):
        """
        Save district dict as pickle file.

        Returns
        -------
        None.
        """
        district_store.save_district(self)

    def loadDistrict(self, scenario_name='example'):
        """
        Load district dict from pickle file.

        Parameters
        ----------
        scenario_name : string, optional
            Name of district file to be read. The default is 'example'.

        Returns
        -------
        None.
        """
        district_store.load_district(self, scenario_name=scenario_name)


    def optimizationClusters(self):
        """
        Optimize the operation costs for each cluster.

        Returns
        -------
        None.
        """
        logger.info(f"Optimizing the device operation for {self.time['clusterNumber']} typical periods and "
                    f"{len(self.ecoData['interpolation_points'])} simulated years.")
        operation.optimize_all_clusters(self)

    def calculate_ecoData_per_cluster(self):
        """Prices and CO2 factors for each simulated year, see economics.price_paths."""
        return price_paths.calculate_eco_data_per_simulated_year(self.ecoData)

    def calculateKPIs(self):
        """
        Calculate key performance indicators (KPIs).

        Returns
        -------
        None.
        """

        logger.info("Calculating the key performance indicators (KPIs).")
        # initialize KPI class
        self.KPIs = KPIs(self)
        # calculate KPIs
        self.KPIs.calculateAllKPIs(self)
