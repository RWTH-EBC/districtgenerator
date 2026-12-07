# -*- coding: utf-8 -*-

import json
import pickle
import os
import sys
import copy
import datetime
import random
import time
import math
import warnings
import hashlib
from concurrent.futures import ThreadPoolExecutor, ProcessPoolExecutor, as_completed
from multiprocessing import get_context
import numpy as np
import openpyxl
import pandas as pd
import random as rd
import holidays as hol
from teaser.project import Project
from .envelope_5R1C import Envelope as Envelope_5R1C
from .envelope_7R2C import Envelope as Envelope_7R2C
from .solar import Sun
from .users import Users
from .system import BES
from .system import CES
from .plots import DemandPlots
from .KPIs import KPIs
from .non_residential import NonResidential
import districtgenerator.functions.SIA as SIA
import districtgenerator.functions.clustering_medoid as cm
from districtgenerator.functions import opti_central
from districtgenerator.functions.bew_funding import annual_operation_funding_heat_mix, settle_operating_funding
from districtgenerator.functions.hub_electricity_prices import (effective_profile, load_reference_deviation, select_price_periods)
import districtgenerator.functions.heating_network_simple as heating_network_simple
from districtgenerator.functions.heating_network_2leiter import network_2leiter_simple
from districtgenerator.functions.heating_network_5g import network_5G
from districtgenerator.functions.design_network_with_node import run_pipeline_node
from districtgenerator.functions.design_network_with_road import run_pipeline_road, plot_network_context
from districtgenerator.functions.heating_network_simple import calculate_soil_temperature
from districtgenerator.functions.waste_heat_sources import estimate_reference_source_heat
from districtgenerator.functions.waste_heat_profiles import (
    DEFAULT_PROFILE_LIBRARY, generate_hourly_waste_heat, load_pfa_profile_library,
)
from districtgenerator.data_handling.config import GlobalConfig, load_global_config, LocationConfig, TimeConfig, DesignBuildingConfig, EcoConfig, PhysicsConfig, EHDOConfig, PyomoConfig, HeatGridConfig, CalendarConfig, CentralDeviceConfig, DecentralDeviceConfig, ReportConfig


def _preload_richardson_occupancy_matrices():
    """
    Load Richardson residential occupancy transition matrices before threading.

    richardsonpy stores these matrices in class-level caches. If several demand
    worker threads trigger lazy loading at the same time, one thread can see the
    weekday matrix before the weekend matrix is loaded and raise a KeyError.
    """
    py_random_state = random.getstate()
    numpy_random_state = np.random.get_state()
    try:
        from richardsonpy.classes.occupancy import Occupancy

        for number_occupants in range(1, 6):
            Occupancy(number_occupants, initial_day=1, nb_days=1)
    finally:
        random.setstate(py_random_state)
        np.random.set_state(numpy_random_state)


def _demand_seeds(buildings, profile_seed=None):
    """Keep legacy streams by default; explicit seeds are stable under filtering."""
    if profile_seed is None:
        return np.random.SeedSequence(
            int(np.random.randint(0, 2**32, dtype=np.uint32))
        ).generate_state(len(buildings))
    if not isinstance(profile_seed, (int, np.integer)) or profile_seed < 0:
        raise ValueError("profile_seed must be a nonnegative integer or None")
    seeds = []
    for building in buildings:
        key = hashlib.sha256(building["unique_name"].encode("utf-8")).digest()[:8]
        entropy = [int(profile_seed), int.from_bytes(key[:4], "little"), int.from_bytes(key[4:], "little")]
        seeds.append(np.random.SeedSequence(entropy).generate_state(1)[0])
    return np.asarray(seeds, dtype=np.uint32)


class Datahandler:
    """
    Abstract class for data handling.
    Collects data from input files, TEASER, User and Envelope.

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
        Source path.
    filePath:
        File path.
    """

    def __init__(self,
                 scenario_name = None,
                 output_scenario_name = None,
                 investment_sensitivity_case = None,
                 resultPath = None,
                 scenario_file_path = None,
                 srcPath = os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                 filePath = None,
                 env_path = None,
                 profile_input_path = None,
                 network_output_path = None):
        """
        Constructor of Datahandler class.

        Parameters
        ----------
        scenario_name : str, optional
            Name of the scenario file. If none given, takes scenario_name from globalConfig else "example".
        output_scenario_name : str, optional
            Optional external label. Building and scenario input names still use scenario_name.
        investment_sensitivity_case : str, optional
            Investment-cost case for this run ("min", "mean", or "max"). Overrides the config value.
        resultPath : str, optional
            Path to save results. If None, it defaults to 'srcPath/results'.
        scenario_file_path : str, optional
            Path to the scenario file. If None, it defaults to 'filePath/scenarios'.
        srcPath : str, optional
            Source path of the district generator. The default is the parent directory of this file.
        filePath : str, optional
            Path to the data directory. If None, it defaults to 'srcPath/data'.
        env_path : str, optional
            Path to the environment configuration file. If None, it defaults to the global configuration file.
        profile_input_path : str, optional
            Read existing demand workbooks from this directory instead of resultPath/demands.
        network_output_path : str, optional
            Write and read generated network topology files in this directory.

        Returns
        -------
        None.
        """

        global_config: GlobalConfig = load_global_config(env_file=env_path)
        self.funding_config = global_config.funding.model_dump()
        self.waste_heat_config = global_config.waste_heat
        self.waste_heat_reference = estimate_reference_source_heat(self.waste_heat_config, global_config.physics)
        self.waste_heat_profiles = None

        if filePath is None:
            filePath = os.path.join(srcPath, 'data')

        self.initial_day = None
        self.district = []
        self.input_scenario_name = scenario_name
        self.output_scenario_name = output_scenario_name or scenario_name
        self.scenario_name = scenario_name
        self.profile_input_path = profile_input_path
        self.network_output_path = network_output_path
        self.scenario = None
        self.total_building_area = None

        # Config Data
        self.site = {}
        self.time = {}
        self.design_building_data = {}
        self.physics = {}
        self.decentral_device_data = {}
        self.params_ehdo_technical = {}
        self.params_ehdo_model = {}
        self.central_device_data = {}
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
        self.cluster_meta = None
        self.investment_sensitivity_case_override = investment_sensitivity_case

        if scenario_file_path is not None:
            self.scenario_file_path = scenario_file_path
        else:
            self.scenario_file_path = os.path.join(self.filePath, 'scenarios')

        if resultPath is not None:
            self.resultPath = resultPath
        else:
            self.resultPath = os.path.join(self.srcPath, 'results')

        self.KPIs = None
        self.load_all_data(
            site_config=global_config.location,
            time_config=global_config.time,
            design_building_config=global_config.design_building,
            physics_config=global_config.physics,
            decentral_config=global_config.decentral,
            ehdo_config=global_config.ehdo,
            eco_config=global_config.eco,
            central_config=global_config.central,
            calendar_config=global_config.calendar,
            heat_grid_config=global_config.heatgrid,
            pyomo_config=global_config.pyomo,
            report_config=global_config.report
        )

        self.buildings_completed = 0
        self.buildings_total = 0
        self.progress_file = os.path.join(self.resultPath, 'progress.json')

        self.pipeline = {}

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
                print(f"Couldn't save calculation progress: {e}")

    def load_all_data(self, site_config: LocationConfig,
                      time_config: TimeConfig,
                      design_building_config: DesignBuildingConfig,
                      physics_config: PhysicsConfig,
                      decentral_config: DecentralDeviceConfig,
                      ehdo_config: EHDOConfig,
                      eco_config: EcoConfig,
                      central_config: CentralDeviceConfig,
                      calendar_config: CalendarConfig,
                      heat_grid_config: HeatGridConfig,
                      pyomo_config: PyomoConfig,
                      report_config: ReportConfig):
        """
        Load all data needed for district generation from configuration files.

        Parameters
        ----------
        site_config : LocationConfig
            Location configuration data.
        time_config : TimeConfig
            Time configuration data.
        design_building_config : DesignBuildingConfig
            Design building configuration data.
        physics_config : PhysicsConfig
            Physics configuration data.
        decentral_config : DecentralDeviceConfig
            Decentral device configuration data.
        ehdo_config : EHDOConfig
            EHDO model configuration data.
        eco_config : EcoConfig
            Economic configuration data.
        central_config : CentralDeviceConfig
            Central device configuration data.
        calendar_config : CalendarConfig
            Calendar configuration data.
        heat_grid_config : HeatGridConfig
            Heat grid configuration data.
        Returns
        -------
        None.
        """

        dtype_dict = {'id': str, 'building': str, 'year': int, 'retrofit': int, 'construction_type': int, 'night_setback': int,
                    'area': float, 'heater': str, 'cooling': int, 'EV': float, 'f_TES': float, 'f_BAT': float, 'f_PV1': float, 'f_PV2': float,
                    'f_STC': float, 'gamma_PV': float, 'ev_charging': str,}

        # %% load scenario file with building information
        scenario_input_name = self.input_scenario_name or self.scenario_name
        self.scenario = (pd.read_csv(os.path.join(self.scenario_file_path, f"{scenario_input_name}.csv"), delimiter=";",
                                     converters = {"position": parse_position}, dtype = dtype_dict).set_index("id", drop=False))

        json_path = os.path.join(self.scenario_file_path, f"{scenario_input_name}.json")

        if os.path.exists(json_path):
            with open(json_path, encoding="utf-8") as json_file:
                jsonData = json.load(json_file)
                self.site["district_parameters"] = jsonData["parameters"]

        # %% load information about of the site under consideration (used in generateEnvironment)
        # important for weather conditions
        for attr, value in site_config.__dict__.items():
            self.site[attr] = value

        # %% load time information and requirements (used in generateEnvironment)
        # needed for data conversion into the right time format
        for attr, value in time_config.__dict__.items():
            self.time[attr] = value

        # %% load general building information
        # contains definitions and parameters that affect all buildings (used in envelope and system BES/CES)
        for attr, value in design_building_config.__dict__.items():
            self.design_building_data[attr] = value

        # load building physics data (used in envelope and system BES/CES)
        for attr, value in physics_config.__dict__.items():
            self.physics[attr] = value

        # Load list of possible devices (used in system BES)
        # Iterate over all attributes of the config instance
        for attr, value in decentral_config.__dict__.items():
            self.decentral_device_data[attr] = value

        for attr, value in ehdo_config.__dict__.items():
            self.params_ehdo_model[attr] = value

        # load economic and ecologic data (of the district generator) (used in system CES)
        for attr, value in eco_config.__dict__.items():
            self.ecoData[attr] = value

        # Load list of possible devices (used in system BES)
        # Iterate over all attributes of the config instance
        for attr, value in central_config.__dict__.items():
            self.central_device_data[attr] = value
        self.central_device_data["grid_renewable_electricity_share"] = self.ecoData["grid_renewable_electricity_share"]

        # load calendar data (used in generateDemands and generateEnvironment)
        for attr, value in calendar_config.__dict__.items():
            self.calendar[attr] = value

        # load pyomo solver data (used in optimization functions)
        for attr, value in pyomo_config.__dict__.items():
            self.pyomo_config[attr] = value

        # load report configuration data
        for attr, value in report_config.__dict__.items():
            self.report_config[attr] = value

        # load heat grid data (used in heating network design and optimization)
        for attr, value in heat_grid_config.__dict__.items():
            self.heat_grid_data[attr] = value

        self.pipe_file_path = os.path.join(self.filePath, 'pipe')
        #load all pipe specifications
        kmr_path = os.path.join(self.pipe_file_path, 'pipe_specifications_KMR.csv')
        pmr_path = os.path.join(self.pipe_file_path, 'pipe_specifications_PMR.csv')
        pe_path = os.path.join(self.pipe_file_path, 'pipe_specifications_PE.csv')
        self.pipe_data_all = {
            "KMR": pd.read_csv(kmr_path, sep=";"),
            "PMR": pd.read_csv(pmr_path, sep=";"),
            "PE": pd.read_csv(pe_path, sep=";")}

        if self.investment_sensitivity_case_override is not None:
            self.ecoData["investment_sensitivity_case"] = str(self.investment_sensitivity_case_override).strip().lower()
        self.apply_investment_sensitivity()

        # Determine the all_sim_ecoData which contains prices, co2 factors for each simulated year used for optimizations:
        self.all_sim_ecoData = self.calculate_ecoData_per_cluster()

        self.SIA2024 = SIA.read_SIA_data()

    def _scale_device_costs(self, device_data, case):
        """Apply the selected cost case to device investment and O&M data."""
        multiplier_by_case = {
            "min": lambda uncertainty: max(0.0, 1.0 - uncertainty),
            "mean": lambda uncertainty: 1.0,
            "max": lambda uncertainty: 1.0 + uncertainty,
        }

        for device in device_data.values():
            if not isinstance(device, dict) or "inv_base" not in device:
                continue

            uncertainty_percent = float(device.get("inv_uncertainty", 0.0))
            if not 0.0 <= uncertainty_percent <= 100.0:
                raise ValueError("Cost uncertainty must be a percent value between 0 and 100.")
            uncertainty = uncertainty_percent / 100.0
            multiplier = multiplier_by_case[case](uncertainty)
            inv_base_mean = float(device.setdefault("inv_base_mean", device["inv_base"]))
            device["inv_base_min"] = inv_base_mean * multiplier_by_case["min"](uncertainty)
            device["inv_base_max"] = inv_base_mean * multiplier_by_case["max"](uncertainty)
            device["inv_base"] = inv_base_mean * multiplier

            if "cost_om" in device:
                cost_om_mean = float(device.setdefault("cost_om_mean", device["cost_om"]))
                device["cost_om_min"] = cost_om_mean * multiplier_by_case["min"](uncertainty)
                device["cost_om_max"] = cost_om_mean * multiplier_by_case["max"](uncertainty)
                device["cost_om"] = cost_om_mean * multiplier

            if "inv_subsidy_rate" in device:
                device["inv_var"] = device["inv_base"] * (1 - device["inv_subsidy_rate"])

    def _select_pipe_construction_costs(self, case):
        """Expose the selected pipe construction-cost case under the legacy column name."""
        euro = "\u20ac"
        selected_column = {
            "min": f"Construction Cost Min ({euro}/m)",
            "mean": f"Construction Cost Mean ({euro}/m)",
            "max": f"Construction Cost Max ({euro}/m)",
        }[case]
        legacy_column = f"Construction Cost ({euro}/m)"

        for pipe_type, pipe_data in self.pipe_data_all.items():
            if selected_column in pipe_data.columns:
                pipe_data[legacy_column] = pipe_data[selected_column]
            elif legacy_column not in pipe_data.columns:
                raise KeyError(
                    f"Pipe specification '{pipe_type}' has neither '{selected_column}' "
                    f"nor '{legacy_column}'."
                )

    def apply_investment_sensitivity(self):
        """Apply component and pipe investment-cost assumptions for the selected case."""
        enabled = bool(self.ecoData.get("investment_sensitivity_enabled", False))
        case = str(self.ecoData.get("investment_sensitivity_case", "mean")).strip().lower()
        if case not in {"min", "mean", "max"}:
            raise ValueError("investment_sensitivity_case must be 'min', 'mean', or 'max'.")
        if not enabled:
            case = "mean"

        self.ecoData["investment_sensitivity_case"] = case
        self.ecoData["investment_sensitivity_cases"] = ["min", "mean", "max"] if enabled else ["mean"]

        self._scale_device_costs(self.central_device_data, case)
        self._scale_device_costs(self.decentral_device_data, case)

        substation_uncertainty_percent = float(self.heat_grid_data.get("C_subst_uncertainty", 0.0))
        if not 0.0 <= substation_uncertainty_percent <= 100.0:
            raise ValueError("Substation cost uncertainty must be a percent value between 0 and 100.")

        substation_uncertainty = substation_uncertainty_percent / 100.0
        substation_multipliers = {
            "min": max(0.0, 1.0 - substation_uncertainty),
            "mean": 1.0,
            "max": 1.0 + substation_uncertainty,
        }
        for key in ["C_subst", "cost_om_subst"]:
            base_value = float(self.heat_grid_data.setdefault(f"{key}_mean", self.heat_grid_data[key]))
            self.heat_grid_data[f"{key}_min"] = base_value * substation_multipliers["min"]
            self.heat_grid_data[f"{key}_max"] = base_value * substation_multipliers["max"]
            self.heat_grid_data[key] = base_value * substation_multipliers[case]

        self._select_pipe_construction_costs(case)

    def select_plz_data(self):
        """
        Select the closest TRY weather station for the location of the postal code.

        Returns
        -------
        None.
        """

        # Try to find the location of the postal code and matched TRY weather station
        try:
            workbook = openpyxl.load_workbook(self.filePath + "/plz_geocoord_matched.xlsx")
            sheet = workbook.active

            for row in sheet.iter_rows(values_only=True):
                if self.site["zip"] == str(row[0]):
                    weatherdatafile = row[3]
                    self.site["Location"] = weatherdatafile[8:-9]
                    break
            else:
                # If postal code cannot be found: Message and select weather data file from Aachen
                raise ValueError("Postal code cannot be found")


        except Exception as e:
            # If postal code cannot be found: Message and select weathter data file from Aachen
            print("Postal code cannot be found, location changed to Aachen")
            self.site["zip"] = "52064"
            self.site["Location"] = 507755060854
            """  
                Add new weatherdatafile_location, if you want an individual location: 
                Files can be found here: https://www.dwd.de/DE/leistungen/testreferenzjahre/testreferenzjahre.html 
                Every file has to be stored in the folder reffering to the correct Year and season in the subfolders of '\\districtgenerator\\data\\weather\\'
                Example: TRY2015_507755060854_Wint.dat has to be stored in '\\districtgenerator\\data\\weather\\TRY_2015_Winter'
                Uncomment the following line  
            """
            # weatherdatafile_location = 507755060854

    def get_holidays(self, country_code: str, year: int, state: str = None):
        """
        Get one-based day-of-year numbers for holidays in a country, year, and state.

        Parameters
        ----------
            country_code : string
                The country's ISO 3166-1 alpha-2 code (e.g., 'DE' for Germany).
            year : integer
                The year for which to retrieve holidays.
            state : string
                The state or region subdivision code (e.g., 'NW' for North Rhine-Westphalia in Germany).

        Returns
        -------
            julian_holidays : list
                A list of integers: January 1 = 1, December 31 = 365 (366 in leap years).
        """
        try:
            # Initialize the holidays object for the given country, year, and state
            holidays = hol.country_holidays(country_code, years=year, subdiv=state)

            # Get the Julian day for each holiday
            julian_holidays = [holiday_date.timetuple().tm_yday for holiday_date in holidays.keys()]

            return julian_holidays
        except KeyError:
            return f"Invalid country or state code '{country_code}', '{state}'. Please provide valid codes."

    def generateEnvironment(self):
        """
        Load physical district environment - site and weather.

        Returns
        -------
        None.
        """
        # %% load first day of the year
        if self.site["TRYYear"] == "TRY2015":
            first_row = 35
            self.initial_day = 3 # Thursday
        elif self.site["TRYYear"] == "TRY2045":
            first_row = 37
            self.initial_day = 6 # Sunday


        self.select_plz_data()
        # load weather data
        # select the correct file depending on the TRY weather station location
        weatherData = np.loadtxt(os.path.join(self.filePath, "weather", "TRY_" + self.site["TRYYear"][-4:] + "_" + self.site["TRYType"])
            + "/"
            + self.site["TRYYear"] + "_"
            + str(self.site["Location"]) + "_" + str(self.site["TRYType"])
            + ".dat",
            skiprows=first_row - 1)

        """
        # Use this function to load old TRY-weather data
        weatherData = np.loadtxt(os.path.join(self.filePath, 'weather')
                                 + "/"
                                 + self.site["TRYYear"] + "_Zone"
                                 + str(self.site["climateZone"]) + "_"
                                 + self.site["TRYType"] + ".txt",
                                 skiprows=first_row - 1)"""

        # weather data starts with 1st january at 1:00 am.
        # Add data point for 0:00 am to be able to perform interpolation.
        weatherData_temp = weatherData[-1:, :]
        weatherData = np.append(weatherData_temp, weatherData, axis=0)

        # get weather data of interest
        [temp_sunDirect, temp_sunDiff, temp_tempe, temp_wind, temp_rhum, temp_pre, temp_ssw] = \
            [weatherData[:, 12], weatherData[:, 13], weatherData[:, 5], weatherData[:, 8], weatherData[:, 11], weatherData[:, 6], weatherData[:, 9]]

        self.time["timeSteps"] = int(self.time["dataLength"] / self.time["timeResolution"])

        # load the holidays
        if self.site["TRYYear"] == "TRY2015":
            self.calendar["holidays"] = self.get_holidays(country_code="DE", year=2015)
        elif self.site["TRYYear"] == "TRY2045":
            self.calendar["holidays"] = self.get_holidays(country_code="DE", year=2045)

        # interpolate input data to achieve required data resolution
        # transformation from values for points in time to values for time intervals
        self.site["SunDirect"] = np.interp(np.arange(0, self.time["dataLength"] + 1, self.time["timeResolution"]),      # Direct horizontal radiation
                                           np.arange(0, self.time["dataLength"] + 1, self.time["dataResolution"]),
                                           temp_sunDirect)[0:-1]
        self.site["SunDiffuse"] = np.interp(np.arange(0, self.time["dataLength"] + 1, self.time["timeResolution"]),     # Diffuse horizontal radiation
                                            np.arange(0, self.time["dataLength"] + 1, self.time["dataResolution"]),
                                            temp_sunDiff)[0:-1]
        self.site["T_e"] = np.interp(np.arange(0, self.time["dataLength"] + 1, self.time["timeResolution"]),
                                     np.arange(0, self.time["dataLength"] + 1, self.time["dataResolution"]),
                                     temp_tempe)[0:-1]
        self.site["wind_speed"] = np.interp(np.arange(0, self.time["dataLength"] + 1, self.time["timeResolution"]),
                                            np.arange(0, self.time["dataLength"] + 1, self.time["dataResolution"]),
                                            temp_wind)[0:-1]
        self.site["r_humidity"] = np.interp(np.arange(0, self.time["dataLength"] + 1, self.time["timeResolution"]),
                                            np.arange(0, self.time["dataLength"] + 1, self.time["dataResolution"]),
                                            temp_rhum)[0:-1]
        self.site["pressure"] = np.interp(np.arange(0, self.time["dataLength"] + 1, self.time["timeResolution"]),
                                            np.arange(0, self.time["dataLength"] + 1, self.time["dataResolution"]),
                                            temp_pre)[0:-1]
        self.site["ssw"] = np.interp(np.arange(0, self.time["dataLength"] + 1, self.time["timeResolution"]),
                                        np.arange(0, self.time["dataLength"] + 1, self.time["dataResolution"]),
                                        1 - np.clip(temp_ssw, 0, 8) / 8.0)[0:-1]

        self.site["SunTotal"] = self.site["SunDirect"] + self.site["SunDiffuse"] # This is the GHI (Global Horizontal Irradiance)

        # Load other site-dependent values based on DIN/TS 12831-1:2020-04 and VDI 2078-2015 (KLZ)
        filePath = os.path.join(self.filePath, 'site_data_with_KLZ.txt')
        site_data = pd.read_csv(filePath, delimiter='\t', dtype={'Zip': str})

        # Filter data for the specific zip code
        filtered_data = site_data[site_data['Zip'] == self.site["zip"]]

        # extract the needed values
        self.site["altitude"] = filtered_data.iloc[0]['Altitude']
        self.site["location"] = [filtered_data.iloc[0]['Latitude'],filtered_data.iloc[0]['Longitude']]
        self.site["T_ne"] = filtered_data.iloc[0]['T_ne'] # norm outside temperature for calculating the design heat load
        self.site["T_me"] = filtered_data.iloc[0]['T_me'] # mean annual temperature for calculating the design heat load

        # KLZ added to site_data based on nearest VDI station (generate_klz_site_data.py)
        klz = filtered_data.iloc[0]['KLZ']
        # Cooling limit temperatures based on Cooling Laod Zones (Kühllastzonen)
        # Calculated based on estimated amplitude based on VDI 2078 p. 117
        # To account for thermal mass and avoid outliers, T_me is used as average plus amplitude
        vdi_climate_data = {
            1: (23.3, 6.7),  # Zone 1 (Cool)
            2: (24.1, 7.4),  # Zone 2 (Moderate)
            3: (25, 8.0),  # Zone 3 (Warm)
            4: (26.1, 8.4),  # Zone 4 (Hot)
        }

        # Calculation: T_max = T_me + Amplitude
        if klz in vdi_climate_data:
            t_mean, amplitude = vdi_climate_data[klz]
            self.site["T_design_cooling"] = t_mean + amplitude
        else:
            # Fallback (Standard Zone 3)
            t_mean, amplitude = vdi_climate_data[3]
            self.site["T_design_cooling"] = t_mean + amplitude

        # Calculate solar irradiance per surface direction - S, W, N, E, Roof represented by angles gamma and beta
        global sun
        sun = Sun(filePath=self.filePath)
        self.site["SunRad"] = sun.getSolarGains(initialTime=0,
                                        timeDiscretization=self.time["timeResolution"],
                                        timeSteps=self.time["timeSteps"],
                                        timeZone=self.site["timeZone"],
                                        location=self.site["location"],
                                        altitude=self.site["altitude"],
                                        beta=[90, 90, 90, 90, 0],
                                        gamma=[0, 90, 180, 270, 0],
                                        beamRadiation=self.site["SunDirect"],
                                        diffuseRadiation=self.site["SunDiffuse"],
                                        albedo=self.site["albedo"])

        # calculate the soil temperature profile
        dt = self.time["timeResolution"] / self.time["dataResolution"]
        calculate_soil_temperature(self, dt)
        self.generateWasteHeatProfiles()

    def generateWasteHeatProfiles(self):
        """Return source-side hourly profiles independently of the heat network."""
        reference = self.waste_heat_reference
        if reference is None:
            return None
        library = None
        if reference.site_type not in ("data_center_air", "data_center_liquid", "wastewater_treatment_effluent"):
            path = self.waste_heat_config.profile_library
            if path is not None or DEFAULT_PROFILE_LIBRARY.is_file():
                library = load_pfa_profile_library(path if path is not None else DEFAULT_PROFILE_LIBRARY)
        self.waste_heat_profiles = generate_hourly_waste_heat(
            reference, first_weekday=self.initial_day if self.initial_day is not None else 3,
            pfa_library=library, profile_mode=self.waste_heat_config.profile_mode,
        )
        if self.waste_heat_profiles.streams[0].timing_basis == "UNCHARACTERIZED_NO_PFA_TEMPLATE":
            warnings.warn(f"No PfA profile template for {reference.site_type}; heat remains uncharacterized.", stacklevel=2)
        return self.waste_heat_profiles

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
        return "+" in building_type

    def combine_mixed_building_demands(self, saveUserProfiles):
        """
        Combine demand profiles from split mixed-use buildings back into a single building.
        This should be called after generateDemands() but before designDecentralDevices().

        Creates a new combined building with summed demand profiles.
        Both main and secondary buildings are deleted, replaced by the combined building.
        An Excel file is created for each combined building showing all demand profiles.

        Returns
        -------
        None
        """
        # Find all mixed building parts grouped by parent ID
        mixed_buildings = {}
        for idx, building in enumerate(self.district):
            if building["buildingFeatures"].get("is_mixed_part", False):
                parent_id = building["buildingFeatures"]["mixed_parent_id"]
                if parent_id not in mixed_buildings:
                    mixed_buildings[parent_id] = []
                mixed_buildings[parent_id].append((idx, building))

        if mixed_buildings:
            print(f"Found {len(mixed_buildings)} mixed-use building groups to recombine.")

        # Combine each group of mixed buildings
        buildings_to_remove = []
        buildings_to_add = []

        for parent_id, buildings in mixed_buildings.items():
            if len(buildings) < 2:
                continue

            # Find main and secondary buildings
            main_idx, main_building = None, None
            secondary_idx, secondary_building = None, None

            for idx, building in buildings:
                if building["buildingFeatures"]["mixed_role"] == "main":
                    main_idx, main_building = idx, building
                elif building["buildingFeatures"]["mixed_role"] == "secondary":
                    secondary_idx, secondary_building = idx, building

            if main_building is None or secondary_building is None:
                continue

            # Create a NEW combined building based on the original building features
            combined_building = {}

            # Copy building features from main building (which has original_bldg_id)
            combined_building["buildingFeatures"] = main_building["buildingFeatures"].copy()

            # Update building type to show it's mixed
            main_type = main_building["buildingFeatures"]["building"]
            secondary_type = secondary_building["buildingFeatures"]["building"]
            combined_building["buildingFeatures"]["building"] = f"{main_type}+{secondary_type}"

            # Sum up total area from both parts
            combined_building["buildingFeatures"]["area"] = (
                main_building["buildingFeatures"]["area"] +
                secondary_building["buildingFeatures"]["area"])

            # Mark as combined and remove mixed-part flags
            combined_building["buildingFeatures"]["is_mixed_combined"] = True
            combined_building["buildingFeatures"] = combined_building["buildingFeatures"].drop(
                labels=["is_mixed_part", "mixed_role", "mixed_parent_id"], errors="ignore")

            # Create unique name for combined building
            combined_building["unique_name"] = f"{self.scenario_name}_{parent_id}_{main_type}+{secondary_type}"

            # Copy envelope and user objects from main building
            combined_building["envelope"] = copy.deepcopy(main_building["envelope"])

            # Create new user object with combined demands
            combined_building["user"] = copy.deepcopy(main_building["user"])

            # Combine all demand profiles by summing (element-wise with numpy arrays)
            combined_building["user"].elec = np.array(np.array(main_building["user"].elec) + np.array(secondary_building["user"].elec))
            combined_building["user"].dhw = np.array(np.array(main_building["user"].dhw) + np.array(secondary_building["user"].dhw))
            combined_building["user"].dhw_minutely = np.array(np.array(main_building["user"].dhw_minutely) + np.array(secondary_building["user"].dhw_minutely))
            combined_building["user"].heat = np.array(np.array(main_building["user"].heat) + np.array(secondary_building["user"].heat))
            combined_building["user"].cooling = np.array(np.array(main_building["user"].cooling) + np.array(secondary_building["user"].cooling))
            combined_building["user"].gains = np.array(np.array(main_building["user"].gains) + np.array(secondary_building["user"].gains))
            combined_building["user"].occ = np.array(np.array(main_building["user"].occ) + np.array(secondary_building["user"].occ))

            combined_building["user"].EV_carcharging_ondemand = np.array(np.array(main_building["user"].EV_carcharging_ondemand) + np.array(secondary_building["user"].EV_carcharging_ondemand))
            combined_building["user"].EV_carprofile = np.array(np.array(main_building["user"].EV_carprofile) + np.array(secondary_building["user"].EV_carprofile))
            combined_building["user"].ice_carprofile = np.array(np.array(main_building["user"].ice_carprofile) + np.array(secondary_building["user"].ice_carprofile))

            # Combine EV capacities
            cap_main = main_building["user"].ev_capacity if main_building["user"].ev_capacity is not None else []
            cap_sec = secondary_building["user"].ev_capacity if secondary_building["user"].ev_capacity is not None else []

            # Ensure values are lists to prevent addition errors
            if isinstance(cap_main, (int, float)): cap_main = [cap_main]
            if isinstance(cap_sec, (int, float)): cap_sec = [cap_sec]

            combined_building["user"].ev_capacity = list(cap_main) + list(cap_sec)

            # Combine individual car profiles and reassign unique IDs
            cars_main = main_building["user"].individual_car_profiles.copy() if hasattr(main_building["user"], "individual_car_profiles") and main_building["user"].individual_car_profiles else []
            cars_sec = secondary_building["user"].individual_car_profiles.copy() if hasattr(secondary_building["user"], "individual_car_profiles") and secondary_building["user"].individual_car_profiles else []

            combined_building["user"].individual_car_profiles = []
            new_car_id = 0

            for car in cars_main:
                car_copy = car.copy()
                car_copy["car_id"] = new_car_id
                combined_building["user"].individual_car_profiles.append(car_copy)
                new_car_id += 1

            for car in cars_sec:
                car_copy = car.copy()
                car_copy["car_id"] = new_car_id
                combined_building["user"].individual_car_profiles.append(car_copy)
                new_car_id += 1

            # Sum up user counts differentiate if residential or non-residential
            if main_type in {"SFH", "TH", "MFH", "AB"}:
                combined_building["user"].nb_res_flats = main_building["user"].nb_units
                combined_building["user"].nb_res_occ = main_building["user"].nb_occ.copy()
                combined_building["user"].nb_nonres_flats = secondary_building["user"].nb_units
                combined_building["user"].nb_nonres_occ = secondary_building["user"].nb_occ
            elif secondary_type in {"SFH", "TH", "MFH", "AB"}:
                combined_building["user"].nb_res_flats = secondary_building["user"].nb_units
                combined_building["user"].nb_res_occ = secondary_building["user"].nb_occ.copy()
                combined_building["user"].nb_nonres_flats = main_building["user"].nb_units
                combined_building["user"].nb_nonres_occ = main_building["user"].nb_occ
            else: raise Exception(f"At least one part of the mixed building has to be residential. Please check building types for {combined_building['unique_name']}.")

            combined_building["user"].nb_units = main_building["user"].nb_units + secondary_building["user"].nb_units
            combined_building["user"].nb_occ = np.concatenate([main_building["user"].nb_occ, secondary_building["user"].nb_occ])

            # sum up the design loads for heating and cooling
            combined_building["envelope"].heatload = main_building["envelope"].heatload + secondary_building["envelope"].heatload
            combined_building["envelope"].bivalent = main_building["envelope"].bivalent + secondary_building["envelope"].bivalent
            combined_building["envelope"].heatlimit = main_building["envelope"].heatlimit + secondary_building["envelope"].heatlimit
            combined_building["envelope"].coolingload = main_building["envelope"].coolingload + secondary_building["envelope"].coolingload

            # Adjust areas from envelope:
            combined_building["envelope"].A = {}

            main_A = main_building["envelope"].A
            sec_A = secondary_building["envelope"].A

            # 1. Sum total area:
            combined_building["envelope"].A['f'] = main_A['f']+ sec_A['f']

            # 2. Sum up all opaque areas (walls, roof, floor, etc.)
            combined_building["envelope"].A['opaque'] = {}
            all_keys = set(main_A.get('opaque', {}).keys()).union(set(sec_A.get('opaque', {}).keys()))
            for key in all_keys:
                combined_building["envelope"].A['opaque'][key] = main_A['opaque'].get(key, 0) + sec_A['opaque'].get(key, 0)

            # 3. Sum up all window areas
            combined_building["envelope"].A['window'] = {}
            all_keys = set(main_A.get('window', {}).keys()).union(set(sec_A.get('window', {}).keys()))
            for key in all_keys:
                combined_building["envelope"].A['window'][key] = main_A['window'].get(key, 0) + sec_A['window'].get(key, 0)

            print(f"Combined mixed building {parent_id}: "
                  f"{main_type} + {secondary_type} → NEW combined building")

            # Save combined profiles to Excel file
            if saveUserProfiles:
                self.saveProfiles(name=combined_building["unique_name"],
                                  elec=combined_building["user"].elec,
                                  dhw=combined_building["user"].dhw,
                                  dhw_minutely=combined_building["user"].dhw_minutely,
                                  occ=combined_building["user"].occ,
                                  gains=combined_building["user"].gains,
                                  EV_carcharging_ondemand=combined_building["user"].EV_carcharging_ondemand,
                                  EV_carprofile=combined_building["user"].EV_carprofile,
                                  nb_units=combined_building["user"].nb_units,
                                  nb_occ=combined_building["user"].nb_occ,
                                  ev_capacity=combined_building["user"].ev_capacity or [0],
                                  ice_carprofile=combined_building["user"].ice_carprofile,
                                  heatload=combined_building["envelope"].heatload,
                                  bivalent=combined_building["envelope"].bivalent,
                                  heatlimit=combined_building["envelope"].heatlimit,
                                  coolingload=combined_building["envelope"].coolingload,
                                  envelope_areas=combined_building["envelope"].A,
                                  path=os.path.join(self.resultPath, 'demands'),
                                  individual_car_profiles=combined_building["user"].individual_car_profiles)

            # Mark both buildings for removal
            buildings_to_remove.append(main_idx)
            buildings_to_remove.append(secondary_idx)

            # Add new combined building to the list
            buildings_to_add.append(combined_building)

        # Remove both main and secondary buildings (in reverse order to maintain indices)
        for idx in sorted(buildings_to_remove, reverse=True):
            del self.district[idx]

        # Add all new combined buildings to the district
        for combined_building in buildings_to_add:
            self.district.append(combined_building)

        # Rebuild building_dict completely for ALL buildings
        # After removing/adding buildings, indices have shifted
        self.building_dict = {}
        for idx, building in enumerate(self.district):
            if "original_bldg_id" in building["buildingFeatures"]:
                original_id = building["buildingFeatures"]["original_bldg_id"]
                self.building_dict[original_id] = idx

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
        duration = datetime.timedelta(minutes=1)
        num_sfh = 0
        num_mfh = 0
        name_pool = []
        self.building_dict = {}

        # initialize buildings for scenario
        # loop over all buildings
        for bldg_id, row in self.scenario.iterrows():
            bldg_id = str(bldg_id)
            building = {}

            # Store features of the observed building
            building["buildingFeatures"] = row.copy()
            building["buildingFeatures"]["original_bldg_id"] = bldg_id

            # Unique name = "<scenario>_<id>_<building type>"
            name = f"{self.scenario_name}_{bldg_id}_{row['building']}"
            if name in name_pool:
                print(f"Duplicate name: {name}, skipping")
                continue
            name_pool.append(name)

            building["unique_name"] = name
            self.district.append(building)
            self.building_dict[bldg_id] = len(self.district) - 1

            # Count for time estimate #* Does not account for mixed-use and non-residential buildings
            if row["building"] in ("SFH", "TH"):
                num_sfh += 1
            elif row["building"] in ("MFH", "AB"):
                num_mfh += 1

        # Rough time estimate
        duration += datetime.timedelta(seconds=3 * num_sfh + 12 * num_mfh)
        print(f"This calculation will take about {duration}.")

        self.split_mixed_buildings()

    def split_mixed_buildings(self):
        """
        Splits mixed-use buildings into main and secondary building parts.
        """
        bldgs = self.design_building_data

        buildings_to_process = []
        buildings_to_skip = []

        for idx, building in enumerate(self.district):
            if self.is_mixed_building(building["buildingFeatures"]["building"]):
                # This building needs to be split - we'll handle it separately
                buildings_to_skip.append(idx)

                # Split the building type
                building_types = building["buildingFeatures"]["building"].split("+")
                main_type = building_types[0]
                secondary_type = building_types[1]

                total_area = building["buildingFeatures"]["area"]

                # Calculate number of floors for the main building type
                main_building_long = bldgs["buildings_long"][bldgs["buildings_short"].index(main_type)]

                # Calculate floors based on main building type
                if main_building_long == "single_family_house":
                    one_floor_area = rd.randint(*self._get_one_floor_area_range_res(main_building_long))
                    total_floors = max(2, round(total_area / one_floor_area))
                elif main_building_long == "terraced_house":
                    one_floor_area = rd.randint(*self._get_one_floor_area_range_res(main_building_long))
                    total_floors = max(2, round(total_area / one_floor_area))
                elif main_building_long == "multi_family_house":
                    one_floor_area = rd.randint(*self._get_one_floor_area_range_res(main_building_long))
                    total_floors = max(2, round(total_area / one_floor_area))
                    if total_floors > 8: total_floors = 8
                elif main_building_long == "apartment_block":
                    one_floor_area = rd.randint(*self._get_one_floor_area_range_res(main_building_long))
                    total_floors = max(3, round(total_area / one_floor_area))
                else:
                    # Generate a NonResidential building and get number of floors
                    retrofit_level = bldgs["retrofit_long_non_residential"][bldgs["retrofit_short_non_residential"].index(building["buildingFeatures"]["retrofit"])]
                    construction_type = bldgs["construction_type_long"][bldgs["construction_type_short"].index(building["buildingFeatures"]["construction_type"])]

                    temp_building = NonResidential(
                        usage=main_type,
                        name="NonResidentialBuilding",
                        year_of_construction=building["buildingFeatures"]["year"],
                        net_leased_area=building["buildingFeatures"]["area"],          # Total net leased area of the building, or of the building part if it is a mixed-use building.
                        total_building_area=(                                          # Total net leased area of building
                            building["buildingFeatures"]["area"] if self.total_building_area is None
                            else self.total_building_area),
                        construction_type=construction_type,
                        retrofit_level=retrofit_level,
                        number_of_floors=None
                        )
                    total_floors = max(2,int(temp_building.get_number_of_floors())) # If building is split it needs at least two floors
                    del temp_building

                # Recalculate one_floor_area based on total area and total floors to ensure consistency
                one_floor_area = total_area / total_floors

                # Allocate 1 floor to secondary, rest to main (main must have at least 1)
                secondary_floors = 1
                main_floors = total_floors - secondary_floors

                # Calculate areas based on floors
                secondary_area = one_floor_area * secondary_floors
                main_area = total_area - secondary_area

                # Create main building
                main_building = {}
                main_row = building["buildingFeatures"].copy()
                main_row["building"] = main_type
                main_row["area"] = main_area
                main_row["is_mixed_part"] = True
                main_row["mixed_parent_id"] = building["buildingFeatures"]["original_bldg_id"]
                main_row["mixed_role"] = "main"
                main_row["fixed_floors"] = main_floors

                main_building["buildingFeatures"] = main_row
                main_building["unique_name"] = f"{self.scenario_name}_{idx}_{main_type}_Main"
                buildings_to_process.append(main_building)

                # Create secondary building
                secondary_building = {}
                secondary_row = building["buildingFeatures"].copy()
                secondary_row["building"] = secondary_type
                secondary_row["area"] = secondary_area
                secondary_row["is_mixed_part"] = True
                secondary_row["mixed_parent_id"] = building["buildingFeatures"]["original_bldg_id"]
                secondary_row["mixed_role"] = "secondary"
                secondary_row["fixed_floors"] = secondary_floors

                secondary_building["buildingFeatures"] = secondary_row
                secondary_building["unique_name"] = f"{self.scenario_name}_{idx}_{secondary_type}_Secondary"
                buildings_to_process.append(secondary_building)

                print(f"Split mixed building {building['buildingFeatures']['original_bldg_id']}: "
                      f"{building['buildingFeatures']['building']} (Total: {total_area:.0f} m², {total_floors} floors) -> "
                      f"{main_type} ({main_area:.0f} m², {main_floors} floors) + "
                      f"{secondary_type} ({secondary_area:.0f} m², {secondary_floors} floor)")

        # Replace district with processed buildings
        new_district = []
        for idx, building in enumerate(self.district):
            if idx not in buildings_to_skip:
                new_district.append(building)
        new_district.extend(buildings_to_process)
        self.district = new_district

        # Rebuild building_dict
        self.building_dict = {}
        for idx, building in enumerate(self.district):
            if "original_bldg_id" in building["buildingFeatures"]:
                original_id = building["buildingFeatures"]["original_bldg_id"]
                # Native sections have distinct input IDs; generated splits share the parent ID.
                if (building["buildingFeatures"].get("mixed_role") == "main"
                        or not building["buildingFeatures"].get("is_mixed_part", False)
                        or original_id != building["buildingFeatures"].get("mixed_parent_id")):
                    self.building_dict[original_id] = idx

    # Helper function to get floor area range for residential building types based on TABULA typology
    def _get_one_floor_area_range_res(self, building_type):
        """
        Floor area ranges for different residential building types based on the TABULA German Building Typology

        Returns
        -------
        tuple
            A tuple containing the minimum and maximum floor area for one floor of the given building type.
        """
        if building_type == "single_family_house":
            return (62, 115) # Source: TABULA German Building Typology
        elif building_type == "terraced_house":
            return (50, 73) # Source: TABULA German Building Typology
        elif building_type == "multi_family_house":
            return (102, 971) # Source: TABULA German Building Typology
        elif building_type == "apartment_block":
            return (350, 540) # Source: TABULA German Building Typology
        else: raise ValueError(f"Unknown building type for residential floor area estimation according to TABULA: {building_type}")

    def generateBuildings(self):
        """
        Load building envelope and user data.

        Returns
        -------
        None.
        """

        # %% load general building information
        # contains definitions and parameters that affect all buildings
        bldgs = self.design_building_data

        # %% create TEASER project
        # create one project for the whole district
        prj = Project()
        prj.name = self.scenario_name

        for building in self.district:

            # convert short names into designation needed for TEASER
            building_type = bldgs["buildings_long"][bldgs["buildings_short"].index(building["buildingFeatures"]["building"])]

            # add buildings to TEASER project
            if building_type in {"single_family_house", "multi_family_house", "terraced_house", "apartment_block"}:
                retrofit_level = bldgs["retrofit_long"][bldgs["retrofit_short"].index(building["buildingFeatures"]["retrofit"])]
                if retrofit_level == "tabula_retrofit":
                    construction_data = 'tabula_de_retrofit'
                elif retrofit_level == "tabula_adv_retrofit":
                    construction_data = 'tabula_de_adv_retrofit'
                else:
                    # tabula standard
                    construction_data = 'tabula_de_standard'

                # Determining the number of floors in a building based on its type.
                # The method estimates the number of floors by:
                # - Assigning a range of possible floor areas per level based on building type.
                # - Randomly selecting a value within the assigned range using the TABULA German Building Typology.
                # - Calculating the total number of floors by dividing the building’s total floor area
                #   by the selected single-floor area.

                # Check if floors are already fixed those are used (from mixed building splitting)
                if "fixed_floors" in building["buildingFeatures"]:
                    number_of_floors = building["buildingFeatures"]["fixed_floors"]
                elif building_type == "single_family_house":
                    one_floor_area = rd.randint(*self._get_one_floor_area_range_res(building_type))
                    # Calculate the number of floors, rounding to the nearest integer and ensuring at least 1
                    number_of_floors = max(1, round(building["buildingFeatures"]["area"] / one_floor_area))

                elif building_type == "terraced_house":
                    one_floor_area = rd.randint(*self._get_one_floor_area_range_res(building_type))  # Source: TABULA German Building Typology
                    # Calculate the number of floors, rounding to the nearest integer and ensuring at least 1
                    number_of_floors = max(1, round(building["buildingFeatures"]["area"] / one_floor_area))

                elif building_type == "multi_family_house":
                    # Generate a valid one-floor area and number of floors in one step
                    one_floor_area = rd.randint(*self._get_one_floor_area_range_res(building_type)) # Source: TABULA German Building Typology
                    # Calculate the number of floors, rounding to the nearest integer and ensuring at least 2
                    number_of_floors = max(2, round(building["buildingFeatures"]["area"] / one_floor_area))
                    # Cap the number of floors to a maximum of 8
                    if number_of_floors > 8:
                        number_of_floors = 8

                elif building_type == "apartment_block":
                    one_floor_area = rd.randint(*self._get_one_floor_area_range_res(building_type))  # Source: TABULA German Building Typology
                    # Calculate the number of floors, rounding to the nearest integer and ensuring at least 3
                    number_of_floors = max(3, round(building["buildingFeatures"]["area"] / one_floor_area))

                # Determining the typical floor height based on the building's construction year.
                # Older buildings (constructed before 1960) generally have higher ceilings, while newer buildings
                # (built from 1960 onwards) tend to have lower ceilings.
                # Source: https://www.wohnung.com/ratgeber/418/alt-und-neubau-deckenhoehe

                if building["buildingFeatures"]["year"] < 1960:
                    height_of_floors = 3.3  # m
                elif building["buildingFeatures"]["year"] >= 1960:
                    height_of_floors = 2.5  # m

                # add buildings to TEASER project
                prj.add_residential(name="ResidentialBuildingTabula",
                                    geometry_data="tabula_de_" + building_type,
                                    construction_data=construction_data,
                                    year_of_construction=building["buildingFeatures"]["year"],
                                    number_of_floors=number_of_floors,
                                    height_of_floors=height_of_floors,
                                    net_leased_area=building["buildingFeatures"]["area"])

                if building["buildingFeatures"].get("is_mixed_part", False):
                    if isinstance(prj, Project):
                        mixed_res_part = prj.buildings[-1]
                        for r in mixed_res_part.thermal_zones[0].ground_floors:
                            # Ensure no ground area for the residential part.
                            r.area = 1e-9 # Set to a very small value to avoid division by zero errors in Envelope calculations

                building["buildingFeatures"] = building["buildingFeatures"].copy()
                building["buildingFeatures"]["id_teaser"] = len(prj.buildings) - 1

                # %% create envelope object
                # containing all physical data of the envelope

                if self.design_building_data["thermal_model_type"] == "5R1C":
                    Envelope = Envelope_5R1C
                    building["thermal_model"] = "5R1C"
                elif self.design_building_data["thermal_model_type"] == "7R2C":
                    Envelope = Envelope_7R2C
                    building["thermal_model"] = "7R2C"
                else:
                    raise ValueError(f"Unknown thermal_model_type: {self.design_building_data['thermal_model_type']}")

                building["envelope"] = Envelope(prj=prj,
                                                building_params=building["buildingFeatures"],
                                                site=self.site,
                                                construction_data=construction_data,
                                                physics=self.physics,
                                                design_building_data=self.design_building_data,
                                                file_path=self.filePath,
                                                SIA2024=self.SIA2024)

            else:

                retrofit_level = bldgs["retrofit_long_non_residential"][bldgs["retrofit_short_non_residential"].index(building["buildingFeatures"]["retrofit"])]
                construction_type = bldgs["construction_type_long"][bldgs["construction_type_short"].index(building["buildingFeatures"]["construction_type"])]

                if "fixed_floors" in building["buildingFeatures"]:
                    number_of_floors = building["buildingFeatures"]["fixed_floors"]
                else:
                    number_of_floors = None # No information about the number of floors is given

                nrb_prj = NonResidential(
                        usage=building["buildingFeatures"]["building"],
                        name="NonResidentialBuilding",
                        year_of_construction=building["buildingFeatures"]["year"],
                        net_leased_area=building["buildingFeatures"]["area"],          # Total net leased area of the building, or of the building part if it is a mixed-use building.
                        total_building_area=(                                          # Total net leased area of building
                            building["buildingFeatures"]["area"] if self.total_building_area is None
                            else self.total_building_area),
                        construction_type=construction_type,
                        retrofit_level=retrofit_level,
                        number_of_floors=number_of_floors,
                        is_mixed_part=building["buildingFeatures"].get("is_mixed_part", False)
                        )

                # %% create envelope object
                # containing all physical data of the envelope
                # NOTE: For non-residential buildings, the available input data
                # only supports the 5R1C thermal model. A 7R2C mode is not
                # feasible here due to missing parameters for VDI 6007 modeling.

                Envelope = Envelope_5R1C
                building["thermal_model"] = "5R1C"

                building["envelope"] = Envelope(prj=nrb_prj,
                                                building_params=building["buildingFeatures"],
                                                site=self.site,
                                                construction_data=construction_type,
                                                physics=self.physics,
                                                design_building_data=self.design_building_data,
                                                file_path=self.filePath,
                                                SIA2024=self.SIA2024)

            # %% create user object
            # containing number occupants, electricity demand,...
            building["user"] = Users(building=building["buildingFeatures"]["building"],
                                     area=building["buildingFeatures"]["area"],
                                     year_of_construction=building["buildingFeatures"]["year"],
                                     retrofit=building["buildingFeatures"]["retrofit"],
                                     SIA2024=self.SIA2024)

            night_setback = building["buildingFeatures"]["night_setback"]
            # %% calculate design heat loads
            # at norm outside temperature
            building["envelope"].heatload = building["envelope"].calcHeatLoad(site=self.site, method="design", night_setback = night_setback)
            # at bivalent temperature
            building["envelope"].bivalent = building["envelope"].calcHeatLoad(site=self.site, method="bivalent", night_setback = night_setback)
            # at heating limit temperature
            building["envelope"].heatlimit = building["envelope"].calcHeatLoad(site=self.site, method="heatlimit", night_setback = night_setback)
            # %% calculate design cooling load
            building["envelope"].coolingload = building["envelope"].calcCoolingLoad(site=self.site, nb_occ=np.sum(building["user"].nb_occ))

            index = bldgs["buildings_short"].index(building["buildingFeatures"]["building"])
            building["buildingFeatures"]["mean_drawoff_dhw"] = bldgs["mean_drawoff_vol_per_day"][index]

    def generateDemands(self, calcUserProfiles=True, saveUserProfiles=True, max_threads=8, gen_cars=None,
                        parallelization="multiprocessing", task_level=None, profile_seed=None,
                        combine_mixed_profiles=True):
        """Generate or load demands, choosing car modelling from the district by default.

        With gen_cars=None, include cars for every building if any building has
        an EV share above zero. Otherwise skip all vehicle profiles. Pass True
        to include conventional cars even without EVs, or False to skip cars.
        The same choice applies when loading saved profiles.

        parallelization defaults to "multiprocessing"; "threading" remains
        available explicitly. max_threads limits workers for either backend and
        defaults to eight, capped by CPU count and the number of process tasks.
        Process-based runs must start from an if __name__ == "__main__" guard.
        task_level=None selects flat tasks for new process-based generation,
        or building tasks for loading saved profiles or explicit threading.
        task_level="flat" uses one shared process pool for residential flats,
        then calculates heating/cooling and saves once per building. Flat mode
        uses separate per-flat random streams; its numerical realization differs
        from the legacy building-level stream, but is independent of worker
        count when the initialized inputs and starting seed are held fixed.
        profile_seed=None retains legacy random streams. An explicit nonnegative
        seed gives each unique building name a stable multiprocessing stream,
        independent of which completed buildings have been filtered out.
        Set combine_mixed_profiles=False to retain separate thermal sections for
        network sizing; sections at the same physical building share a connection.
        """
        started = time.perf_counter()
        if gen_cars is None:
            gen_cars = any(building["buildingFeatures"]["EV"] > 0 for building in self.district)
        if parallelization not in {"threading", "multiprocessing"}:
            raise ValueError("parallelization must be 'threading' or 'multiprocessing'")
        if profile_seed is not None and parallelization != "multiprocessing":
            raise ValueError("Explicit profile_seed requires multiprocessing")
        if task_level is None:
            task_level = "flat" if parallelization == "multiprocessing" and calcUserProfiles else "building"
        if task_level not in {"building", "flat"}:
            raise ValueError("task_level must be 'building' or 'flat'")
        if task_level == "flat" and (parallelization != "multiprocessing" or not calcUserProfiles):
            raise ValueError("Flat tasks require multiprocessing and calcUserProfiles=True")
        if max_threads < 1:
            raise ValueError("max_threads must be at least 1")

        # Thread count is limited by the maximum available CPU cores. Using more threads than cores usually provides no additional benefit but requires more temporary storage.
        max_threads = min(max_threads, os.cpu_count() or 1)

        if calcUserProfiles and any(
                building["buildingFeatures"]["building"] in {"SFH", "TH", "MFH", "AB"}
                for building in self.district):
            _preload_richardson_occupancy_matrices()

        args_list = [(self, building, calcUserProfiles, saveUserProfiles, gen_cars) for building in self.district]

        self.buildings_total = len(self.district)
        self.buildings_completed = 0

        results = [] # Store results from worker processes

        self.save_progress()

        if parallelization == "multiprocessing":
            # Send common inputs once per process, not the entire Datahandler
            # (including every other building) with every task.
            context = {name: getattr(self, name) for name in (
                "site", "calendar", "time", "decentral_device_data", "resultPath",
                "initial_day", "design_building_data", "profile_input_path",
            )}
            task_count = sum(b["user"].nb_flats if b["user"].is_residential else 1
                             for b in self.district) if task_level == "flat" else len(self.district)
            max_threads = min(max_threads, 61, max(1, task_count))
            seeds = _demand_seeds(self.district, profile_seed)
            executor = ProcessPoolExecutor(
                max_workers=max_threads, mp_context=get_context("spawn"),
                initializer=_initialize_demand_process, initargs=(context,),
            )
        else:
            executor = ThreadPoolExecutor(max_workers=max_threads)

        with executor:
            if task_level == "flat":
                completed_results = _generate_flat_district(
                    self, executor, seeds, saveUserProfiles, gen_cars,
                )
            elif parallelization == "multiprocessing":
                futures = [executor.submit(_generate_demands_process,
                           (building, calcUserProfiles, saveUserProfiles, gen_cars, int(seed)))
                           for building, seed in zip(self.district, seeds)]
                completed_results = (future.result() for future in as_completed(futures))
            else:
                futures = [executor.submit(generate_demands_worker_wrapper, args) for args in args_list]
                completed_results = (future.result() for future in as_completed(futures))
            for result in completed_results:
                self.buildings_completed += 1
                results.append(result)
                self.save_progress()
                print(
                    f"building {self.buildings_completed}/{self.buildings_total} calculated "
                    f"({(self.buildings_completed / self.buildings_total) * 100:.1f}%): "
                    f"{result.get('unique_name', '')}"
                )

        for result in results:
            building = next(b for b in self.district if b["unique_name"] == result["unique_name"])
            building["user"].elec = result["elec"]
            building["user"].dhw = result["dhw"]
            building["user"].dhw_minutely = result["dhw_minutely"]
            building["user"].cooling = result["cooling"]
            building["user"].heat = result["heating"]
            building["user"].occ = result["occ"]
            building["user"].EV_carcharging_ondemand =  result["EV_carcharging_ondemand"]
            building["user"].EV_carprofile = result["EV_carprofile"]
            building["user"].ev_capacity = result.get("ev_capacity")
            building["user"].ice_carprofile = result["ice_carprofile"]
            building["user"].gains = result["gains"]
            building["user"].nb_units = result["nb_units"]
            building["user"].nb_occ = result["nb_occ"]
            building["user"].individual_car_profiles = result.get("individual_car_profiles", [])
            if parallelization == "multiprocessing":
                # Preserve all worker-side fields, including indoor temperatures
                # and annual demand totals, not just the exported profile arrays.
                building["user"] = result["user"]
            building["envelope"] = result["envelope"]
            building_features = building["buildingFeatures"].copy()
            building_features["night_setback"] = result["night_setback"]
            building["buildingFeatures"] = building_features

        self.save_progress()

        print(f"Finished generating demands with {parallelization}!")

        # Combine demand profiles for mixed-use buildings
        if combine_mixed_profiles:
            self.combine_mixed_building_demands(saveUserProfiles)

        self.demand_timings = {result["unique_name"]: result["timings"] for result in results}
        self.demand_generation_seconds = time.perf_counter() - started
        print(f"Demand generation wall time: {self.demand_generation_seconds:.2f} s")
        print("Per-building elapsed times (overlap across workers; not CPU times):")
        if task_level == "flat":
            print("  Flat profile stages are summed task times; total is the building finishing task only.")
        for name, timings in sorted(self.demand_timings.items(), key=lambda item: item[1]["total"], reverse=True):
            detail = ", ".join(f"{stage}={seconds:.2f}s" for stage, seconds in timings.items())
            print(f"  {name}: {detail}")

    def generate_demands_worker(self, building, calcUserProfiles, saveUserProfiles, gen_cars=True,
                                user_profiles_ready=False):
        """
        :param building:
        :param calcUserProfiles: bool
            True: calculate new user profiles.
            False: load user profiles from file.
            The default is True.
        :param saveUserProfiles: bool
            True for saving calculated user profiles in workspace (Only taken into account if calcUserProfile is True).
            The default is True.
        """
        print(f'starting {building["unique_name"]}')
        started = time.perf_counter()
        timings = {}
        stage_started = started
        warnings.filterwarnings("ignore", category=FutureWarning)

        # calculate or load user profiles
        if calcUserProfiles:
            if not user_profiles_ready:
                building["user"].calcProfiles(
                    site=self.site,
                    holidays=self.calendar["holidays"],
                    time_resolution=self.time["timeResolution"],
                    time_horizon=self.time["dataLength"],
                    building_devices_data=self.decentral_device_data,
                    building=building,
                    path=os.path.join(self.resultPath, 'demands'),
                    initial_day=self.initial_day,
                    gen_cars=gen_cars,
                )

            timings.update(building["user"].profile_timings)
            timings["user_profiles"] = (
                building["user"].profile_generation_seconds if user_profiles_ready
                else time.perf_counter() - stage_started
            )

        else:
            profile_dir = getattr(self, "profile_input_path", None) or os.path.join(self.resultPath, 'demands')
            excel_file = os.path.join(profile_dir, building["unique_name"] + '.xlsx')
            with pd.ExcelFile(excel_file, engine='openpyxl') as excel:
                (building["user"].elec, building["user"].dhw, building["user"].dhw_minutely,
                 building["user"].occ, building["user"].gains,
                 building["user"].EV_carcharging_ondemand,
                 building["user"].EV_carprofile,
                 building["user"].ice_carprofile,
                 building["user"].nb_units,
                 building["user"].nb_main_rooms,
                 building["user"].nb_occ, building["user"].ev_capacity, building["envelope"].heatload,
                 building["envelope"].bivalent,
                 building["envelope"].heatlimit, building["envelope"].coolingload, building["envelope"].A,
                 building["user"].individual_car_profiles) = self._load_profiles_from_excel(excel, gen_cars)
                timings["load_user_profiles"] = time.perf_counter() - stage_started
                stage_started = time.perf_counter()
                heat, cooling = self._load_heating_profiles_from_workbook(excel.book)
                timings["load_heating_cooling"] = time.perf_counter() - stage_started
            print("Load demands of building " + building["unique_name"])

        stage_started = time.perf_counter()
        if building.get("thermal_model") == "5R1C":
            building["envelope"].calcNormativeProperties(self.site["SunRad"], building["user"].gains)
        elif building.get("thermal_model") == "7R2C":
            # Compute VDI6007 params
            building["envelope"]._VDI6007_params(self.site["SunRad"])
            # Compute equivalent temperature
            building["envelope"].calc_theta_eq(self.site, building["user"].gains)
        else:
            raise ValueError(f"Unknown thermal_model_type: {self.design_building_data['thermal_model_type']}")
        timings["thermal_setup"] = time.perf_counter() - stage_started

        night_setback = building["buildingFeatures"]["night_setback"]

        is_cooled = building["buildingFeatures"]["cooling"] # Indicates whether the building is actively cooled

        # calculate or load heating profiles
        stage_started = time.perf_counter()
        if calcUserProfiles:
            building["user"].calcHeatingProfile(site=self.site,
                                                envelope=building["envelope"],
                                                thermal_model=building["thermal_model"],
                                                night_setback=night_setback,
                                                is_cooled=is_cooled,
                                                calendar=self.calendar,
                                                time_resolution=self.time["timeResolution"],
                                                initial_day=self.initial_day)
            timings["heating_cooling"] = time.perf_counter() - stage_started

            if saveUserProfiles:
                # Save the complete workbook once, after all profiles are ready.
                stage_started = time.perf_counter()
                self.saveProfiles(name=building["unique_name"],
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
                                  coolingload=building["envelope"].coolingload,
                                  envelope_areas=building["envelope"].A,
                                  path=os.path.join(self.resultPath, 'demands'),
                                  individual_car_profiles=building["user"].individual_car_profiles,
                                  heat=building["user"].heat,
                                  cooling=building["user"].cooling)
                timings["save_profiles"] = time.perf_counter() - stage_started
        else:
            building["user"].heat = heat
            building["user"].cooling = cooling

        timings["total"] = time.perf_counter() - started
        return timings

    def generateDistrictComplete(self, calcUserProfiles=True, saveUserProfiles=True, topology_option="road", gen_cars=None,
                                parallelization="multiprocessing", task_level=None, combine_mixed_profiles=True):
        """
        All in one solution for district and demand generation.
        Within a clustered time series, data points are aggregated across different time periods
        based on the k-medoids method.

        Parameters
        ----------

        gen_cars: bool or None, optional
            None: include cars district-wide if any building has a positive EV
            share. True: always include cars. False: omit all vehicle profiles.
        calcUserProfiles: bool, optional
            True: calculate new user profiles.
            False: load user profiles from file.
            The default is True.
        saveUserProfiles: bool, optional
            True for saving calculated user profiles in workspace (Only taken into account if calcUserProfile is True).
            The default is True.
        combine_mixed_profiles : bool, optional
            False retains separate mixed-use thermal sections and their temperature
            requirements for shared physical network connections. Default: True.
        fileName_centralSystems : string, optional
            File name of the CSV-file that will be loaded. The default is "central_devices_test".
        saveGenProfiles: bool, optional
            Decision if generation profiles of designed devices will be saved. Just relevant if 'designDevs=True'.
            The default is True.
        designDevs: bool, optional
            Decision if devices will be designed. The default is False.
        clustering: bool, optional
            Decision if profiles will be clustered. The default is False.
        optimization: bool, optional
            Decision if the operation costs for each cluster will be optimized. The default is False.

        Returns
        -------
        None.
        """
        self.generateEnvironment()
        self.initializeBuildings()
        self.generateBuildings()
        self.generateDemands(calcUserProfiles, saveUserProfiles, gen_cars=gen_cars,
                             parallelization=parallelization, task_level=task_level,
                             combine_mixed_profiles=combine_mixed_profiles)
        self.designDecentralDevices(saveGenerationProfiles=True)

        # Check if district uses central energy supply (heat grid)
        has_heat_grid = any(
            building["buildingFeatures"]["heater"] in ("heat_grid", "heat_grid_OEB", "heat_grid_BEB")
            for building in self.district)

        if has_heat_grid:
            # Verify geometry data (district_parameters)

            # --- Check if building positions are available and valid ---
            missing_positions = (
                    "position" not in self.scenario.columns
                    or self.scenario["position"].isnull().any()
                    or any(
                not isinstance(p, tuple) or len(p) != 2 or not all(isinstance(x, (int, float)) for x in p)
                for p in self.scenario["position"]))
            if missing_positions:
                print("No district geometry found — running simple heating network design.")
                heating_network_simple.heating_network(self)
                self.designCentralDevices(saveGenerationProfiles=True)
                self.applyCentralDesignClusteringToOperationProfiles()
            else:
                print("Generating and optimizing heating network...")
                self.generateNetwork(topology_option)
                self.run_heatingnetwork()
                self.update_heat_grid_dhw_booster_capacities()
                self.designCentralDevices(saveGenerationProfiles=True)
                self.applyCentralDesignClusteringToOperationProfiles()
        else:
            print("No central heat grid detected — skipping heating network design.")
            self.centralDevices = {}
            self.prepareClusteringInputs()

    def update_heat_grid_dhw_booster_capacities(self):
        # Size decentral DHW boosters from the actual booster demand profile.
        for building in self.district:

            heater = str(building["buildingFeatures"].get("heater","")).strip()
            if heater not in ("heat_grid_OEB", "heat_grid_BEB"):
                continue

            booster_profile = np.asarray(building["user"].dhw_booster_demand, dtype=float)
            booster_capacity = float(np.max(booster_profile)) if booster_profile.size else 0.0

            building["capacities"]["EWH"] = booster_capacity
            building["capacities"]["HP"] = 0.0

    def saveProfiles(self, name, elec, dhw, dhw_minutely, occ, gains, EV_carcharging_ondemand,
                     EV_carprofile, ev_capacity, ice_carprofile, nb_units,
                     nb_occ, heatload, bivalent, heatlimit, coolingload,
                     envelope_areas, path, individual_car_profiles=None, heat=None, cooling=None):
        """
        Save profiles to Excel, optionally including heating and cooling.

        Supplying heat and cooling writes the complete workbook in one pass.
        Existing callers can still save user profiles alone and append thermal
        profiles later with saveHeatingProfile().

        Parameters
        ----------
        name : string
            Unique building name.
        elec : list
            Hourly electricity demand in W.
        dhw : list
            Hourly domestic hot water demand in W.
        occ : list
            Hourly occupancy of persons.
        gains : list
            Hourly internal gains in W.
        car : list
            Hourly electricity demand of EV in W.
        nb_units : int
            Number of units in the building.
        nb_occ : list
            Number of occupants in the building.
        heatload : float
            Design heat load in W.
        bivalent : float
            Bivalent heat load in W.
        heatlimit : float
            Heat limit heat load in W.
        coolingload : float
            Design cooling load in W.
        path : string
            Results path.

        Returns
        -------
        None.
        """
        car_info_list = []
        EV_demand_individual = {}
        EV_charging_individual = {}
        ICE_fuel_individual = {}
        Car_availibility_individual = {}
        # Prepare individual car profiles for saving
        if individual_car_profiles is not None and len(individual_car_profiles) > 0:
            for i, car in enumerate(individual_car_profiles):
                car_id = car.get('car_id')
                car_info_list.append({"car_id": car_id,
                        "type": car.get("type"),
                        "location": car.get("location"),
                        "battery_capacity_wh": car.get("battery_capacity_wh")})
                if car['consumption_profile_wh'] is not None:
                    EV_demand_individual[f'EV_demand_car_{i}'] = car['consumption_profile_wh']
                if car['on_demand_charging_profile_w'] is not None:
                    EV_charging_individual[f'EV_charging_car_{i}'] = car['on_demand_charging_profile_w']
                if car['fuel_profile_l'] is not None:
                    ICE_fuel_individual[f'ICE_fuel_car_{i}'] = car['fuel_profile_l']
                if car['availability_profile'] is not None:
                    Car_availibility_individual[f'Car_availibility_car_{i}'] = car['availability_profile']

        # Create Dataframes fot the individual car profiles
        df_car_info = pd.DataFrame(car_info_list)
        df_EV_demand_individual = pd.DataFrame(EV_demand_individual)
        df_EV_charging_individual = pd.DataFrame(EV_charging_individual)
        df_ICE_fuel_individual = pd.DataFrame(ICE_fuel_individual)
        df_Car_availibility_individual = pd.DataFrame(Car_availibility_individual)

        data_dict = {
            'Electricity': (pd.DataFrame(elec), ["Electricity Demand (W)"]),
            'Hot Water': (pd.DataFrame(dhw), ["Drinking Hot Water Demand (W)"]),
            'Hot Water Minute': (pd.DataFrame(dhw_minutely), ["Drinking Hot Water Demand Minute Resolution (W)"]),
            'Occupancy': (pd.DataFrame(occ), ["Number of Occupants"]),
            'Internal Gains': (pd.DataFrame(gains), ["Internal Gains (W)"]),
            'EV_demand_agg': (pd.DataFrame(EV_carprofile), ["Total Electric Vehicle Energy Demand (Wh)"]),
            'EV_charging_agg': (pd.DataFrame(EV_carcharging_ondemand), ["Total Electric Vehicle Charging Power on-Demand (W)"]),
            'ICE_fuel_agg': (pd.DataFrame(ice_carprofile), ["Total ICE Fuel consumption per timestep (L)"]),
            'EV_demand_individual': (df_EV_demand_individual,list(df_EV_demand_individual.columns)),
            'EV_charging_individual': (df_EV_charging_individual,list(df_EV_charging_individual.columns)),
            'ICE_fuel_individual': (df_ICE_fuel_individual,list(df_ICE_fuel_individual.columns)),
            'Car_availibility_individual': (df_Car_availibility_individual,list(df_Car_availibility_individual.columns)),
            'Car Info': (df_car_info, list(df_car_info.columns)),
            'Building Info': (pd.DataFrame({
                "Number of Flats or main Rooms": [nb_units],
                "Number of Occupants": str(nb_occ)[1:-1],
                'EV_capacity_agg': str(ev_capacity)[1:-1],
                "Design Heat Load (W)": [heatload],
                "Bivalent Heat Load (W)": [bivalent],
                "Heat Limit Heat Load (W)": [heatlimit],
                "Design Cooling Load (W)": [coolingload],
                "Envelope Areas": [json.dumps(envelope_areas)]
            }), ["Number of Flats or main Rooms", "Number of Occupants", "EV_capacities",
                 "Design Heat Load (W)", "Bivalent Heat Load (W)",
                 "Heat Limit Heat Load (W)", "Design Cooling Load (W)", "Envelope Areas"])
        }

        # Keep the same sheet order and headers as saveHeatingProfile().
        if cooling is not None:
            data_dict['cooling'] = (pd.DataFrame(cooling), ['Cooling in W'])
        if heat is not None:
            data_dict['heating'] = (pd.DataFrame(heat), ['Heating in W'])

        excel_file = os.path.join(path, name + '.xlsx')
        with pd.ExcelWriter(excel_file, engine='openpyxl') as writer:
            for sheet_name, (data, header) in data_dict.items():
                df = pd.DataFrame(data)
                df.to_excel(writer, sheet_name=sheet_name, index=False, header=header)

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

        excel_file = os.path.join(path, name + '.xlsx')
        with pd.ExcelWriter(excel_file, engine='openpyxl', mode='a', if_sheet_exists='overlay') as writer:
            cooling_df = pd.DataFrame(cooling)
            heating_df = pd.DataFrame(heat)
            cooling_df.to_excel(writer, sheet_name='cooling', index=False, header=['Cooling in W'])
            heating_df.to_excel(writer, sheet_name='heating', index=False, header=['Heating in W'])

    def loadProfiles(self, name, path, gen_cars=True):
        """
        Load saved user profiles and metadata from an Excel workbook.

        Parameters
        ----------
        name : string
            Unique building name.
        path : string
            Results path.

        Returns
        -------
        tuple
            User profiles, building metadata, and individual car profiles.
        """

        excel_file = os.path.join(path, name + '.xlsx')
        with pd.ExcelFile(excel_file, engine='openpyxl') as excel:
            return self._load_profiles_from_excel(excel, gen_cars)

    def _load_profiles_from_excel(self, excel, gen_cars):
        """Read user and vehicle data through one already-open Excel reader."""
        workbook = excel.book

        def load_sheet_to_numpy(workbook, sheet_name):
            sheet = workbook[sheet_name]
            data = []
            for row in sheet.iter_rows(min_row=2, values_only=True):
                if len(row)>1:
                    data.append(list(row))
                else:
                    data.append(row[0])
            return np.array(data)

        elec = load_sheet_to_numpy(workbook, 'Electricity')
        dhw = load_sheet_to_numpy(workbook, 'Hot Water')
        dhw_minutely = load_sheet_to_numpy(workbook, 'Hot Water Minute')
        occ = load_sheet_to_numpy(workbook, 'Occupancy')
        gains = load_sheet_to_numpy(workbook, 'Internal Gains')

        # Load car profiles
        individual_car_profiles = []
        if gen_cars: # Only load car profiles if cars are supposed to be generated
            EV_carprofile = load_sheet_to_numpy(workbook, 'EV_demand_agg')
            EV_carcharging_ondemand = load_sheet_to_numpy(workbook, 'EV_charging_agg')
            ice_carprofile = load_sheet_to_numpy(workbook, 'ICE_fuel_agg')

            df_car_info = pd.read_excel(excel, sheet_name='Car Info')
            df_EV_demand = pd.read_excel(excel, sheet_name='EV_demand_individual')
            df_EV_charging = pd.read_excel(excel, sheet_name='EV_charging_individual')
            df_ICE_fuel = pd.read_excel(excel, sheet_name='ICE_fuel_individual')
            df_Car_avail = pd.read_excel(excel, sheet_name='Car_availibility_individual')

            #reconstruct individual car profiles
            for i, row in df_car_info.iterrows():
                # Extract car details
                car_id = row['car_id']
                car_type = row['type']
                location = row['location']
                battery_capacity_wh = row['battery_capacity_wh']

                # Extracts profiles
                ev_demand_col = f'EV_demand_car_{i}'
                ev_charge_col = f'EV_charging_car_{i}'
                ice_fuel_col = f'ICE_fuel_car_{i}'
                avail_col = f'Car_availibility_car_{i}'

                if ev_demand_col in df_EV_demand.columns:
                    consumption_profile_wh = df_EV_demand[ev_demand_col].to_numpy()
                else:
                    consumption_profile_wh = None
                if ev_charge_col in df_EV_charging.columns:
                    on_demand_charging_profile_w = df_EV_charging[ev_charge_col].to_numpy()
                else:
                    on_demand_charging_profile_w = None
                if ice_fuel_col in df_ICE_fuel.columns:
                    fuel_profile_l = df_ICE_fuel[ice_fuel_col].to_numpy()
                else:
                    fuel_profile_l = None
                if avail_col in df_Car_avail.columns:
                    availability_profile = df_Car_avail[avail_col].to_numpy()
                else:
                    availability_profile = None

                car_profile = {
                    'car_id': car_id,
                    'type': car_type,
                    'location': location,
                    'battery_capacity_wh': battery_capacity_wh,
                    'consumption_profile_wh': consumption_profile_wh,
                    'on_demand_charging_profile_w': on_demand_charging_profile_w,
                    'fuel_profile_l': fuel_profile_l,
                    'availability_profile': availability_profile
                }
                individual_car_profiles.append(car_profile)

        else:
            # if no cars are generated, return zero profiles
            EV_carprofile = np.zeros(int(self.time["dataLength"] / self.time["timeResolution"]))
            EV_carcharging_ondemand = np.zeros(int(self.time["dataLength"] / self.time["timeResolution"]))
            ice_carprofile = np.zeros(int(self.time["dataLength"] / self.time["timeResolution"]))

        # Load building info
        sheet = workbook['Building Info']
        other_data = [cell for cell in sheet.iter_rows(min_row=2, max_row=2, values_only=True)][0]  # Extracts first row
        nb_units = int(other_data[0])
        nb_main_rooms = nb_units
        nb_occ = np.fromstring(other_data[1], dtype=int, sep=',')
        EV_capacity = np.fromstring(other_data[2], dtype=float, sep=',')
        heatload = float(other_data[3])
        bivalent = float(other_data[4])
        heatlimit = float(other_data[5])
        coolingload = float(other_data[6])
        envelope_areas_json = other_data[7]
        envelope_areas = json.loads(envelope_areas_json)

        return elec, dhw, dhw_minutely, occ, gains, EV_carcharging_ondemand, EV_carprofile, ice_carprofile, nb_units, nb_main_rooms, nb_occ, EV_capacity, heatload, bivalent, heatlimit, coolingload, envelope_areas, individual_car_profiles

    def loadHeatingProfiles(self, name, path):
        """
        Load saved heating and cooling profiles from an Excel workbook.

        Parameters
        ----------
        name : string
            Unique building name.
        path : string
            Results path.

        Returns
        -------
        tuple
            Heating and cooling arrays.
        """

        excel_file = os.path.join(path, name + '.xlsx')
        with pd.ExcelFile(excel_file, engine='openpyxl') as excel:
            return self._load_heating_profiles_from_workbook(excel.book)

    @staticmethod
    def _load_heating_profiles_from_workbook(workbook):
        """Read thermal arrays without reopening the shared workbook."""

        def load_sheet_to_numpy(workbook, sheet_name):
            sheet = workbook[sheet_name]
            data = []
            for row in sheet.iter_rows(min_row=2, values_only=True):
                data.append(row[0])
            return np.array(data)

        heat = load_sheet_to_numpy(workbook, 'heating')
        cooling = load_sheet_to_numpy(workbook, 'cooling')

        return heat, cooling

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

        dt_s = self.time["timeResolution"]

        for building in self.district:

            # calculate PV and STC generation
            building["generationPV"], building["generationSTC"] = \
                sun.calcPVAndSTCProfile(time=self.time,
                                        site=self.site,
                                        devices=self.decentral_device_data,
                                        area_roof=building["envelope"].A["opaque"]["roof"],
                                        # In Germany, this is a roof pitch between 30 and 35 degrees
                                        beta=[35],
                                        # surface azimuth angles (Orientation to the south: 0°)
                                        gamma=[building["buildingFeatures"]["gamma_PV"]],
                                        usageFactorPV1=building["buildingFeatures"]["f_PV1"],
                                        usageFactorPV2=building["buildingFeatures"]["f_PV2"],
                                        usageFactorSTC=building["buildingFeatures"]["f_STC"])

        # Pre-cluster for the optimization of the decentral heating system
        def is_opt_like(v):
            s = str(v or "").strip().lower()
            return (
                    s in ("opt", "opt_geg", "opt_custom")
                    or ("," in s)
                    or s.startswith(("opt:", "opt[", "opt(", "opt{"))
                    or (s.startswith("[") and s.endswith("]"))
                    or (s.startswith("(") and s.endswith(")"))
                    or (s.startswith("{") and s.endswith("}"))
            )
        any_opt = any(is_opt_like(b["buildingFeatures"].get("heater", "")) for b in self.district)

        if any_opt:
            self.clusterProfiles(centralEnergySupply=False)

            self.cluster_meta = {
                "clusterWeights": self.clusterWeights,
                "clusters": self.clusters,
                "len_cluster": int(self.time["clusterLength"] / self.time["timeResolution"]),
                "clusterNumber": self.time["clusterNumber"],
            }

        for building in self.district:
            building["cluster_meta"] = self.cluster_meta

            # create building energy system object (may choose heater if "opt")
            building["bes_obj"] = BES(
                physics=self.physics,
                decentral_device_data=self.decentral_device_data,
                design_building_data=self.design_building_data,
                file_path=self.filePath,
                eco_data=self.ecoData,
                pyomo_config=self.pyomo_config,
                central_device_data=self.central_device_data,
                ehdo_model_data=self.params_ehdo_model,
                heat_grid_data=self.heat_grid_data
            )

            # get capacities of all possible devices
            building["capacities"] = building["bes_obj"].designECS(building, self.site, dt_s=dt_s)

            # Optionally save PV/STC generation profiles
            if saveGenerationProfiles == True:
                np.savetxt(os.path.join(self.resultPath, "generation", f"decentralPV_{building['unique_name']}.csv"),
                    building["generationPV"],
                    delimiter=",")
                np.savetxt(os.path.join(self.resultPath, "generation", f"decentralSTC_{building['unique_name']}.csv"),
                    building["generationSTC"],
                    delimiter=",")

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
        # initialization
        self.centralDevices = {}

        # initialize central energy system object
        self.centralDevices["ces_obj"] = CES()

        # dimensioning of central devices
        self.centralDevices["capacities"] = self.centralDevices["ces_obj"].designCES(self)

        # calculate theoretical PV, STC and Wind generation
        self.centralDevices["generation"] = {}
        self.centralDevices["generation"]["PV"] = self.centralDevices["capacities"]["PV_generation_uncl"]
        self.centralDevices["generation"]["STC"] = self.centralDevices["capacities"]["STC_generation_uncl"]
        self.centralDevices["generation"]["Wind"] = self.centralDevices["capacities"]["WT_generation_uncl"]

        # optionally save generation profiles
        if saveGenerationProfiles == True:
            output_name = self.output_scenario_name
            np.savetxt(os.path.join(self.resultPath, 'generation', f'centralPV_{output_name}.csv'),
                       self.centralDevices["generation"]["PV"],
                       delimiter=',')
            np.savetxt(os.path.join(self.resultPath, 'generation', f'centralSTC_{output_name}.csv'),
                       self.centralDevices["generation"]["STC"],
                       delimiter=',')
            np.savetxt(os.path.join(self.resultPath, 'generation', f'centralWind_{output_name}.csv'),
                       self.centralDevices["generation"]["Wind"],
                       delimiter=',')

    def prepareClusteringInputs(self):
        """
        Prepare and cluster building-level demand and environmental data.
        """
        print("Preparing initial clustering (pre-optimization)...")
        self.clusterProfiles(centralEnergySupply=False)

    def _select_profile_periods(self, profile, typedays, cluster_horizon, length_array):
        """
        Select representative periods from a full-year profile using medoid indices.
        """
        if profile is None:
            return None

        arr = np.asarray(profile)[0:length_array]
        num_periods = int(length_array / cluster_horizon)
        transformed = arr.reshape((cluster_horizon, num_periods), order="F")
        return np.array([transformed[:, int(day)] for day in typedays])

    def applyCentralDesignClusteringToOperationProfiles(self):
        """
        Use the central design clustering as the common clustering basis for operation.

        The central design optimization already clusters the EH-level demand,
        weather and network-temperature profiles. This method applies the same
        medoid periods to all profiles required by the later operation optimization.
        """
        capacities = self.centralDevices.get("capacities") or {}
        cluster_meta = capacities.get("cluster_meta")
        if not cluster_meta:
            raise RuntimeError(
                "Central design clustering metadata is missing. "
                "Cannot prepare operation profiles consistently."
            )

        cluster_horizon = int(cluster_meta["clusterLength"])
        typedays = np.asarray(cluster_meta["typedays"], dtype=int)
        cluster_weights = np.asarray(cluster_meta["clusterWeights"], dtype=int)
        cluster_matrix = np.asarray(cluster_meta["clusterMatrix"])

        length_array = cluster_horizon
        while length_array <= len(self.site["T_e"]):
            length_array += cluster_horizon
        length_array = int(length_array - cluster_horizon)

        for building in self.district:
            user = building["user"]
            user.elec_cluster = self._select_profile_periods(user.elec, typedays, cluster_horizon, length_array)
            user.dhw_cluster = self._select_profile_periods(user.dhw, typedays, cluster_horizon, length_array)
            user.heat_cluster = self._select_profile_periods(user.heat, typedays, cluster_horizon, length_array)
            user.cooling_cluster = self._select_profile_periods(user.cooling, typedays, cluster_horizon, length_array)
            user.dhw_grid_fraction_cluster = self._select_profile_periods(
                getattr(user, "dhw_grid_fraction", np.zeros(length_array)),
                typedays, cluster_horizon, length_array)
            user.decentral_5g_HP_el_cluster = self._select_profile_periods(
                getattr(user, "decentral_5g_HP_el", np.zeros(length_array)),
                typedays, cluster_horizon, length_array)
            user.occ_cluster = self._select_profile_periods(user.occ, typedays, cluster_horizon, length_array)
            user.EV_carcharging_ondemand_cluster = self._select_profile_periods(
                user.EV_carcharging_ondemand, typedays, cluster_horizon, length_array)
            user.EV_carprofile_cluster = self._select_profile_periods(
                user.EV_carprofile, typedays, cluster_horizon, length_array)
            building["generationPV_cluster"] = self._select_profile_periods(
                building["generationPV"], typedays, cluster_horizon, length_array)
            building["generationSTC_cluster"] = self._select_profile_periods(
                building["generationSTC"], typedays, cluster_horizon, length_array)

            user.individual_car_profiles_cluster = []
            for car in getattr(user, "individual_car_profiles", []):
                clustered_car_data = {
                    "car_id": car.get("car_id"),
                    "type": car.get("type"),
                    "location": car.get("location"),
                    "battery_capacity_wh": car.get("battery_capacity_wh"),
                    "availability_profile_cluster": self._select_profile_periods(
                        car.get("availability_profile"), typedays, cluster_horizon, length_array),
                    "consumption_profile_wh_cluster": self._select_profile_periods(
                        car.get("consumption_profile_wh"), typedays, cluster_horizon, length_array),
                    "on_demand_charging_profile_w_cluster": self._select_profile_periods(
                        car.get("on_demand_charging_profile_w"), typedays, cluster_horizon, length_array),
                    "fuel_profile_l_cluster": self._select_profile_periods(
                        car.get("fuel_profile_l"), typedays, cluster_horizon, length_array),
                }
                user.individual_car_profiles_cluster.append(clustered_car_data)

        zero_profile = np.zeros(length_array)
        self.heat_grid_data["total_losses_heating_network_cluster"] = self._select_profile_periods(
            self.heat_grid_data.get("total_losses_heating_network", zero_profile),
            typedays, cluster_horizon, length_array)
        self.heat_grid_data["total_losses_cooling_network_cluster"] = self._select_profile_periods(
            self.heat_grid_data.get("total_losses_cooling_network", zero_profile),
            typedays, cluster_horizon, length_array)
        self.heat_grid_data["pump_power_cluster"] = self._select_profile_periods(
            np.asarray(self.heat_grid_data.get("P_pump", zero_profile)) / 1000,
            typedays, cluster_horizon, length_array)

        if self.heat_grid_data["heatgrid_generation"] != "5G":
            if "dhw_grid_fraction" in self.heat_grid_data:
                self.heat_grid_data["dhw_grid_fraction_cluster"] = self._select_profile_periods(
                    self.heat_grid_data["dhw_grid_fraction"],
                    typedays, cluster_horizon, length_array)
        else:
            self.heat_grid_data["eh_residual_thermal_5g_cluster"] = self._select_profile_periods(
                self.heat_grid_data["eh_residual_thermal_5g"],
                typedays, cluster_horizon, length_array)
            self.heat_grid_data["net_decentral_HP_el_5g_cluster"] = self._select_profile_periods(
                self.heat_grid_data["net_decentral_HP_el_5g"],
                typedays, cluster_horizon, length_array)
            self.heat_grid_data["net_heat_extraction_5g_cluster"] = self._select_profile_periods(
                self.heat_grid_data["net_heat_extraction_5g"],
                typedays, cluster_horizon, length_array)
            self.heat_grid_data["net_heat_rejection_5g_cluster"] = self._select_profile_periods(
                self.heat_grid_data["net_heat_rejection_5g"],
                typedays, cluster_horizon, length_array)
            overlap_cluster = np.minimum(
                self.heat_grid_data["net_heat_extraction_5g_cluster"],
                self.heat_grid_data["net_heat_rejection_5g_cluster"]
            )
            heat_weighted = float(np.sum(
                self.heat_grid_data["net_heat_extraction_5g_cluster"]
                * cluster_weights[:, None]
            ))
            cool_weighted = float(np.sum(
                self.heat_grid_data["net_heat_rejection_5g_cluster"]
                * cluster_weights[:, None]
            ))
            overlap_weighted = float(np.sum(overlap_cluster * cluster_weights[:, None]))
            overlap_reference = heat_weighted + cool_weighted
            self.heat_grid_data["annual_heat_cooling_overlap_5g_cluster"] = overlap_weighted
            self.heat_grid_data["demand_overlap_factor_5g_cluster"] = (
                2.0 * overlap_weighted / overlap_reference
                if overlap_reference > 1e-12
                else 0.0
            )

        self.centralDevices["generation"]["Wind_cluster"] = self._select_profile_periods(
            self.centralDevices["generation"].get("Wind", zero_profile),
            typedays, cluster_horizon, length_array)
        self.centralDevices["generation"]["PV_cluster"] = self._select_profile_periods(
            self.centralDevices["generation"].get("PV", zero_profile),
            typedays, cluster_horizon, length_array)
        self.centralDevices["generation"]["STC_cluster"] = self._select_profile_periods(
            self.centralDevices["generation"].get("STC", zero_profile),
            typedays, cluster_horizon, length_array)

        self.site["T_e_cluster"] = self._select_profile_periods(
            self.site["T_e"], typedays, cluster_horizon, length_array)
        self.heat_grid_data["T_soil_cluster"] = self._select_profile_periods(
            self.heat_grid_data["T_soil"], typedays, cluster_horizon, length_array)

        if "T_supply_EH" in self.heat_grid_data:
            self.heat_grid_data["T_supply_EH_cluster"] = self._select_profile_periods(
                self.heat_grid_data["T_supply_EH"], typedays, cluster_horizon, length_array)
        if "T_return_EH" in self.heat_grid_data:
            self.heat_grid_data["T_return_EH_cluster"] = self._select_profile_periods(
                self.heat_grid_data["T_return_EH"], typedays, cluster_horizon, length_array)

        self.clusters = list(range(len(typedays)))
        self.clusterAssignments = {}
        for cluster_index, medoid_day in enumerate(typedays):
            self.clusterAssignments[cluster_index] = [
                day for day in range(cluster_matrix.shape[1])
                if cluster_matrix[int(medoid_day), day] == 1
            ]
        self.clusterWeights = {
            cluster_index: int(cluster_weights[cluster_index])
            for cluster_index in self.clusters
        }
        self.cluster_meta = {
            "clusterWeights": self.clusterWeights,
            "clusters": self.clusters,
            "clusterAssignments": self.clusterAssignments,
            "len_cluster": cluster_horizon,
            "clusterNumber": len(typedays),
            "typedays": [int(day) for day in typedays],
            "source": "central_design_clustering",
        }
        for building in self.district:
            building["cluster_meta"] = self.cluster_meta
            if "envelope" in building and hasattr(building["envelope"], "compute_heating_curve"):
                building["envelope"].compute_heating_curve(self.site, mode="clustered")

        self._map_hub_prices_to_operation(typedays, cluster_horizon)

    def _map_hub_prices_to_operation(self, typedays, cluster_horizon):
        for eco in self.all_sim_ecoData.values():
            if eco.get("hub_electricity_price_mode", "static") == "dynamic":
                eco["price_supply_el_eh_cluster"] = select_price_periods(
                    eco["price_supply_el_eh_profile"], typedays, cluster_horizon)
                eco["revenue_feed_in_el_eh_cluster"] = select_price_periods(
                    eco["revenue_feed_in_el_eh_profile"], typedays, cluster_horizon)

    def clusterProfiles(self, centralEnergySupply):
        """
        Perform time series aggregation for profiles by using the k-medoids clustering algorithm.

        Returns
        -------
        None.
        """

        # calculate cluster time horizon
        initialArrayLenght = (self.time["clusterLength"] / self.time["timeResolution"])
        lengthArray = initialArrayLenght
        while lengthArray <= len(self.site["T_e"]):
            lengthArray += initialArrayLenght
        lengthArray = int(lengthArray - initialArrayLenght)

        # adjust profiles with calculated array length
        adjProfiles = {}
        # loop over buildings
        for i, b in enumerate(self.district):
            adjProfiles[i] = {}
            adjProfiles[i]["elec"] = b["user"].elec[0:lengthArray]
            adjProfiles[i]["dhw"] = b["user"].dhw[0:lengthArray]
            adjProfiles[i]["heat"] = b["user"].heat[0:lengthArray]
            adjProfiles[i]["cooling"] = b["user"].cooling[0:lengthArray]
            adjProfiles[i]["dhw_grid_fraction"] = getattr(b["user"], "dhw_grid_fraction", np.zeros(lengthArray))[0:lengthArray]
            adjProfiles[i]["decentral_5g_HP_el"] = getattr(b["user"], "decentral_5g_HP_el", np.zeros(lengthArray))[0:lengthArray]
            adjProfiles[i]["occ"] = b["user"].occ[0:lengthArray]
            adjProfiles[i]["EV_carcharging_ondemand"] = b["user"].EV_carcharging_ondemand[0:lengthArray]
            adjProfiles[i]["EV_carprofile"] = b["user"].EV_carprofile[0:lengthArray]
            adjProfiles[i]["generationPV"] = b["generationPV"][0:lengthArray]
            adjProfiles[i]["generationSTC"] = b["generationSTC"][0:lengthArray]

            # Individual car profiles
            adjProfiles[i]["individual_cars"] = []

            for car in b["user"].individual_car_profiles:
                adj_car = {
                    "availability_profile": car["availability_profile"][0:lengthArray] if car["availability_profile"] is not None else None,
                    "consumption_profile_wh": car["consumption_profile_wh"][0:lengthArray] if car["consumption_profile_wh"] is not None else None,
                    "on_demand_charging_profile_w": car["on_demand_charging_profile_w"][0:lengthArray] if car["on_demand_charging_profile_w"] is not None else None,
                    "fuel_profile_l": car["fuel_profile_l"][0:lengthArray] if car["fuel_profile_l"] is not None else None
                }
                adjProfiles[i]["individual_cars"].append(adj_car)

        if centralEnergySupply == True:

            adjProfiles["losses_heating_network"] = self.heat_grid_data["total_losses_heating_network"][0:lengthArray]
            adjProfiles["losses_cooling_network"] = self.heat_grid_data["total_losses_cooling_network"][0:lengthArray]
            adjProfiles["pump_power"] = self.heat_grid_data["P_pump"][0:lengthArray]/1000
            has_dhw_grid_fraction = (self.heat_grid_data["heatgrid_generation"] != "5G"
                and "dhw_grid_fraction" in self.heat_grid_data)

            if has_dhw_grid_fraction:
                adjProfiles["dhw_grid_fraction"] = np.asarray(self.heat_grid_data["dhw_grid_fraction"][0:lengthArray],dtype=float)
            if self.heat_grid_data["heatgrid_generation"] == "5G":
                adjProfiles["eh_residual_thermal_5g"] = np.asarray(self.heat_grid_data["eh_residual_thermal_5g"][0:lengthArray],dtype=float)
                adjProfiles["net_decentral_HP_el_5g"] = np.asarray(self.heat_grid_data["net_decentral_HP_el_5g"][0:lengthArray],dtype=float)
                adjProfiles["net_heat_extraction_5g"] = np.asarray(self.heat_grid_data["net_heat_extraction_5g"][0:lengthArray],dtype=float)
                adjProfiles["net_heat_rejection_5g"] = np.asarray(self.heat_grid_data["net_heat_rejection_5g"][0:lengthArray],dtype=float)

            if self.centralDevices["capacities"]["WT"]["cap"] > 0:
                adjProfiles["generationCentralWT"] = self.centralDevices["generation"]["Wind"][0:lengthArray]
            else:
                # no central WT exists; but array with just zeros leads to problem while clustering
                adjProfiles["generationCentralWT"] = np.ones(lengthArray) * sys.float_info.epsilon

            if self.centralDevices["capacities"]["PV"]["cap"] > 0:
                adjProfiles["generationCentralPV"] = self.centralDevices["generation"]["PV"][0:lengthArray]
            else:
                # no central PV exists; but array with just zeros leads to problem while clustering
                adjProfiles["generationCentralPV"] = np.ones(lengthArray) * sys.float_info.epsilon

            if self.centralDevices["capacities"]["STC"]["cap"] > 0:
                adjProfiles["generationCentralSTC"] = self.centralDevices["generation"]["STC"][0:lengthArray]
            else:
                # no central STC exists; but array with just zeros leads to problem while clustering
                adjProfiles["generationCentralSTC"] = np.ones(lengthArray) * sys.float_info.epsilon

        # wind speed, solar radiance, ambient temperature and soil temperature
        adjProfiles["wind_speed"] = self.site["wind_speed"][0:lengthArray]
        adjProfiles["SunTotal"] = self.site["SunTotal"][0:lengthArray]
        adjProfiles["T_e"] = self.site["T_e"][0:lengthArray]
        adjProfiles["T_soil"] = self.heat_grid_data["T_soil"][0:lengthArray]

        # Prepare clustering
        # Representative periods are selected from weather boundary conditions.
        # Outdoor temperature is the dominant driver; global horizontal
        # irradiation is included as secondary weather signal. Demand and
        # generation profiles are selected according to the resulting medoids,
        # but do not influence the medoid selection.

        inputsClustering, weights, scalings = [], [], []

        # loop over buildings
        for i in range(len(self.district)):
            inputsClustering.append(adjProfiles[i]["elec"])
            weights.append(0)
            scalings.append(False)

            inputsClustering.append(adjProfiles[i]["dhw"])
            weights.append(0)
            scalings.append(False)

            inputsClustering.append(adjProfiles[i]["heat"])
            weights.append(0)
            scalings.append(False)

            inputsClustering.append(adjProfiles[i]["cooling"])
            weights.append(0)
            scalings.append(False)

            inputsClustering.append(adjProfiles[i]["dhw_grid_fraction"])
            weights.append(0)
            scalings.append(False)

            inputsClustering.append(adjProfiles[i]["decentral_5g_HP_el"])
            weights.append(0)
            scalings.append(False)

            inputsClustering.append(adjProfiles[i]["occ"])
            weights.append(0)
            scalings.append(False)

            inputsClustering.append(adjProfiles[i]["EV_carcharging_ondemand"])
            weights.append(0)      # This profile is not used at all for clustering
            scalings.append(False)  # This profile is not scaled

            inputsClustering.append(adjProfiles[i]["EV_carprofile"])
            weights.append(0)      # This profile is not used at all for clustering
            scalings.append(False)  # This profile is not scaled

            inputsClustering.append(adjProfiles[i]["generationPV"])
            weights.append(0)
            scalings.append(False)

            inputsClustering.append(adjProfiles[i]["generationSTC"])
            weights.append(0)
            scalings.append(False)

        # Add individual car profiles
        index_individual_cars_start = len(inputsClustering)
        for i in range(len(self.district)):
            for car in adjProfiles[i]["individual_cars"]:
                # 4 profiles per car

                if car["availability_profile"] is not None:
                    inputsClustering.append(car["availability_profile"])
                    weights.append(0) # Vorerst kein Gewicht
                    scalings.append(False)

                if car["consumption_profile_wh"] is not None:
                    inputsClustering.append(car["consumption_profile_wh"])
                    weights.append(0)
                    scalings.append(False)

                if car["on_demand_charging_profile_w"] is not None:
                    inputsClustering.append(car["on_demand_charging_profile_w"])
                    weights.append(0)
                    scalings.append(False)

                if car["fuel_profile_l"] is not None:
                    inputsClustering.append(car["fuel_profile_l"])
                    weights.append(0)
                    scalings.append(False)


        # Add central energy supply profiles
        index_central = len(inputsClustering) # Index of the first entry of central energy profiles

        if centralEnergySupply == True:

            # Heating and cooling networks losses
            inputsClustering.append(adjProfiles["losses_heating_network"])
            weights.append(0)
            scalings.append(False)

            inputsClustering.append(adjProfiles["losses_cooling_network"])
            weights.append(0)
            scalings.append(False)

            # central pump power
            inputsClustering.append(adjProfiles["pump_power"])
            weights.append(0)
            scalings.append(False)

            # central renewable generation
            inputsClustering.append(adjProfiles["generationCentralWT"])
            weights.append(0)
            scalings.append(False)

            inputsClustering.append(adjProfiles["generationCentralPV"])
            weights.append(0)
            scalings.append(False)

            inputsClustering.append(adjProfiles["generationCentralSTC"])
            weights.append(0)
            scalings.append(False)

            if centralEnergySupply == True:
                has_dhw_grid_fraction = (
                    self.heat_grid_data["heatgrid_generation"] != "5G"
                    and "dhw_grid_fraction" in self.heat_grid_data
                )

            if has_dhw_grid_fraction:
                inputsClustering.append(adjProfiles["dhw_grid_fraction"])
                weights.append(0)
                scalings.append(False)

            if self.heat_grid_data["heatgrid_generation"] == "5G":
                inputsClustering.append(adjProfiles["eh_residual_thermal_5g"])
                weights.append(0)
                scalings.append(False)

                inputsClustering.append(adjProfiles["net_decentral_HP_el_5g"])
                weights.append(0)
                scalings.append(False)

                inputsClustering.append(adjProfiles["net_heat_extraction_5g"])
                weights.append(0)
                scalings.append(False)

                inputsClustering.append(adjProfiles["net_heat_rejection_5g"])
                weights.append(0)
                scalings.append(False)

        # Wind speed (only relevant for clustering)
        inputsClustering.append(adjProfiles["wind_speed"])
        weights.append(0)
        scalings.append(False)

        # Solar radiation
        inputsClustering.append(adjProfiles["SunTotal"])
        weights.append(1)
        scalings.append(False)

        # ambient temperature
        inputsClustering.append(adjProfiles["T_e"])
        weights.append(3)
        scalings.append(False)

        # soil temperature
        inputsClustering.append(adjProfiles["T_soil"])
        weights.append(0)
        scalings.append(False)

        # Perform clustering
        (newProfiles, nc, y, z, transfProfiles) = cm.cluster(np.array(inputsClustering),
                                                             number_clusters=self.time["clusterNumber"],
                                                             len_cluster=int(initialArrayLenght),
                                                             weights=weights,
                                                             scalings=scalings,
                                                             pyomo_config=self.pyomo_config)

        # safe clustered profiles of all buildings
        for i in range(len(self.district)):
            index_house = int(11)    # number of profiles per building
            self.district[i]["user"].elec_cluster = newProfiles[index_house * i]
            self.district[i]["user"].dhw_cluster = newProfiles[index_house * i + 1]
            self.district[i]["user"].heat_cluster = newProfiles[index_house * i + 2]
            self.district[i]["user"].cooling_cluster = newProfiles[index_house * i + 3]
            self.district[i]["user"].dhw_grid_fraction_cluster = newProfiles[index_house * i + 4]
            self.district[i]["user"].decentral_5g_HP_el_cluster = newProfiles[index_house * i + 5]
            self.district[i]["user"].occ_cluster = newProfiles[index_house * i + 6]
            self.district[i]["user"].EV_carcharging_ondemand_cluster = newProfiles[index_house * i + 7]
            self.district[i]["user"].EV_carprofile_cluster = newProfiles[index_house * i + 8]
            self.district[i]["generationPV_cluster"] = newProfiles[index_house * i + 9]
            self.district[i]["generationSTC_cluster"] = newProfiles[index_house * i + 10]

        # Get individual car profiles
        profile_counter = index_individual_cars_start
        for i in range(len(self.district)):
            self.district[i]["user"].individual_car_profiles_cluster = []

            for car in self.district[i]["user"].individual_car_profiles:
                profiles_car_counter = 0
                clustered_car_data = {
                    # Get important metadata from the original
                    "car_id": car.get("car_id"),
                    "type": car.get("type"),
                    "location": car.get("location"),
                    "battery_capacity_wh": car.get("battery_capacity_wh"),
                }
                if car["availability_profile"] is not None:
                    clustered_car_data["availability_profile_cluster"] = newProfiles[profile_counter]
                    profiles_car_counter += 1
                else:
                    clustered_car_data["availability_profile_cluster"] = None

                if car["consumption_profile_wh"] is not None:
                    clustered_car_data["consumption_profile_wh_cluster"] = newProfiles[profile_counter + profiles_car_counter]
                    profiles_car_counter += 1
                else:
                    clustered_car_data["consumption_profile_wh_cluster"] = None

                if car["on_demand_charging_profile_w"] is not None:
                    clustered_car_data["on_demand_charging_profile_w_cluster"] = newProfiles[profile_counter + profiles_car_counter]
                    profiles_car_counter += 1
                else:
                    clustered_car_data["on_demand_charging_profile_w_cluster"] = None

                if car["fuel_profile_l"] is not None:
                    clustered_car_data["fuel_profile_l_cluster"] = newProfiles[profile_counter + profiles_car_counter]
                    profiles_car_counter += 1
                else:
                    clustered_car_data["fuel_profile_l_cluster"] = None

                self.district[i]["user"].individual_car_profiles_cluster.append(clustered_car_data)
                # Increment counter for the next car by 4
                profile_counter += profiles_car_counter


        if centralEnergySupply == True:
            self.heat_grid_data["total_losses_heating_network_cluster"] = newProfiles[index_central]
            self.heat_grid_data["total_losses_cooling_network_cluster"] = newProfiles[index_central + 1]
            self.heat_grid_data["pump_power_cluster"] = newProfiles[index_central + 2]
            self.centralDevices["generation"]["Wind_cluster"] = newProfiles[index_central + 3]
            self.centralDevices["generation"]["PV_cluster"] = newProfiles[index_central + 4]
            self.centralDevices["generation"]["STC_cluster"] = newProfiles[index_central + 5]
            if has_dhw_grid_fraction:
                self.heat_grid_data["dhw_grid_fraction_cluster"] = newProfiles[index_central + 6]
            if self.heat_grid_data["heatgrid_generation"] == "5G":
                self.heat_grid_data["eh_residual_thermal_5g_cluster"] = newProfiles[index_central + 6]
                self.heat_grid_data["net_decentral_HP_el_5g_cluster"] = newProfiles[index_central + 7]
                self.heat_grid_data["net_heat_extraction_5g_cluster"] = newProfiles[index_central + 8]
                self.heat_grid_data["net_heat_rejection_5g_cluster"] = newProfiles[index_central + 9]
                overlap_cluster = np.minimum(
                    self.heat_grid_data["net_heat_extraction_5g_cluster"],
                    self.heat_grid_data["net_heat_rejection_5g_cluster"]
                )
                cluster_weights = np.asarray(w, dtype=float)
                heat_weighted = float(np.sum(
                    self.heat_grid_data["net_heat_extraction_5g_cluster"]
                    * cluster_weights[:, None]
                ))
                cool_weighted = float(np.sum(
                    self.heat_grid_data["net_heat_rejection_5g_cluster"]
                    * cluster_weights[:, None]
                ))
                overlap_weighted = float(np.sum(overlap_cluster * cluster_weights[:, None]))
                overlap_reference = heat_weighted + cool_weighted
                self.heat_grid_data["annual_heat_cooling_overlap_5g_cluster"] = overlap_weighted
                self.heat_grid_data["demand_overlap_factor_5g_cluster"] = (
                    2.0 * overlap_weighted / overlap_reference
                    if overlap_reference > 1e-12
                    else 0.0
                )

        self.site["T_e_cluster"] = newProfiles[-2]
        self.heat_grid_data["T_soil_cluster"] = newProfiles[-1]
        for b in self.district:
            if "envelope" in b and hasattr(b["envelope"], "compute_heating_curve"):
                b["envelope"].compute_heating_curve(self.site, mode="clustered")

        # clusters
        self.clusters = []
        for i in range(len(y)):
            if y[i] != 0:
                self.clusters.append(i)

        # clusters and their assigned nodes (days/weeks/etc)
        self.clusterAssignments = {}
        for c in self.clusters:
            self.clusterAssignments[c] = []
            temp = z[c]
            for i in range(len(temp)):
                if temp[i] == 1:
                    self.clusterAssignments[c].append(i)

        # weights indicating how often a cluster appears
        self.clusterWeights = {}
        for c in self.clusters:
            self.clusterWeights[c] = len(self.clusterAssignments[c])

        self._map_hub_prices_to_operation(self.clusters, int(initialArrayLenght))

    def saveDistrict(self):
        """
        Save district dict as pickle file.

        Returns
        -------
        None.
        """

        with open(self.resultPath + "/" + self.output_scenario_name + ".p", 'wb') as fp:
            pickle.dump(self.district, fp, protocol=pickle.HIGHEST_PROTOCOL)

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

        self.scenario_name = scenario_name

        with open(self.resultPath + "/" + self.scenario_name + ".p", 'rb') as fp:
            self.district = pickle.load(fp)

    def plot(self, mode='default', initialTime=0, timeHorizon=31536000, savePlots=True, timeStamp=False, show=False):
        """
        Create plots of the energy consumption and generation.

        Parameters
        ----------
        mode : string, optional
            Choose a single plot or show all of them as default. The default is 'default'.
            Possible modes are:
            ['elec', 'dhw', 'gains', 'occ', 'car', 'heating', 'pv', 'stc', 'electricityDemand', 'heatDemand'].
        initialTime : integer, optional
            Start of the plot in seconds from the beginning of the year. The default is 0.
        timeHorizon : integer, optional
            Length of the time horizon that is plotted in seconds. The default is 31536000 (what equals one year).
        savePlots : boolean, optional
            Decision if plots are saved under results/plots/. The default is True.
        timeStamp : boolean, optional
            Decision if saved plots get a unique name by adding a time stamp. The default is False.
        show : boolean, optional
            Decision if saved plots are presented directly to the user. The default is False.

        Returns
        -------
        None.
        """

        # initialize plots and prepare data for plotting
        demandPlots = DemandPlots(resultPath=self.resultPath)
        demandPlots.preparePlots(self)

        # check which resolution for plots is used
        if initialTime == 0 and timeHorizon == 31536000:
            plotResolution = 'monthly'
        else:
            plotResolution = 'stepwise'

        # the selection of possible plots
        plotTypes = \
            ['elec', 'dhw', 'gains', 'occ', 'car', 'heating', 'pv', 'stc', 'electricityDemand', 'heatDemand', 'wt']

        if mode == 'default':
            # create all default plots
            demandPlots.defaultPlots(plotResolution, initialTime=initialTime, timeHorizon=timeHorizon,
                                     savePlots=savePlots, timeStamp=timeStamp, show=show)
        elif mode in plotTypes:
            # create a plot
            demandPlots.onePlot(plotType=mode, plotResolution=plotResolution, initialTime=initialTime,
                                timeHorizon=timeHorizon, savePlots=savePlots, timeStamp=timeStamp, show=show)
        else:
            # print massage that input is not valid
            print('\n Selected plot mode is not valid. So no plot could de generated. \n')

    def optimizationClusters(self):
        """
        Optimize the operation costs for each cluster.

        Returns
        -------
        None.
        """

        # initialize result dictionary for all clusters
        self.resultsOptimization = {}

        simulated_years = self.ecoData["interpolation_points"]

        self.resultsOptimization = {year: {} for year in simulated_years}
        self.operation_funding_heat_mix = {}
        self.operating_funding = {}

        # Remove all solution files from previous optimizations
        opti_central.remove_previous_models_and_solutions() # For better visibility remove previous solution files

        # simulate all years
        start_time = time.time()
        for i, year in enumerate(simulated_years):
            sim_ecoData = self.all_sim_ecoData[year]

            # Simulate each cluster every year
            for cluster in range(self.time["clusterNumber"]):
                # optimize operating costs of the district for current cluster
                print(f"\nStarting optimization for cluster {cluster + 1}/{self.time['clusterNumber']} for year {i+1}/{len(simulated_years)}...")
                results_temp = opti_central.run_opti_central(data=self, year=year, cluster=cluster, sim_ecoData=sim_ecoData)

                # save results as attribute
                self.resultsOptimization[year][cluster] = results_temp # Save the results of the optimization for each cluster

            year_results = self.resultsOptimization[year]
            if self.funding_config.get("enabled", False) and all(r is not None for r in year_results.values()):
                initial = annual_operation_funding_heat_mix(year_results, self.clusterWeights)
                fallback = not initial["within_acceptance_band"]
                self.operation_funding_heat_mix[year] = {
                    "initial": initial, "fallback_used": fallback, "final": initial,
                }
                if fallback:
                    print(f"Year {year}: annual funding heat mix outside 72%/12% acceptance band; "
                          "rerunning clusters to minimise heat-mix violations, then operating costs.")
                    for cluster in range(self.time["clusterNumber"]):
                        year_results[cluster] = opti_central.run_opti_central(
                            data=self, year=year, cluster=cluster, sim_ecoData=sim_ecoData,
                            funding_fallback=True)
                    final = (annual_operation_funding_heat_mix(year_results, self.clusterWeights)
                             if all(r is not None for r in year_results.values()) else None)
                    self.operation_funding_heat_mix[year]["final"] = final
                    if final is not None:
                        print(f"Year {year}: fallback annual eligible share={final['renewable_share']}, "
                              f"gas share={final['gas_share']}; original targets met={final['meets_targets']}.")

            if self.funding_config.get("enabled", False):
                self.operating_funding[year] = settle_operating_funding(self, year)

        end_time = time.time()
        print(f"\nOptimization of clusters for all simulated years completed in {end_time - start_time:.2f} seconds.")

        # Check which clusters were unsolvable before post-processing.
        failed_optimizations = []
        for year, clusters in self.resultsOptimization.items():
            for cluster, result in clusters.items():
                if result is None:
                    failed_optimizations.append((year, cluster))

        if failed_optimizations:
            error_message = "The following optimization runs failed:\n"
            for year, cluster in failed_optimizations:
                error_message += f"  - Year: {year}, Cluster: {cluster}\n"

            error_message += "\nPlease check the corresponding 'errorfile_opti_central_*.txt' and '.ilp' files in the 'optimization_results' directory for further information."
            raise Exception(error_message)
        has_heat_grid = any(
            building["buildingFeatures"]["heater"] in ("heat_grid", "heat_grid_OEB", "heat_grid_BEB",)
            for building in self.district
        )

        if has_heat_grid:
            for year, clusters in self.resultsOptimization.items():
                for cluster, result in clusters.items():
                    eh_results = opti_central.get_profiles_eh(result, data=self)
                    eh_dir = os.path.join(self.resultPath, 'EnergyHub')
                    os.makedirs(eh_dir, exist_ok=True)
                    csv_filepath = os.path.join(eh_dir, f"{self.output_scenario_name}_eh_profiles_year_{year}_cluster_{cluster}.csv")
                    eh_results.to_csv(csv_filepath, index=False, sep=';', decimal='.')

    def calculate_ecoData_per_cluster(self):
        ecoData = self.ecoData
        simulated_years = self.ecoData["interpolation_points"]
        observation_time = self.ecoData["observation_time"]

        # select the relevant subset of ecoData for optimization
        single_value_keys = [
            'num_interpolation_points',
            'interpolation_points',
            'observation_time',
            'interest_rate',
            'optimization_focus',
            'investment_sensitivity_enabled',
            'investment_sensitivity_case',
            'investment_sensitivity_cases',
            'hub_electricity_price_mode',
        ]
        # Config loading and sensitivity initialization populate all these keys.
        single_values = {key: self.ecoData[key] for key in single_value_keys}
        ecoData = {k: v for k, v in self.ecoData.copy().items() if k not in single_value_keys}

        # All keys that have co2 in name are undiscounted
        undiscounted_keys = set()
        co2_keys = set([k for k in ecoData.keys() if 'co2' in k.lower()])
        undiscounted_keys.update(co2_keys)

        # Identify the years that belong to each interpolation segment
        year_segments = {k: [] for k in simulated_years}


        for i in range(observation_time): # 0,1,...,observation_time-1
            for j in range(len(simulated_years)):
                if simulated_years[j] == simulated_years[-1]:
                    if i >= simulated_years[j]:
                        year_segments[simulated_years[j]].append(i)
                        break
                if simulated_years[j] <= i < simulated_years[j+1]:
                    year_segments[simulated_years[j]].append(i)
                    break

        all_sim_ecoData = {}

        interest_factor = self.ecoData['interest_rate']
        q = 1 + interest_factor
        if q < 1:
                print(f"Warning: interest factor q < 1 (q={q}). If not wanted check ecoData interest rate.")

        for year in simulated_years:
            relevant_years = year_segments[year]
            all_sim_ecoData[year] = {}  # Initialize dictionary for this year

            n = len(relevant_years)

            if q!=1:
                denom = sum(1/(q**idx) for idx in range(n))
            elif q==1:
                denom = n

            for key in ecoData.keys():
                subset_values = [ecoData[key][i] for i in relevant_years if i < len(ecoData[key])]

                # Calculate present value (PV) of the subset values
                if key in undiscounted_keys:
                    pv = sum(subset_values)  # No discounting for these keys
                    effective_price = pv / n  # For undiscounted values, the effective value is just the average over the years in the segment
                else:
                    pv = sum(val / (q ** idx) for idx, val in enumerate(subset_values))
                    effective_price = pv/denom

                all_sim_ecoData[year][key] = effective_price

            all_sim_ecoData[year].update(single_values)

        if self.ecoData.get("hub_electricity_price_mode", "static") == "dynamic":
            deviation, metadata = load_reference_deviation(self.time["timeResolution"])
            for year in simulated_years:
                all_sim_ecoData[year]["price_supply_el_eh_profile"] = effective_profile(
                    self.ecoData["price_supply_el_eh"], year_segments[year], interest_factor, deviation)
                all_sim_ecoData[year]["revenue_feed_in_el_eh_profile"] = effective_profile(
                    self.ecoData["revenue_feed_in_el_eh"], year_segments[year], interest_factor, deviation)
                all_sim_ecoData[year]["hub_electricity_tariff"] = dict(
                    metadata, represented_year_indices=list(year_segments[year]))

        return all_sim_ecoData

    def calculateKPIs(self):
        """
        Calculate key performance indicators (KPIs).

        Returns
        -------
        None.
        """

        # initialize KPI class
        self.KPIs = KPIs(self)
        # calculate KPIs
        self.KPIs.calculateAllKPIs(self)

        # Plot everything
#        plot_all(self)

    def _network_buildings(self):
        """One network terminal per physical building, without merging thermal models."""
        buildings, positions = {}, {}
        for building in self.district:
            features = building["buildingFeatures"]
            if features["heater"] not in ("heat_grid", "heat_grid_OEB", "heat_grid_BEB"):
                continue
            position = tuple(features["position"])
            physical_id = features.get("physical_building_id", position)
            if physical_id in buildings:
                if buildings[physical_id]["position"] != position:
                    raise ValueError(f"Physical building {physical_id} has inconsistent connection positions.")
                continue
            if position in positions:
                raise ValueError("Different physical buildings have the same network connection position.")
            positions[position] = physical_id
            buildings[physical_id] = dict(id=len(buildings), building=building["unique_name"], position=position)
        if not buildings:
            raise ValueError("No buildings are connected to the heat grid.")
        return list(buildings.values())

    def designNetworkwithNode(self):
        """
        Ignore road restrictions and connect all building nodes and energy center nodes via the shortest path.
        using Minimum Spanning Tree(MST) algorithm

        Returns
        -------
        None.
        """
        # get the input data for the optimizer
        scenario_input_name = self.input_scenario_name or self.scenario_name
        json_path = os.path.join(self.scenario_file_path, f"{scenario_input_name}.json")

        # only get the position of buildings connected to the heat grid
        buildings_info = self._network_buildings()

        if os.path.exists(json_path):
            district_type = self.site["district_parameters"]["district_type"]
            with open(json_path, encoding="utf-8") as json_file:
                jsonData = json.load(json_file)
                transformer_info = jsonData["values"]["energy_hub"]
        else:
            # if JSON file not found → Extract building coordinates from district data
            district_type = "unknown"

            # Randomly choose one building as transformer base
            chosen_building = random.choice(buildings_info)
            base_pos = chosen_building["position"]

            # Apply small random offset between choosen building and transformer (e.g., ±5 meters)
            min_dist = 5  # minimum 5 meters away
            max_dist = 10  # minimum 5 meters away
            distance = random.uniform(min_dist, max_dist)
            angle = random.uniform(0, 2 * math.pi)

            offset_x = distance * math.cos(angle)
            offset_y = distance * math.sin(angle)
            transformer_info = {
                "position": [base_pos[0] + offset_x, base_pos[1] + offset_y]
            }

        run_pipeline_node(district_type, buildings_info, transformer_info,
                          output_dir=self.network_output_path)

    def designNetworkwithRoad(self):
        """
        Consider road constraints, ensuring all main pipelines are laid beneath roads.
        using Steiner Tree algorithm

        Returns
        -------
        None.
        """
        # get the input data for the optimizer
        district_type = self.site["district_parameters"]["district_type"]

        # only get the position of buildings connected to the heat grid
        buildings_info = self._network_buildings()

        scenario_input_name = self.input_scenario_name or self.scenario_name
        with open(os.path.join(self.scenario_file_path, f"{scenario_input_name}.json"), encoding="utf-8") as json_file:
            jsonData = json.load(json_file)
        lines_info = jsonData["values"]["lines_info"]
        transformer_info = jsonData["values"]["energy_hub"]

        real_geometry = jsonData.get("metadata", {}).get("source") == "real"
        parameters = self.site["district_parameters"]
        building_width = 0.0 if real_geometry else parameters["building_width"]
        house_connection = 0.0 if real_geometry else parameters["house_connection"]

        scenario_input_name = self.input_scenario_name or self.scenario_name
        run_pipeline_road(
            district_type,
            building_width,
            house_connection,
            buildings_info,
            lines_info,
            transformer_info,
            topology_label=scenario_input_name,
            output_dir=self.network_output_path,
            real_geometry=real_geometry
        )

    def generateNetwork(self, topology_option):
        """
        Select a method for optimizing the network topology structure and optimize/load file

        Parameters
        ----------
        topology_option: string
            “node”: ignores road constraints,
            “road”: considers road constraints, ensuring all main pipelines are laid beneath roads.
        Returns
        -------
        None.
        """

        # --- Check if the geometry JSON exists ---
        if "district_parameters" not in self.site and topology_option == "road":
            print(
                "The district geometry JSON ('<scenario_name>.json') was not found.\n"
                "The district layout (roads) is not defined, only building positions are available.\n"
                "Switching to topology_option='node' instead of 'road'."
            )
            topology_option = "node"
        else:
            topology_option = topology_option

        # design the heating network
        if topology_option == "node":
            self.designNetworkwithNode()
        elif topology_option == "road":
            self.designNetworkwithRoad()

        # get topology filename
        scenario_input_name = self.input_scenario_name or self.scenario_name
        json_path = os.path.join(self.scenario_file_path, f"{scenario_input_name}.json")
        if os.path.exists(json_path):
            district_type = self.site["district_parameters"]["district_type"]
        else:
            # if JSON file not found
            district_type = "unknown"
        connected_building_count = len(self._network_buildings())
        if topology_option == "road":
            topology_file = f"topology_{topology_option}_{scenario_input_name}.json"
        else:
            topology_file = f"topology_{topology_option}_{district_type}_buildings_{connected_building_count}.json"

        # load the file of the heating network topology
        topology_dir = self.network_output_path or self.scenario_file_path
        with open(os.path.join(topology_dir, topology_file)) as json_file:
            jsonData = json.load(json_file)

        self.pipeline_nodes = jsonData.get("nodes", {})
        self.pipeline_topology = jsonData.get("edges", {})

        parameters = self.site.get("district_parameters", {})
        if parameters.get("source") == "real":
            geometry_dir = os.path.join(self.scenario_file_path, parameters["district_id"])
            footprints = os.path.join(geometry_dir, "buildings.geojson")
            roads = os.path.join(geometry_dir, "roads.geojson")
            if os.path.isfile(footprints) and os.path.isfile(roads):
                plot_network_context(self.pipeline_nodes, self.pipeline_topology, footprints, roads,
                    topology_dir, f"{topology_option}_network_context_{scenario_input_name}",
                    f"Real district {district_type} / {parameters['district_id']} | {topology_option} network")
            else:
                print("Real network context map skipped: footprint or road GeoJSON is not available. Topology is unchanged.")

    def run_heatingnetwork(self):
        """
        design and operate the heating network

        Returns
        -------
        None.
        """

        if self.heat_grid_data["heatgrid_generation"] == "4G":
            #_, param = network_design(self)
            #network_operation(self, param)
            _, param = network_2leiter_simple(self)

        elif self.heat_grid_data["heatgrid_generation"] == "5G":
            _, param = network_5G(self)

        else:
            print("WARNUNG: keine gültige Wärmenetzgeneration angegeben!")


PROFILE_ARRAYS = (
    "occ", "dhw", "dhw_minutely", "elec", "gains", "EV_carprofile",
    "EV_carcharging_ondemand", "ice_carprofile",
)


def generate_flat_profile(user, context, features, inputs, seed, gen_cars):
    """Run the existing user model for one flat, with its own random stream."""
    random.seed(seed)
    np.random.seed(seed)
    started = time.perf_counter()
    # Geometry, household size and appliance demand were already initialized in
    # the parent. Do not draw a new household or a new flat count in the worker.
    user.building = features["building"]
    user.is_residential = True
    user.nb_flats = 1
    user.nb_occ = [inputs["occupants"]]
    user.lighting_index = [inputs["lighting_index"]]
    user.annual_el_demand_per_flat = np.asarray([inputs["annual_el_demand"]])
    user.el_wrapper = []
    user.calcProfiles(
        site=context.site,
        holidays=context.calendar["holidays"],
        time_resolution=context.time["timeResolution"],
        time_horizon=context.time["dataLength"],
        building={"buildingFeatures": features},
        building_devices_data=context.decentral_device_data,
        path=os.path.join(context.resultPath, "demands"),
        initial_day=context.initial_day,
        gen_cars=gen_cars,
        occupants_building=inputs["occupants_building"],
    )
    user.profile_generation_seconds = time.perf_counter() - started
    return user


def combine_flat_profiles(user, results, time_horizon, time_resolution):
    """Sum flat results in index order, independent of completion order."""
    if set(results) != set(range(user.nb_flats)):
        raise ValueError("Missing or unexpected flat results")
    for name in PROFILE_ARRAYS:
        resolution = 60 if name == "dhw_minutely" else time_resolution
        setattr(user, name, np.zeros(int(time_horizon / resolution)))
    user.ev_capacity = [0.0]
    user.individual_car_profiles = []
    user.el_wrapper = []
    user.profile_timings = {}
    user.profile_generation_seconds = 0.0
    for index in range(user.nb_flats):
        flat = results[index]
        for name in PROFILE_ARRAYS:
            values = np.asarray(getattr(flat, name))
            total = getattr(user, name)
            if values.shape != total.shape or not np.isfinite(values).all():
                raise ValueError(f"Invalid flat {index} profile: {name}")
            total += values
        # Each one-flat calculation starts with the same leading zero entry.
        user.ev_capacity.extend(flat.ev_capacity[1:])
        for car in flat.individual_car_profiles:
            car = dict(car)
            car["car_id"] = f"Car_{len(user.individual_car_profiles)}"
            user.individual_car_profiles.append(car)
        user.el_wrapper.extend(flat.el_wrapper)
        for stage, seconds in flat.profile_timings.items():
            user.profile_timings[stage] = user.profile_timings.get(stage, 0.0) + seconds
        user.profile_generation_seconds += flat.profile_generation_seconds


def _initialize_demand_process(context):
    """Set up only the inputs needed by a demand worker in this process."""
    global _demand_process_context
    _demand_process_context = Datahandler.__new__(Datahandler)
    _demand_process_context.__dict__.update(context)


def _generate_demands_process(args):
    """Generate one building with a seed independent of process scheduling."""
    building, calc_profiles, save_profiles, gen_cars, seed = args
    random.seed(seed)
    np.random.seed(seed)
    result = generate_demands_worker_wrapper(
        (_demand_process_context, building, calc_profiles, save_profiles, gen_cars)
    )
    result["user"] = building["user"]
    return result


def _generate_flat_process(args):
    features, inputs, seed, gen_cars = args
    return generate_flat_profile(Users.__new__(Users), _demand_process_context,
                                 features, inputs, seed, gen_cars)


def _finish_flat_building_process(args):
    building, save_profiles, gen_cars, seed = args
    random.seed(seed)
    np.random.seed(seed)
    result = generate_demands_worker_wrapper(
        (_demand_process_context, building, True, save_profiles, gen_cars),
        user_profiles_ready=True,
    )
    result["user"] = building["user"]
    return result


def _generate_flat_district(data, executor, seeds, save_profiles, gen_cars):
    """Use the same pool for all flats and subsequent building finishing tasks."""
    tasks = {}
    flat_results = {}
    for building_index, (building, seed) in enumerate(zip(data.district, seeds)):
        user = building["user"]
        if not user.is_residential:
            future = executor.submit(_generate_demands_process,
                                     (building, True, save_profiles, gen_cars, int(seed)))
            tasks[future] = (building_index, None)
            continue
        flat_results[building_index] = {}
        for flat_index in range(user.nb_flats):
            flat_seed = int(np.random.SeedSequence([int(seed), flat_index]).generate_state(1)[0])
            inputs = {
                "occupants": int(user.nb_occ[flat_index]),
                "occupants_building": int(sum(user.nb_occ)),
                "lighting_index": user.lighting_index[flat_index],
                "annual_el_demand": float(user.annual_el_demand_per_flat[flat_index]),
            }
            future = executor.submit(_generate_flat_process,
                                     (building["buildingFeatures"], inputs, flat_seed, gen_cars))
            tasks[future] = (building_index, flat_index)
    completed_flats = 0
    flat_count = sum(data.district[index]["user"].nb_flats for index in flat_results)
    for future in as_completed(tasks):
        building_index, flat_index = tasks[future]
        result = future.result()
        if flat_index is None:
            yield result
        else:
            flat_results[building_index][flat_index] = result
            completed_flats += 1
            print(f"Flat profiles completed: {completed_flats}/{flat_count}", flush=True)
    # Finish buildings only after all their flat arrays have been combined in
    # fixed order. No worker creates its own nested pool.
    finishing = []
    for index, results in flat_results.items():
        building = data.district[index]
        combine_flat_profiles(building["user"], results,
                              data.time["dataLength"], data.time["timeResolution"])
        results.clear()
        finishing.append(executor.submit(_finish_flat_building_process,
                         (building, save_profiles, gen_cars, int(seeds[index]))))
    for future in as_completed(finishing):
        yield future.result()


def generate_demands_worker_wrapper(args, user_profiles_ready=False):
    """
    Wrapper outside the class for parallel demand generation.
    Args contains (self_ref, building, calcUserProfiles, saveUserProfiles, gen_cars).
    """
    self_ref, building, calcUserProfiles, saveUserProfiles, gen_cars = args
    timings = self_ref.generate_demands_worker(building, calcUserProfiles, saveUserProfiles, gen_cars=gen_cars,
                                              user_profiles_ready=user_profiles_ready)

    result = {
        "unique_name": building["unique_name"],
        "timings": timings,
        "elec": building["user"].elec,
        'dhw': building["user"].dhw,
        "dhw_minutely": building["user"].dhw_minutely,
        'cooling': building["user"].cooling,
        'heating': building["user"].heat,
        'occ': building["user"].occ,
        'EV_carcharging_ondemand': building["user"].EV_carcharging_ondemand,
        'EV_carprofile': building["user"].EV_carprofile,
        "ev_capacity": building["user"].ev_capacity,
        'ice_carprofile': building["user"].ice_carprofile,
        'gains': building["user"].gains,
        "nb_units": building["user"].nb_units,
        'nb_occ': building["user"].nb_occ,
        'envelope': building["envelope"],
        'night_setback': building["buildingFeatures"]["night_setback"],
        'individual_car_profiles': building["user"].individual_car_profiles
    }

    return result

def parse_position(val):
    """
    The building coordinates read directly from CSV files are often irregular and need correction.
    For example: ('1','2','.','3',',','4','5','.','6') → (12.3, 45.6)
    """
    # If the input is a string like "(12.3,45.6)", parse it into a tuple of floats.
    if isinstance(val, str):
        return tuple(float(x.strip()) for x in val.strip("()").split(","))
    # If the input is a tuple or list of characters like ('1', '2', '.', '3', ',', '4', '5', '.', '6')
    elif isinstance(val, (tuple, list)):
        pos_str = "".join(val)
        return tuple(float(x.strip()) for x in pos_str.strip("()").split(","))
    # For other data types, return the value as is.
    return val
