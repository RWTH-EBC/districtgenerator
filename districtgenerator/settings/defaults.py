"""
Configuration of the districtgenerator.

Each topic (location, time, buildings, economics, solver, heat grid, devices, report, ...) is a pydantic
settings class with default values. :func:`load_global_config` reads a ``.env.CONFIG`` file from
``data/inputs/configs`` (or a project folder or an absolute path) and overrides the defaults; the result is a :class:`GlobalConfig`.
Nested parameters use a double underscore, e.g. ``SOLVER_OPTIONS__TIME_LIMIT=600``.
"""
import logging
from dataclasses import field
import os
import warnings

from typing import Dict, Literal, Optional, Set, Tuple, ClassVar, Annotated

from pydantic import BaseModel, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from districtgenerator.utilities.paths import CONFIGS_DIR

logger = logging.getLogger(__name__)

#############################
# NOTE: After changing parameters, defaults or their comments in this file, regenerate the template:
#   python -m districtgenerator.settings.generate_env_example
#############################

### Helper functions ###
def parse_float_list(value: any) -> list[float]:
    """
    Parses a comma-separated string of floats into a list of floats.
    If the input is already a list, it returns it directly.

    Parameters
    ----------
    value : any
        The input value to parse. It can be a list of floats, a comma-separated string
        of floats, or an empty string.

    Returns
    -------
    list[float]
        A list of floats parsed from the input value.
    """
    if isinstance(value, list):
        try:
            return [float(x) for x in value]
        except ValueError as e:
            raise ValueError(f"Error parsing list elements of {value} into floats: {e}")

    if isinstance(value, str):
        # Remove whitespaces
        value = value.strip()
        # Remove [] at front and back if present
        if value.startswith('[') and value.endswith(']'):
            value = value[1:-1]
        if not value:
            return []
        return [float(x.strip()) for x in value.split(',')]

    if isinstance(value, (int, float)):
        return [float(value)]
    raise ValueError(f"Cannot parse {type(value)} into a list of floats")

def build_nested_dicts(model, compute_inv_var=False):
    """
    Collect the fields 'NAME__key' of a config into its empty dict field 'NAME'.

    Further '__' create nested dicts, e.g. 'NAME__a__b' becomes NAME["a"]["b"].
    The individual fields are removed afterwards.

    Parameters
    ----------
    model : BaseSettings
        Config instance with empty dict fields and their prefixed individual fields.
    compute_inv_var : bool, optional
        If True, add 'inv_var' = 'inv_base' * (1 - 'inv_subsidy_rate') to each device dict
        that contains both keys. The default is False.

    Returns
    -------
    BaseSettings
        The same config instance, as required by pydantic model validators.
    """
    # Snapshot of the field names, as fields are deleted during the loop
    field_names = list(model.__dict__.keys())

    for field_name in field_names:
        # Skip fields that were already moved into a dict
        if not hasattr(model, field_name):
            continue
        # Only empty dict fields are filled, e.g. HP = {} with HP__cap_max, HP__inv_base, ...
        if not (isinstance(getattr(model, field_name), dict) and getattr(model, field_name) == {}):
            continue

        target_dict = {}
        prefix = f"{field_name}__"
        member_names = [name for name in field_names if name.startswith(prefix) and hasattr(model, name)]

        for attr_name in member_names:
            # Split the rest of the name by '__' to support nested dicts
            keys = attr_name[len(prefix):].split('__')
            current_dict = target_dict
            for key in keys[:-1]:
                current_dict = current_dict.setdefault(key, {})
            current_dict[keys[-1]] = getattr(model, attr_name)

        # Investment costs after subsidies
        if compute_inv_var and 'inv_base' in target_dict and 'inv_subsidy_rate' in target_dict:
            target_dict['inv_var'] = target_dict['inv_base'] * (1 - target_dict['inv_subsidy_rate'])

        # Set the dictionary first, then delete the individual fields
        setattr(model, field_name, target_dict)
        for attr_name in member_names:
            delattr(model, attr_name)

    return model

### Configuration Classes ###
class LocationConfig(BaseSettings):
    """
    LocationConfig class to manage location-related parameters for the district generator.
    This class contains parameters related to the geographical location, time zone, albedo,
    and TRY (Test Reference Year) data used in the district generator.
    """
    timeZone: float = 1         # Shift between the location's time and GMT in hours. CET would be 1.
    albedo: float = 0.2         # Ground reflectance. 0 refers to 0% and 1 refers to 100%.
    TRYYear: str = 'TRY2015'    # Test reference year of DWD. Possible entries are TRY2015 and TRY2045.
    TRYType: str = 'Jahr'       # Test reference conditions of DWD. Possible entries are Jahr, Somm, Wint.
    district_area: float = 0.5   # Area of the district in ha (hectare)
    zip: str = '10115'          # Zip code of the location.
    enable_trafoMax_W: bool = False  # Consider active power cap for the district transformer. If set, it is used for BOTH import and export at the GNP.
    trafoMax_W: float = 500000.0 # Active power cap for the district transformer. If set, it is used for BOTH import and export at the GNP. (Watt)
    enable_buildingMax_W: bool = False # Consider per-building maximum import/export at the building PCC.
    buildingMax_W: float = 50000.0  # Per-building maximum import/export at the building PCC. (Watt)


    # File format of each DWD test reference year: first data row (after the header)
    # and weekday of January 1st (0 = Monday). Not settable via .env, it describes the files.
    TRY_FORMATS: ClassVar[Dict[str, Dict[str, int]]] = {
        "TRY2015": {"first_row": 35, "initial_day": 3},  # Thursday
        "TRY2045": {"first_row": 37, "initial_day": 6},  # Sunday
    }
    ALLOWED_TRY_YEARS: ClassVar[Set[str]] = set(TRY_FORMATS)  # keys of TRY_FORMATS
    ALLOWED_TRY_TYPES: ClassVar[Set[str]] = {"Jahr", "Somm", "Wint"}

    # Fallback if the zip code is not in plz_geocoord_matched.xlsx: Aachen and its TRY weather station
    FALLBACK_ZIP: ClassVar[str] = "52064"
    FALLBACK_WEATHER_STATION: ClassVar[str] = "507755060854"

    # Cooling load zones (Kühllastzonen) of VDI 2078: (mean summer temperature, daily amplitude) in °C.
    # Used for the design temperature of the cooling load, the default zone applies to unknown zones.
    COOLING_LOAD_ZONES: ClassVar[Dict[int, Tuple[float, float]]] = {
        1: (23.3, 6.7),  # Zone 1 (cool)
        2: (24.1, 7.4),  # Zone 2 (moderate)
        3: (25.0, 8.0),  # Zone 3 (warm)
        4: (26.1, 8.4),  # Zone 4 (hot)
    }
    DEFAULT_COOLING_LOAD_ZONE: ClassVar[int] = 3

    model_config = SettingsConfigDict(
        extra = 'ignore' # Ignores all other variables in the .env.CONFIG file
    )

    @field_validator('albedo')
    def validate_albedo(cls, v: float) -> float:
        """Validate that albedo is between 0.0 and 1.0."""
        if not (0.0 <= v <= 1.0):
            raise ValueError("albedo must be between 0.0 and 1.0.")
        return v

    @model_validator(mode='after')
    def check_try_settings(self) -> 'LocationConfig':
        """Validate TRYYear and TRYType against their allowed values."""
        if self.TRYYear not in self.ALLOWED_TRY_YEARS:
            raise ValueError(f"TRYYear must be one of {self.ALLOWED_TRY_YEARS}, got '{self.TRYYear}'")

        if self.TRYType not in self.ALLOWED_TRY_TYPES:
            raise ValueError(f"TRYType must be one of {self.ALLOWED_TRY_TYPES}, got '{self.TRYType}'")

        return self

class TimeConfig(BaseSettings):
    """
    TimeConfig class to manage time-related parameters for the district generator.
    This class contains parameters related to time resolution, cluster length, and data length
    used in the district generator.
    """
    timeResolution: int = 3600  # Required time resolution in seconds. Tip: 3600 refers to an hourly resolution. 900 to a 15min resolution.
    clusterLength: int = 604800 # Length of cluster. Tip: 604800 refers to one week. 86400 for one day.
    clusterNumber: int = 4      # Number of clusters
    dataResolution: int = 3600  # Time resolution of input data in seconds. (If you don't change weather data, here is no need to change).
    dataLength: int = 31536000  # Length of input data in seconds. (If you don't change weather data, here is no need to change).
    #TODO: Move Project Time here
    #TODO: Add index of interpolation years for multiyear simulations


    model_config = SettingsConfigDict(
        extra = 'ignore' # Ignores all other variables in the .env.CONFIG file
    )

    @model_validator(mode='after')
    def check_hourly_input_data(self) -> 'TimeConfig':
        """Warn if the input data is not hourly, as some time steps are then not in hours."""
        if self.dataResolution != 3600:
            warnings.warn(f"dataResolution is {self.dataResolution} s, but the soil temperature and the heat grid "
                          f"demand sums use dt = timeResolution / dataResolution as hours. "
                          f"This is only correct for hourly input data (3600 s).")
        return self

class DesignBuildingConfig(BaseSettings):
    """
    DesignBuildingConfig class to manage design parameters for all buildings in the district generator.
    This class contains parameters related to building design, such as temperature settings, ventilation rates,
    building types, retrofit options, and domestic hot water (DHW) load.
    """
    T_set_min: float = 20.0         # Required minimum indoor temperature (for heating load calculation) in degrees Celsius
    T_set_min_night: float = 18.0   # Required minimum indoor temperature at night (for heating load calculation) in degrees Celsius
    T_set_min_free_day: float = 16.0 # Minimum required indoor temperature on a non-working day in a non-residential building (for heating load calculations)
    T_set_max: float = 23.0         # Required maximum indoor temperature (for cooling load calculation) in degrees Celsius
    T_set_max_night: float = 28.0   # Required maximum indoor temperature at night (for cooling load calculation) in degrees Celsius
    T_bivalent: float = -2.0        # Dual mode temperature (for heat pump design) in degrees Celsius
    T_heatlimit: float = 15.0       # Limit temperature (for heat pump design)
    ventilation_rate: float = 0.5  # Room ventilation rate in 1/h (per hour)
    thermal_model_type: str = '7R2C'  # Thermal building model type. Possible entries are '5R1C' and '7R2C'
    # Design load of the domestic hot water (DHW) supply:
    # 'minutely': maximum of the 60-minute moving average of the minutely DHW profile (needs that profile,
    #             i.e. SAVE_MINUTELY_PROFILES=True if profiles are loaded from files)
    # 'envelope': specific DHW power per building type (dhwpower) times the floor area, no minutely profile needed
    dhw_design: Literal['minutely', 'envelope'] = 'minutely'
    # Legacy options of the compas branch (residential buildings only):
    # measured U-values of the scenario (columns thermalTransmittanceFacade/Roof/Floor/Window) replace the TABULA values
    use_scenario_u_values: bool = False
    # additional insulation in m needed to reach the U-values (5R1C only, envelope.thick_req)
    calc_insulation_thickness: bool = False

    # --- Building heating-system design temperatures by age class and retrofit level ---
    # retrofit: 0=standard, 1=retrofit, 2=advanced retrofit
    # Source:
    # Wüllhorst et al. (2025), "Impact of hybrid heat pump shares and building envelope
    # retrofit rates on load penetration in German low-voltage grids",
    # DOI: 10.1016/j.apenergy.2025.125530
    # Temperature levels represent supply/return temperatures

    hp_sink_temp_levels: Dict[str, Dict[int, Tuple[float, float]]] = Field(
        default_factory=lambda: {
            "2010-": {0: (35.0, 30.0), 1: (35.0, 30.0), 2: (35.0, 30.0)},
            "1984-2009": {0: (52.5, 42.5), 1: (40.05, 34.35), 2: (36.55, 31.55)},
            "1979-1983": {0: (70.0, 55.0), 1: (45.1, 38.7), 2: (38.1, 33.1)},
            "1969-1978": {0: (70.0, 55.0), 1: (42.8, 37.2), 2: (36.9, 31.9)},
            "1958-1968": {0: (70.0, 55.0), 1: (41.4, 36.2), 2: (35.0, 30.0)},
            "-1957": {0: (70.0, 55.0), 1: (39.6, 34.6), 2: (35.0, 30.0)},
        }
    )

    # Optional low-temperature measures replace the nominal supply and return
    # temperatures used to construct the building heating curve.
    # Source:
    # KWW-Technikkatalog Wärmeplanung
    low_temp_measures_supply_nom: float = 50.0  # °C
    low_temp_measures_return_nom: float = 40.0  # °C

    # Currently not in .env.CONFIG as info is static:
    # Abbreviations of the selectable building types.
    buildings_short: list = field(default_factory=lambda: ["SFH", "MFH", "TH", "AB","OB","SC","GS", "RE", "UNI", "HOSPITAL", "CULTURE", "SPORT", "RETAIL", "WORKSHOP"])
    # Names of the four selectable building types.
    buildings_long: list = field(default_factory=lambda: ["single_family_house", "multi_family_house", "terraced_house", "apartment_block", "office", "school", "grocery_store", "restaurant", "research_building", "healthcare_building", "cultural_building", "sports_hall", "retail_building", "workshop_building"])
    # Abbreviations of the retrofit levels.
    retrofit_short: list = field(default_factory=lambda: [0, 1, 2])
    # Names of the retrofit levels.
    retrofit_long: list = field(default_factory=lambda: ['tabula_standard', 'tabula_retrofit', 'tabula_adv_retrofit'])
    # Abbreviations of the retrofit levels of the non residential buildings.
    retrofit_short_non_residential: list = field(default_factory=lambda: [0, 1, 2])
    # Names of the retrofit levels of the non residential buildings
    retrofit_long_non_residential: list = field(default_factory=lambda: ["not retrofitted", "partially retrofitted", "completely retrofitted"])
    # Abbreviations of the construction types of the non residential buildings
    construction_type_short: list = field(default_factory=lambda: [0, 1, 2])
    # Names of the construction types of the non residential buildings
    construction_type_long: list = field(default_factory=lambda: ["Light", "Medium", "Heavy"])
    # The additional power required by the heating system to meet the domestic hot water demand per square meter in the building types:
    # SFH, MFH, TH, AB, OB, SC, GS, and RE, and UNI, HOSPITAL, CULTURE, SPORT, RETAIL, WORKSHOP.
    # Source: SIA2024 Standard-Nutzungsbedingungen für die Energie- und Gebäudetechnik"
    dhwpower: list = field(default_factory=lambda: [3, 3, 3, 3, 7.1, 8.6, 7.2, 24, 5.8, 6.4, 12, 30.7, 1.9, 0.95])
    # Mean drawoff DHW volume per day and person for each building type (SFH, MFH, TH, AB, OB, SC, GS, RE, UNI, HOSPITAL, CULTURE, SPORT, RETAIL, WORKSHOP).
    # Source: 12831-3/A100 Table NA.4 for residential buildings and SIA2024 Standard-Nutzungsbedingungen für die Energie- und Gebäudetechnik for non-residential buildings
    mean_drawoff_vol_per_day: list = field(default_factory=lambda: [40, 40, 40, 40, 6, 1.5, 1.5, 8, 2, 60, 2, 100, 2, 3])

    model_config = SettingsConfigDict(
        extra = 'ignore' # Ignores all other variables in the .env.CONFIG file
    )

class EcoConfig(BaseSettings):
    """ EcoConfig class to manage economic parameters for the district generator.
    This class contains parameters related to energy prices, CO2 emissions, and other economic factors
    used in the district generator.
    """
    # General economic parameters
    interest_rate: float = 0.05  # Interest rate for the device operational optimization analysis. The interest rate affects the annualization of the investments according to VDI 2067.
    observation_time: int = 20  # Project lifetime, for the device operational optimization analysis. The project lifetime affects annualization of investments according to VDI 2067 in years
    optimization_focus: int = 0  # Optimization focus. Annual costs vs CO2 emissions. '0' means only cost optimization; '1' means only CO2 optimization.

    # The interpolation points can be either defined by specifying the exact years in interpolation_points or by choosing a number of interpolation points num_interpolation_points.
    # *Warning: num_interpolation_points overrides interpolation_points if both are specified.
    num_interpolation_points: Optional[int] = 1 # Number of interpolation points if not None these are used, otherwise the exact position is used
    interpolation_points: str | list[int] = [0,5,10,15] # Exact interpolation points if num_interpolation_points is None, these points are used for interpolation


    # electricity prices and feed-in revenue in €/kWh
    price_supply_el: str | list = [0.3460]    # Electricity price in €/kWh
    revenue_feed_in_el: str | list = [0.0794]  # Feed-in electricity price in €/kWh

    price_supply_el_eh: str | list = [0.1590]  # Electricity price for the energy hub in €/kWh
    revenue_feed_in_el_eh: str | list = [0.0794] # Feed-in electricity price for the energy hub in €/kWh

    # gas and other fuel prices in €/kWh
    price_supply_gas: str | list = [0.1230]   # Gas price in €/kWh
    price_supply_gas_eh: str | list = [0.0820] # Gas price for the energy hub in €/kWh
    revenue_feed_in_gas: str | list = [0.02]  # Revenue for natural gas feed-in €/kWh
    price_gasoline_liter: str | list = [1.70]  # Gasoline price in €/liter
    price_hydrogen: str | list = [0.2990]         # Hydrogen price in €/kWh
    price_waste: str | list = [0.1]            # Waste price in €/kWh
    price_biomass: str | list = [0.0580]         # Biomass price in €/kWh
    price_oil: str | list = [0.90]           # Oil price in €/kWh
    price_district_heat: str | list = [0.16385]  # Gross district heat price in €/kWh

    # CO2 emission factors in kg/kWh
    co2_el_grid: str | list = [0.328]          # CO2 emissions for electricity import (grid mix) in kg/kWh
    co2_gas: str | list = [0.240]              # CO2 emissions for burning natural gas in kg/kWh
    co2_biom: str | list = [0.020]              # CO2 emissions for burning biomass in kg/kWh
    co2_hydrogen: str | list = [0.0402]           # CO2 emissions for burning hydrogen in kg/kWh
    co2_oil: str | list = [0.310]              # CO2 emissions for burning oil in kg/kWh
    co2_waste: str | list = [0.02]              # CO2 emissions for burning waste in kg/kWh
    co2_district_heat: str | list = [0.200]    # CO2 emissions for district heat in kg/kWh

    # Co2 tax in €/t_CO2
    co2_tax: str | list = [0]              # CO2 tax. Tax on CO2 emissions due to burning natural gas, biomass or waste in €/t_CO2 if relevant for consumer

    @field_validator('interpolation_points','price_supply_el', 'revenue_feed_in_el', 'price_supply_el_eh',
                     'revenue_feed_in_el_eh', 'price_supply_gas', 'price_supply_gas_eh', 'revenue_feed_in_gas',
                     'price_gasoline_liter', 'price_hydrogen', 'price_waste',
                     'price_biomass', 'price_oil', 'price_district_heat',
                     'co2_el_grid', 'co2_gas', 'co2_biom', 'co2_hydrogen',
                     'co2_oil', 'co2_waste', 'co2_district_heat', 'co2_tax', mode='before')
    @classmethod
    def parse_to_float_list(cls, v):
        """Convert input to list of floats"""
        return parse_float_list(v)

    @field_validator('num_interpolation_points', mode='before')
    @classmethod
    def parse_none_string(cls, v):
        """Convert string 'None' to Python None"""
        if v == "None" or v == "null" or v == "" or v is None:
            return None
        return int(v)

    @model_validator(mode='after')
    def expand_lists_to_observation_time(self) -> 'EcoConfig':
        """
        Expand all price and CO2 lists to match observation_time.
        If list has only 1 element, repeat it observation_time times.
        If list is shorter than observation_time, repeat the last value, and give a console warning.
        If list is longer, truncate to observation_time, and give a console warning.
        """
        # List of all time dependent parameters
        params_to_expand = [
            'price_supply_el', 'revenue_feed_in_el', 'price_supply_el_eh', 'revenue_feed_in_el_eh',
            'price_supply_gas', 'price_supply_gas_eh', 'revenue_feed_in_gas', 'price_gasoline_liter', 'price_hydrogen',
            'price_waste', 'price_biomass', 'price_oil', 'price_district_heat',
            'co2_el_grid', 'co2_gas', 'co2_biom', 'co2_hydrogen', 'co2_oil', 'co2_waste', 'co2_district_heat', 'co2_tax'
        ]

        for param_name in params_to_expand:
            current_list = getattr(self, param_name)

            if not type(current_list) == list:
                raise ValueError(f"{param_name} must be a list")

            if len(current_list) == 0:
                raise ValueError(f"{param_name} cannot be an empty list")
            elif len(current_list) == 1:
                # Single value - repeat for all years
                setattr(self, param_name, current_list * self.observation_time)
            elif len(current_list) < self.observation_time:
                # List too short - extend with last value
                last_value = current_list[-1]
                extended_list = current_list + [last_value] * (self.observation_time - len(current_list))
                setattr(self, param_name, extended_list)
                logger.warning(f"{param_name.upper()} has {len(current_list)} values, but OBSERVATION_TIME is "
                               f"{self.observation_time} years: the last value ({last_value}) is used for the remaining years.")
            elif len(current_list) > self.observation_time:
                # List too long - truncate
                setattr(self, param_name, current_list[:self.observation_time])
                logger.warning(f"{param_name.upper()} has {len(current_list)} values, but OBSERVATION_TIME is "
                               f"{self.observation_time} years: only the first {self.observation_time} values are used.")
            # else: length matches exactly, no change needed

        return self

    @model_validator(mode='after')
    def select_interpolation_points(self) -> 'EcoConfig':
        """Select interpolation points based on num_interpolation_points if specified."""
        if self.num_interpolation_points is not None:
            # Validate num_interpolation_points value
            if self.num_interpolation_points < 1:
                raise ValueError("num_interpolation_points must be at least 1.")
            if self.num_interpolation_points > self.observation_time:
                raise ValueError(f"num_interpolation_points cannot be greater than observation_time. Max is one per year {self.observation_time}.")

            # First interpolation point is always year 0
            selected_points = [0]

            # Assign the remaining points evenly, to generate time windows of equal length
            if self.num_interpolation_points > 1:
                step = self.observation_time / (self.num_interpolation_points)
                for i in range(1, self.num_interpolation_points):
                    point = round(i * step)
                    selected_points.append(point)

            # Override interpolation_points with selected points
            self.interpolation_points = selected_points

        else: # Validate if the interpolation points are within the observation time
            invalid_points = []
            for point in self.interpolation_points:
                if point < 0 or point >= self.observation_time:
                    invalid_points.append(point)

            if invalid_points:
                raise ValueError(f"The following interpolation points are invalid for the given observation time of {self.observation_time} years: {invalid_points} (Max is {self.observation_time - 1})")

        return self

    model_config = SettingsConfigDict(
        extra = 'allow' # Keeps all other variables of the .env.CONFIG file as additional fields
    )

class PhysicsConfig(BaseSettings):
    """
    PhysicsConfig class to manage physical constants and parameters used in the district generator.
    """
    rho_air: float = 1.2        # kg/m3
    c_p_air: float = 1000.0     # J/(kg*K)
    rho_water: float = 1000.0   # kg/m3
    c_p_water: float = 4.18     # J/(kg*K)

    model_config = SettingsConfigDict(
        extra = 'ignore' # Ignores all other variables in the .env.CONFIG file
    )

class PyomoConfig(BaseSettings):
    """
    PyomoConfig class to manage the configuration of the Pyomo optimization solver.
    """
    solver_name: str = "highs"     # Name of the solver to be used. Options: 'gurobi', 'highs', 'cbc' etc. highs does not require any additional download or license. Already available if all packages in requirements.txt are installed.
    solver_executable: Optional[str] = None   # Path to solver executable, if needed
    solver_options__time_limit: int = 600          # Time limit in seconds for each optimization run
    solver_options__mip_gap: float = 0.01            # Acceptable MIP gap from optimal solution
    solver_options__threads: int = 4               # Number of threads to use for solving
    solver_options__nonconvex: int = 2            # Allow non-convex problems
    solver_options__dual_reductions: int = 1        # Try to reduce the model size before solving 1 = yes, 0 = no -> May slightly change results
    solver_options: dict = {}

    @field_validator('solver_executable', mode='before')
    @classmethod
    def parse_none_string(cls, v):
        """Convert string 'None' to Python None"""
        if v == "None" or v == "null" or v == "":
            return None
        return v

    @model_validator(mode='after')
    def build_device_dicts(self) -> 'PyomoConfig':
        """Build the solver option dictionary from individual parameters."""
        return build_nested_dicts(self)

    model_config = SettingsConfigDict(
        extra = 'ignore' # Ignores all other variables in the .env.CONFIG file
    )

class HeatGridConfig(BaseSettings):
    """
    Manages the configuration for the district heating network.

    This class defines the default parameters for the physical, thermal, and economic
    properties of a heating grid. It includes settings for operating temperatures,
    physical dimensions, material properties, and costs.
    """

    generation: str = "4th"      # Heating network generation, selected between:"3rd", "4th" and "5th"
    topology_option: str = "node"  # Whether consider road constraints in pipeline topology optimization, selected between:"node" and "road"
    temperature_mode: str = "constant" # selected between: "constant" and "heating_curve"(controlled within limits depending on the outdoor temperature)
    heuristic: bool = True # selected between: True (heuristic method) and False (optimization method)
    # Simple thermal network: if the required nominal diameter exceeds the largest pipe of the catalogue (high linear
    # heat density, e.g. large non-residential buildings on a small district area), use the largest pipe with a
    # warning instead of stopping with an error.
    pipe_size_fallback: bool = False
    D_heating_network: float = 1.0      # Distance between the centerlines of the supply and return pipelines in meters.
    T_hot_cooling_network: float = 12.0  # Flow temperature of the cooling network in degrees Celsius.
    T_cold_cooling_network: float = 6.0  # Return temperature of the cooling network in degrees Celsius.
    D_cooling_network: float = 1.0      # Distance between the centerlines of supply and return pipelines in meters.
    delta_T_heatTransfer: float = 5.0    # Temperature difference in heat exchangers in Kelvin.
    life_time: int = 40                 # Lifetime of the heating network and its components in years.
    asphaltlayer: int = 1               # Consideration of asphalt layer (1 = yes, 0 = no).
    d_asph: float = 0.18             # Asphalt layer thickness in meters.
    grid_depth: float = 1.0             # Installation depth of the grid beneath the surface in meters.
    k_soil: float = 1.52                # Soil heat conductivity in W/(m*K). Source: Median value from table 4.1 Wessolek, G. (2022). Parametrisierung thermischer Bodeneigenschaften: Endbericht

    # Fixed surface and material properties of the soil temperature model. Not settable via .env.
    # alpha_s: surface absorptance [-], epsilon_s: surface emissivity [-], f: surface evaporation rate [-]
    # Source soil: Badache (2015), http://dx.doi.org/10.1016/j.renene.2015.06.020
    SOIL_SURFACE: ClassVar[Dict[str, float]] = {"alpha_s": 0.9, "epsilon_s": 0.9, "f": 0.7}
    # Source asphalt: VDI Wärmeatlas for alpha_s and epsilon_s, f assumed like dry soil (Badache 2015)
    ASPHALT_SURFACE: ClassVar[Dict[str, float]] = {"alpha_s": 0.93, "epsilon_s": 0.93, "f": 0.3}
    C_SOIL: ClassVar[float] = 2.4e6     # Soil volumetric heat capacity in J/(m^3*K). Source: Table 1.1 Wessolek, G. (2022). Parametrisierung thermischer Bodeneigenschaften: Endbericht
    K_ASPH: ClassVar[float] = 0.76      # Asphalt heat conductivity in W/(m*K). Source: VDI Wärmeatlas
    C_ASPH: ClassVar[float] = 2.1e6     # Asphalt volumetric heat capacity in J/(m^3*K). Source: VDI Wärmeatlas
    k_PUF: float = 0.03                 # Polyurethane foam heat conductivity. Source: VDI Wärmeatlas
    k_PE: float = 0.4                 # Polyethylene heat conductivity. Source: VDI Wärmeatlas
    h_loss_subst: float = 5      # Heat losses at the substation as a percentage (%). Source: Technikkatalog Wärmeplanung 2024
    dp_substation: float = 75000.0        # Pressure drop at the substation in Pascal (Pa). Source: Technikkatalog Wärmeplanung 2024
    dp_energy_hub: float = 100000.0        # Pressure drop at the energy hub in Pascal (Pa). Source: Technikkatalog Wärmeplanung 2024
    C_subst: float = 584        # Investment costs for the substation in €/kW_th. Source: Technikkatalog Wärmeplanung 2024
    cost_om_subst: float = 50                  #Operation & Maintenance (O&M) costs in €/MWh_th. Source: Technikkatalog Wärmeplanung 2024
    lifetime_subst: int = 25                 # Lifetime of the substation in years. Source: Technikkatalog Wärmeplanung 2024
    C_OM: float = 1.44               # Annual fixed Operation & Maintenance (O&M) costs in % of the investment costs.

    T_hot_heating_network__constant__3rd: float = 80.0  # Supply temperature of 3rd generation heat grid in degrees Celsius.
    T_hot_heating_network__constant__4th: float = 55.0  # Supply temperature of 4th generation heat grid in degrees Celsius.
    T_hot_heating_network__constant__5th: float = 18.0  # Supply temperature of 5th generation heat grid in degrees Celsius.
    T_hot_heating_network__heating_curve__max__3rd: float = 75.0  # Supply temperature of 3rd generation heat grid when outdoor temperature is high in degrees Celsius.
    T_hot_heating_network__heating_curve__max__4th: float = 50.0  # Supply temperature of 4th generation heat grid when outdoor temperature is high in degrees Celsius.
    T_hot_heating_network__heating_curve__max__5th: float = 18.0  # Supply temperature of 5th generation heat grid when outdoor temperature is high in degrees Celsius.
    T_hot_heating_network__heating_curve__min__3rd: float = 85.0  # Supply temperature of 3rd generation heat grid when outdoor temperature is low in degrees Celsius.
    T_hot_heating_network__heating_curve__min__4th: float = 65.0  # Supply temperature of 4th generation heat grid when outdoor temperature is low in degrees Celsius.
    T_hot_heating_network__heating_curve__min__5th: float = 14.0  # Supply temperature of 5th generation heat grid when outdoor temperature is low in degrees Celsius.
    T_hot_heating_network: dict = {}

    T_cold_heating_network__constant__3rd: float = 50.0  # Return temperature of 3rd generation heat grid in degrees Celsius.
    T_cold_heating_network__constant__4th: float = 35.0  # Return temperature of 4th generation heat grid in degrees Celsius.
    T_cold_heating_network__constant__5th: float = 11.0  # Return temperature of 5th generation heat grid in degrees Celsius.
    T_cold_heating_network__heating_curve__max__3rd: float = 45.0  # Return temperature of 3rd generation heat grid when outdoor temperature is high in degrees Celsius.
    T_cold_heating_network__heating_curve__max__4th: float = 30.0  # Return temperature of 4th generation heat grid when outdoor temperature is high in degrees Celsius.
    T_cold_heating_network__heating_curve__max__5th: float = 11.0  # Return temperature of 5th generation heat grid when outdoor temperature is high in degrees Celsius.
    T_cold_heating_network__heating_curve__min__3rd: float = 50.0  # Return temperature of 3rd generation heat grid when outdoor temperature is low in degrees Celsius.
    T_cold_heating_network__heating_curve__min__4th: float = 40.0  # Return temperature of 4th generation heat grid when outdoor temperature is low in degrees Celsius.
    T_cold_heating_network__heating_curve__min__5th: float = 7.0   # Return temperature of 5th generation heat grid when outdoor temperature is low in degrees Celsius.
    T_cold_heating_network: dict = {}


    fluid__c_f: float = 4180.0      # Specific heat capacity of the fluid in J/(kg*K).
    fluid__rho_f: float = 1000.0    # Density of the fluid in kg/m3.
    fluid__nu_f: float = 0.66e-6    # Kinematic viscosity of the fluid in m2/s at 40°C.
    fluid: dict = {}

    pump__eta_pump: float = 0.65        # Electric pump efficiency (0 < eta_pump <= 1).
    pump__inv_pump: float = 700.0       # Investment costs of the pump in €/kW.
    pump__pump_lifetime: int = 10       # Pump lifetime in years.
    pump__cost_om_pump: float = 0.03    # Pump O&M share (fraction of investment cost per year).
    pump: dict = {}

    pipe__f_fric: float = 0.025         # Friction factor (dimensionless). (Initial friction factor for iteration)
    pipe__dp_pipe_max: float = 400.0    # Max pressure gradient in Pa/m.
    pipe__dp_pipe_min: float = 30.0     # Min pressure gradient in Pa/m.
    pipe__pipe_lifetime: int = 30       # Pipe lifetime in years.
    pipe__cost_om_pipe: float = 0.005    # Pipe O&M share (fraction of investment cost per year).
    pipe: dict = {}


    @model_validator(mode='after')
    def build_device_dicts(self) -> 'HeatGridConfig':
        """Build all nested dictionaries (e.g. network temperatures) from individual parameters."""
        return build_nested_dicts(self)


    model_config = SettingsConfigDict(
        extra = 'ignore' # Ignores all other variables in the .env.CONFIG file
    )

class EHDOConfig(BaseSettings):
    """
    EHDOConfig class to manage the configuration of the Energy Hub Design Optimization (EHDO) model.
    This class contains parameters relevant for the central optimization of energy and heat distribution in the
    district generator. It configures e.g. the use of certain technologies (electricity, gas, biomass, hydrogen, etc.)
    and their respective prices, CO2 emissions, and supply limits.
    """

    # Electricity configuration
    enable_supply_el: bool = True           # Enable electricity supply, bool.
    enable_feed_in_el: bool = True          # Enable feed-in tariff for electricity, bool.
    enable_price_cap_el: bool = False       # Enable electricity capacity price, bool.
    price_cap_el: float = 60                # Electricity capacity price in €/kWh.
    enable_cap_limit_el: bool = False       # Consider capacity of grid connection, bool.
    cap_limit_el: float = 100000       # Capacity of grid connection in kW.
    enable_supply_limit_el: bool = False    # Enable restriction of electricity demand from grid, bool.
    supply_limit_el: float = 100000         # Restrict electricity demand from grid in MWh/year

    # Gas configuration
    enable_supply_gas: bool = True         # Enable gas supply, bool.
    enable_price_cap_gas: bool = False      # Enable gas capacity price, bool.
    price_cap_gas: float = 0.04             # Gas capacity price in €/kWh
    enable_feed_in_gas: bool = False        # Enable natural gas feed-in, bool.
    enable_cap_limit_gas: bool = False      # Restrict gas demand from grid, bool.
    cap_limit_gas: float = 1000000          # Maximum annual energy drawn from the gas grid in MWh/year

    # Biomass configuration
    enable_supply_biomass: bool = False         # Enable biomass supply, bool.
    enable_supply_limit_biomass: bool = False   # Enable limit annual biomass import, bool.
    supply_limit_biomass: float = 1000000       # Maximum available biomass in MWh/year

    # Hydrogen configuration
    enable_supply_hydrogen: bool = False        # Enable hydrogen supply, bool.
    enable_supply_limit_hydrogen: bool = False  # Enable limit annual hydrogen import, bool.
    supply_limit_hydrogen: float = 1000000      # Maximum available Hydrogen in MWh/year

    # Waste configuration
    enable_supply_waste: bool = False           # Enable waste supply, bool.
    enable_supply_limit_waste: bool = False     # Enable limit annual waste import, bool.
    supply_limit_waste: float = 1000000         # Maximum available waste in MWh/year

    #! Additional gas supply limit (duplicate naming in JSON template - adjust if needed)
    supply_limit_gas: float = 1000000       # Maximum available gas in MWh/year
    enable_supply_limit_gas: bool = False   # Enable limit annual gas import, bool.

    # Other options
    peak_dem_met_conv: bool = True  # Meet peak demands without utilizing fluctuating sources (STC, PV, WT), bool.
    co2_el_feed_in: float = 0       #! CO₂ emission credit for electricity feed-in kg/kWh (Move to EcoConfig)
    co2_gas_feed_in: float = 0      #! CO₂ emission credit for gas feed-in kg/kWh (Move to EcoConfig)
    n_clusters: int = 12            # Number of design days.

    # Helper attributes for unit formatting (Remove?)
    unit_placeholder: str = " - "   # used for cases where unit is a placeholder
    unit_dash: str = "-"            # used for cases where unit is a dash

    model_config = SettingsConfigDict(
        extra = 'ignore' # Ignores all other variables in the .env.CONFIG file
    )

class CalendarConfig(BaseSettings):
    """
    CalendarConfig class to manage calendar-related parameters for the district generator.
    This class contains parameters related to holidays and initial days for different years.
    """
    consider_heating_period: bool = True    # Consider heating period in the clustering (True) or calculate whole year (False)
    consider_cooling_period: bool = True    # Consider cooling period in the clustering (True) or calculate whole year (False)
    # If heating period considered:
    heating_period_start: int = 259  # Julian day number of the start of the heating period (default: 15th September)
    heating_period_end: int = 135    # Julian day number of the end of the heating period (default: 15th May)
    # If cooling period considered:
    cooling_period_start: int = 105  # Julian day number of the start of the cooling period (default: 15th April)
    cooling_period_end: int = 273    # Julian day number of the end of the cooling period (default: 1st October)


    model_config = SettingsConfigDict(
        extra = 'ignore' # Ignores all other variables in the .env.CONFIG file
    )

class Scenario(BaseSettings):
    """
    Scenario class to manage the scenario for the district generator and type of parallelization.
    """
    scenario_name: str = 'base_scenario' # default value for scenario name
    # Parallelization of the demand generation of the buildings: 'multiprocessing', 'threading' or 'none'
    # ('none': one building after another in the calling process, e.g. if the application already runs several
    # districts in parallel processes, or for debugging).
    parallelization: str = 'multiprocessing'
    building_max_workers: Annotated[int, Field(ge=1)] = 4  # Max. number of parallel workers for the demand generation of the buildings.
    random_seed: Annotated[Optional[int], Field(ge=0)] = None  # Set an integer (e.g. 42) for repeatable profiles; empty or None leaves randomness enabled.
    design_energy_hub: bool = False # Request energy-hub design without a thermal network.
    # Parallelization of the flats inside one residential building (Users.calcProfiles).
    # 'none' keeps flats sequential; worker counts multiply with the building-level workers.
    flat_parallelization: Literal['none', 'threading', 'multiprocessing'] = 'none'
    flat_max_workers: Annotated[int, Field(ge=1)] = 4  # Max. number of workers for the flat parallelization.
    # Household electricity profiles with the numba-compiled FastElectricityProfile of richardsonpy (about 100x faster).
    # Statistically equivalent, but not bit-identical to the original model; False uses the original richardsonpy model.
    fast_el_profiles: bool = False
    # Names of buildings and profile files: 'scenario' gives <scenario>_<id>_<type> and decentralPV_<name>.csv,
    # 'short' gives <id>_<type> and <name>_generationPV.csv (e.g. 0_SFH_timeseries.csv, 0_SFH_generationPV.csv).
    profile_names: Literal['scenario', 'short'] = 'scenario'
    # Write demand time series and decentral generation profiles gzip-compressed (*.csv.gz, about 7x smaller).
    # Loading accepts both formats.
    compress_profiles: bool = False
    # Write the minutely DHW profile (<name>_timeseries_minutely.csv). Loading works without it, but the DHW design
    # with DHW_DESIGN=minutely needs it; use DHW_DESIGN=envelope if the profile is not saved.
    save_minutely_profiles: bool = True
    # Draw the geometry of residential buildings (floor area per storey) from the gmlId column of the scenario,
    # independent of RANDOM_SEED, so a building keeps its geometry across runs and district variants. Buildings
    # without gmlId use RANDOM_SEED as usual.
    geometry_seed_from_gml_id: bool = False
    # PV on the roof segments of the scenario (columns surfaceAreaSuitableForSolarPV, roofInclination,
    # cardinalDirection): the net areas are covered with whole modules, each segment with its own tilt and azimuth.
    # Buildings without usable segments, and all buildings with False, use the standard PV calculation
    # (f_PV1/f_PV2 or f_PV of the TABULA roof).
    pv_roof_segments: bool = False
    # Logging: if DG_LOG_LEVEL or DG_LOG_FILE is set, the Datahandler calls districtgenerator.setup_logging().
    # Leave both empty (None) to keep the logging setup of your application.
    dg_log_level: Optional[str] = None # Minimum level of the messages: DEBUG, INFO, WARNING or ERROR. INFO if only DG_LOG_FILE is set.
    # Path of the log file; relative paths are relative to the result folder.
    # None: a new file with a time stamp in <result folder>/logs.
    dg_log_file: Optional[str] = None

    @field_validator('random_seed', 'dg_log_level', 'dg_log_file', mode='before')
    @classmethod
    def parse_none(cls, value):
        """Convert '', 'none' or 'null' to None, so that the parameter is not set."""
        if isinstance(value, str) and value.strip().lower() in ('', 'none', 'null'):
            return None
        return value

    @field_validator('dg_log_level')
    @classmethod
    def check_log_level(cls, value):
        """Accept the level names of the logging module in any case."""
        if value is None:
            return None
        value = value.strip().upper()
        if value not in ('DEBUG', 'INFO', 'WARNING', 'ERROR', 'CRITICAL'):
            raise ValueError(f"Unknown log level '{value}'. Options: DEBUG, INFO, WARNING, ERROR, CRITICAL")
        return value

    model_config = SettingsConfigDict(
        extra = 'ignore' # Ignores all other variables in the .env.CONFIG file
    )

class ReportConfig(BaseSettings):
    """
    ReportConfig class to manage the configuration for report generation in the districtgenerator.
    Configuration parameters for the generation of the Quartiersenergieausweis (PDF certificate).
    Change Layout, as well as colors and fonts to match corporate design.
    Colors can be defined as HEX codes or RGB tuples. HEX codes will be automatically converted to RGB tupels. RGB tuples should be in the range 0-255 for each value.
    """

    # Layout
    pagesize: str = "A4" # Alternatives: A3, A4; Layout optimized for A4 Format

    # Language
    language: str = "en" # Language for the report, selected between: "de" (German) and "en" (English).    

    kpi_save_type: str = "xlsx" # File format for saving all KPIs, selected between: "xlsx" and "csv".

    # --- Colors Dictionary ---
    colors: dict = {} 
    colors__primary_color: str | Tuple[float, float, float] = "#368427" # Main color of the Report, Used for Frames and Lines
    colors__secondary_color: str | Tuple[float, float, float] = "#86A91A" # Secondary color of the report e.g. used for bars in graphs
    colors__background: str | Tuple[float, float, float] = "#FFFFFF" # Color for the background of the report and for background in tables
    colors__text: str | Tuple[float, float, float] = "#000000" # Color of the text and titles in report 
    colors__text_light: str | Tuple[float, float, float] = "#3C3C3C" # Color of the text for additional information that is supposed to be less prominent

    # Colors for energy types in graphs
    colors__energy__electricity: str | Tuple[float, float, float] = "#00551F"
    colors__energy__heating: str | Tuple[float, float, float] = "#86A91A"
    colors__energy__dhw: str | Tuple[float, float, float] = "#368427"
    colors__energy__cooling: str | Tuple[float, float, float] = "#7ABAD6"
    colors__energy__ev: str | Tuple[float, float, float] = "#663399"

    # Colors for energy sources and cost categories in graphs
    colors__source__electricity: str | Tuple[float, float, float] = "#00551F" # Grid electricity
    colors__source__gas: str | Tuple[float, float, float] = "#F39C12" # Natural gas
    colors__source__oil: str | Tuple[float, float, float] = "#344EFB" # Heating oil
    colors__source__waste: str | Tuple[float, float, float] = "#8B5A2B" # Waste
    colors__source__biomass: str | Tuple[float, float, float] = "#27AE60" # Biomass
    colors__source__district_heat: str | Tuple[float, float, float] = "#C0392B" # District heating
    colors__source__hydrogen: str | Tuple[float, float, float] = "#2980B9" # Hydrogen
    colors__source__waste_heat: str | Tuple[float, float, float] = "#E67E22" # Waste heat

    # Colors for fixed costs and revenues in financial charts
    colors__source__eh_fixed: str | Tuple[float, float, float] = "#2C3E50" # Central energy hub fixed costs
    colors__source__decentral_fixed: str | Tuple[float, float, float] = "#7F8C8D" # Decentralized fixed costs
    colors__source__revenue_feed_in_el: str | Tuple[float, float, float] = "#F10F84" # Revenue from electricity feed-in

    # Colors for district layout:
    colors__layout__building_connected: str | Tuple[float, float, float] = "#2ECC71" # Color for buildings connected to the heatgrid
    colors__layout__building_not_connected: str | Tuple[float, float, float] = "#95A5A6" # Color for buildings that are not connected to the heatgrid
    colors__layout__eh: str | Tuple[float, float, float] = "#E74C3C" # Color for the energy hub
    colors__layout__pipe: str | Tuple[float, float, float] = "#3498DB" # Color for the pipes in the district layout graph

    # Sizes of the elements in the district layout visualization
    sizes: dict = {}
    sizes__building: float = 7 # Radius of the circles representing buildings
    sizes__eh: float = 10 # Radius of the circle representing the energy hub
    sizes__pipe: float = 5 # Thickness of the lines representing the pipes in the district layout graph
    sizes__label: int = 8 # Font size for labels in the district layout graph
    sizes__legend_text: int = 9 # Font size for text in legends in the district layout graph

    # Options to show or hide elements in the district layout visualization
    layout_options: dict = {}
    layout_options__show_building_labels: bool = True # Whether to show the labels for the buildings and the Energy Hub in the district layout graph, bool
    layout_options__show_pipe_labels: bool = True # Whether to show labels for the pipes in the district layout graph, bool

    # --- Fonts Dictionary ---
    fonts: dict = {}
    fonts__regular: str = 'Helvetica'
    fonts__bold: str = 'Helvetica-Bold'

    #Sizes
    fonts__sizes__title: int = 20
    fonts__sizes__section_title: int = 16
    fonts__sizes__subsection_title: int = 14
    fonts__sizes__highlighted: int = 12
    fonts__sizes__body: int = 12
    fonts__sizes__small: int = 10
    fonts__sizes__table: float = 11.5
    fonts__sizes__axis_values: int = 8
    fonts__sizes__dense: int = 7
    fonts__sizes__page_number: int = 9

    @model_validator(mode='after')
    def process_config(self) -> 'ReportConfig':
        """Translate HEX to RGB and build all nested dictionaries."""
        
        field_names = list(self.__dict__.keys())
        
        # 1. Translate Colors first
        for field_name in field_names:
            if field_name.startswith('colors__'):
                val = getattr(self, field_name)
                
                # Translate color inputs to RGB tuples in the range 0-1
                # Case A: It's a string 
                if isinstance(val, str):
                    val = val.strip()
                    
                    # HEX Code
                    if val.startswith('#'):
                        hex_code = val.lstrip('#')
                        if len(hex_code) == 6:
                            rgb_tuple = tuple(int(hex_code[i:i+2], 16) / 255.0 for i in (0, 2, 4))
                            setattr(self, field_name, rgb_tuple)
                        else:
                            raise ValueError(f"Invalid HEX code '{val}' for field {field_name}")
                    
                    # stringified Tuple like "(54, 132, 39)" or "54, 132, 39"
                    else:
                        clean_val = val.replace('(', '').replace(')', '').replace('[', '').replace(']', '')
                        parts = [float(p.strip()) for p in clean_val.split(',')]
                        if len(parts) == 3:
                            if any(p < 0 or p > 255 for p in parts):
                                raise ValueError(f"RGB values must be between 0 and 255 for field {field_name}. Got: {val}")
                            if any(p > 1.0 for p in parts):
                                rgb_tuple = tuple(p / 255.0 for p in parts)
                            else:
                                rgb_tuple = tuple(parts)
                            setattr(self, field_name, rgb_tuple)
                        else:
                            raise ValueError(f"RGB input must have exactly 3 values. Got: {val}")
                
                # Case B: It's already a Tuple/List
                elif isinstance(val, (tuple, list)):
                    if len(val) == 3:
                        if any(p > 1.0 for p in val):
                            if any(p < 0 or p > 255 for p in val):
                                raise ValueError(f"RGB values must be between 0 and 255 for field {field_name}. Got: {val}")
                            rgb_tuple = tuple(float(p) / 255.0 for p in val)
                            setattr(self, field_name, rgb_tuple)
                        else:
                            setattr(self, field_name, tuple(float(p) for p in val))
                    else:
                        raise ValueError(f"RGB tuple must have exactly 3 values. Got: {val}")

        # 2. Build nested dictionaries (Supports both colors and fonts)
        return build_nested_dicts(self)

    model_config = SettingsConfigDict(
        extra='ignore' # Ignores all other variables in the .env.CONFIG file
    )

class DecentralDeviceConfig(BaseSettings):
    """Configuration for decentralized devices in a district energy system.

    This class defines the default parameters for various decentralized devices such as
    heat pumps (HP), electric heaters (EH), gas boilers (BOI),
    combined heat and power plants (CHP), fuel cells (FC), photovoltaics (PV),
    solar thermal collectors (STC), thermal energy storage (TES),
    battery storage (BAT), and electric vehicles (EV).

    Each device has parameters such as efficiency, lifetime, investment costs,
    and operational characteristics.
    """

    # CC Parameters (Air-to-Water Compression Chiller)
    CC__grade: float = 0.4  # Quality grade. Ratio of the achieved coefficient of performance to the Carnot coefficient of performance.
    CC__life_time: int = 20  # Maximum life time in years.
    CC__inv_base: float = 700.0  # Unsubsidized investment in €/kW.
    CC__cost_om: float = 0.02  # Operation and maintenance costs as a fraction of investment costs in 1/year.
    CC__inv_subsidy_rate: float = 0.0  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    CC: dict = {}

    # HP parameters (Air Source Heat Pump)
    HP__grade: float = 0.4  # Quality grade. Ratio of the achieved coefficient of performance to the Carnot coefficient of performance.
    HP__life_time: int = 20  # Maximum life time in years.
    HP__inv_base: float = 1660.0  # Unsubsidized investment in €/kWth.
    HP__cost_om: float = 0.02  # Operation and maintenance costs as a fraction of investment costs in 1/year.
    HP__inv_subsidy_rate: float = 0.3  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    HP__enable_low_temp_measures: bool = False  # Reduce the design heating curve to 50/40 °C where binding.
    HP__low_temp_measures_inv_fix: float = 226.0  # €/kW_th, additional investment if these measures are applied.
    HP: dict = {}

    # EH parameters (Electric Heater)
    EH__eta_th: float = 1.0  # Thermal efficiency.
    EH__life_time: int = 25  # Maximum life time in years.
    EH__inv_base: float = 620.0  # Unsubsidized investment in €/kW.
    EH__cost_om: float = 0.0096  # Operation and maintenance costs as a fraction of investment costs in 1/year.
    EH__inv_subsidy_rate: float = 0.0  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    EH: dict = {}

    # BOI parameters (Gas Boiler)
    BOI__eta_th: float = 0.99  # Thermal efficiency.
    BOI__life_time: int = 20  # Maximum life time in years.
    BOI__inv_base: float = 527.0  # Unsubsidized investment in €/kW.
    BOI__cost_om: float = 0.031  # Operation and maintenance costs as a fraction of investment costs in 1/year.
    BOI__inv_subsidy_rate: float = 0.0 # Investment subsidy rate as a fraction of investment cost (0 to 1).
    BOI: dict = {}

    # BBOI parameters (Biomass Boiler)
    BBOI__eta_th: float = 0.90  # Thermal efficiency.
    BBOI__life_time: int = 20  # Maximum life time in years.
    BBOI__inv_base: float = 2724.0  # Unsubsidized investment in €/kW
    BBOI__cost_om: float = 0.0095  # Operation and maintenance costs as a fraction of investment costs in 1/year.
    BBOI__inv_subsidy_rate: float = 0.3  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    BBOI: dict = {}

    # OBOI parameters (Oil Boiler)
    OBOI__eta_th: float = 0.92  # Thermal efficiency.
    OBOI__life_time: int = 20  # Maximum life time in years.
    OBOI__inv_base: float = 770.0  # Unsubsidized investment in €/kW.
    OBOI__cost_om: float = 0.036  # Operation and maintenance costs as a fraction of investment costs in 1/year.
    OBOI__inv_subsidy_rate: float = 0.0  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    OBOI: dict = {}

    # H2BOI parameters (Hydrogen Boiler)
    H2BOI__eta_th: float = 0.994  # Thermal efficiency.
    H2BOI__life_time: int = 20  # Maximum life time in years.
    H2BOI__inv_base: float = 597.0  # Unsubsidized investment in €/kW.
    H2BOI__cost_om: float = 0.03  # Operation and maintenance costs as a fraction of investment costs in 1/year.
    H2BOI__inv_subsidy_rate: float = 0.3  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    H2BOI: dict = {}

    # CHP parameters (Combined Heat and Power)
    CHP__eta_th: float = 0.62  # Thermal efficiency.
    CHP__eta_el: float = 0.30  # Electrical efficiency.
    CHP__life_time: int = 15  # Maximum life time in years.
    CHP__inv_base: float = 3338.0  # Unsubsidized investment in €/kW.
    CHP__cost_om: float = 0.05  # Operation and maintenance costs as a fraction of total investment costs (percentage).
    CHP__inv_subsidy_rate: float = 0.0  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    CHP: dict = {}

    # DH parameters (District Heating Connection)
    DH__eta_th: float = 1.0  # Thermal efficiency.
    DH__life_time: int = 30  # Maximum life time in years.
    DH__inv_base: float = 60.93  # (Baukostenzuschuss) Unsubsidized investment in €/kW.
    DH__cap_fee: float = 0.0  # Capacity fee in €/kW/year.
    DH__inv_subsidy_rate: float = 0.3  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    DH: dict = {}

    # FC parameters (Fuel Cell)
    FC__eta_th: float = 0.53  # Thermal efficiency.
    FC__eta_el: float = 0.39  # Electrical efficiency.
    FC__life_time: int = 20  # Maximum life time in years.
    FC__inv_base: float = 2900.0  # Unsubsidized investment in €/kW.
    FC__cost_om: float = 0.03  # Operation and maintenance costs as a fraction of total investment costs (percentage).
    FC__inv_subsidy_rate: float = 0.3  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    FC: dict = {}

    # PV parameters (Photovoltaics)
    PV__area_real: float = 1.6  # Module area in squaremeters.
    PV__eta_el_ref: float = 0.199  # Electrical efficiency under reference conditions.
    PV__t_cell_ref: int = 25  # Reference cell temperature in degree Celsius.
    PV__G_ref: int = 1000  # Reference solar irradiance in Watt per squaremeter.
    PV__t_cell_noct: int = 44  # Cell temperature under normal operating cell temperature (NOCT) conditions in degree Celsius.
    PV__t_air_noct: int = 20  # Ambient air temperature under normal operating cell temperature (NOCT) conditions in degree Celsius.
    PV__G_noct: int = 800  # Irradiance under normal operating cell temperature (NOCT) conditions in Watt per squaremeter.
    PV__gamma: float = 0.003  # Temperature coefficient of power loss in Percent per Kelvin.
    PV__eta_inv: float = 0.96  # Inverter efficiency.
    PV__eta_opt: float = 0.9  # Optical efficiency.
    PV__P_nominal: float = 220.0  # Reference power per squaremeter, used for Battery sizing, in Watt per squaremeter.
    PV__life_time: int = 25  # Maximum life time in years.
    PV__inv_base: int = 250  # Unsubsidized investment in €/m^2.
    PV__cost_om: float = 0.015  # Operation and maintenance costs as a fraction of investment costs in 1/year.
    PV__kappa_inverter: float = 0.02  # Correction factor for inverter losses
    PV__kappa_wiring: float = 0.015  # Correction factor for wiring losses
    PV__kappa_connections: float = 0.005  # Correction factor for all losses in connectors
    PV__kappa_soiling: float = 0.02  # Correction factor for losses due to soiling
    PV__kappa_shading: float = 0.03  # Correction factor for losses due to shading
    PV__kappa_mismatch: float = 0.02  # Correction factor for mismatch losses (production deviations between modules)
    PV__kappa_NPR: float = 0.01  # Correction factor for name plate rating losses (deviation of the power rating from the actual power)
    PV__kappa_av: float = 0.025  # Correction factor for losses to to non-availability of the system (e.g. maintenance, redispatch, etc.)
    PV__kappa_LID: float = 0.015  # Correction factor for mismatch losses (production deviations between modules)
    PV__inv_subsidy_rate: float = 0.0  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    PV: dict = {}

    # STC parameters (Solar Thermal Collector)
    STC__T_flow: int = 50  # Flow temperature in degree Celsius.
    STC__zero_loss: float = 0.786  # Optical efficiency (zero loss collector efficiency).
    STC__first_order: float = 0.003345  # First order loss coefficient (linear thermal losses) in Watt per squaremeter per Kelvin.
    STC__second_order: float = 0.0000142  # Second order loss coefficient (quadratic thermal losses) in Watt per squaremeter per Kelvin square.
    STC__life_time: int = 20  # Maximum life time in years.
    STC__inv_base: int = 600  # Unsubsidized investment in €/m^2.
    STC__cost_om: float = 0.05  # Operation and maintenance costs as a fraction of total investment costs (percentage).
    STC__inv_subsidy_rate: float = 0.3  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    STC: dict = {}

    # TES parameters (Thermal Energy Storage)
    TES__soc_min: float = 0.0  # Minimum state of charge.
    TES__soc_max: float = 1.0  # Maximum state of charge.
    TES__eta_standby: float = 0.998  # Standby hourly efficiency (accounts for self-discharge).
    TES__eta_ch: float = 1.0  # Charging and discharging efficiency.
    TES__coeff_ch: float = 10000.0  # Charging and discharging coefficient in Watt per Watthour.
    TES__init: float = 0.5  # Initial state of charge.
    TES__T_diff_max: int = 35  # Maximum temperature difference in degree Celsius.
    TES__life_time: int = 20  # Maximum life time in years.
    TES__inv_base: float = 11.0  # Unsubsidized investment in €/liter.
    TES__cost_om: float = 0.013  # Operation and maintenance costs as a fraction of investment costs in 1/year.
    TES__inv_subsidy_rate: float = 0.0  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    TES: dict = {}

    # BAT parameters (Battery Storage)
    BAT__soc_min: float = 0.1  # Minimum state of charge.
    BAT__soc_max: float = 0.95  # Maximum state of charge.
    BAT__eta_standby: float = 0.9999  # Standby hourly efficiency (accounts for self-discharge).
    BAT__eta_ch: float = 0.97  # Charging and discharging efficiency.
    BAT__coeff_ch: float = 0.8  # Charging and discharging coefficient in Watt per Watthour.
    BAT__init: float = 0.5  # Initial state of charge.
    BAT__life_time: int = 15  # Maximum life time in years.
    BAT__inv_base: float = 850.0  # Unsubsidized investment in €/kWh.
    BAT__cost_om: float = 0.05  # Operation and maintenance costs as a fraction of total investment costs (percentage).
    BAT__inv_subsidy_rate: float = 0.0  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    BAT: dict = {}

    # EV parameters (Electric Vehicle)
    EV__soc_min: float = 0.05  # Minimum state of charge.
    EV__soc_max: float = 0.95  # Maximum state of charge.
    EV__eta_standby: float = 1.0  # Standby hourly efficiency (accounts for self-discharge).
    EV__eta_ch: float = 0.97  # Charging and discharging efficiency.
    EV__coeff_ch: float = 0.15  # Charging and discharging coefficient in Watt per Watthour.
    EV__init: float = 0.9  # Initial state of charge.
    EV__life_time: int = 20  # Maximum life time in years.
    EV__inv_base: float = 0.0  # Unsubsidized investment in €/kWh.
    EV__cost_om: float = 0.0  # Operation and maintenance costs as a fraction of total investment costs (percentage).
    EV__inv_subsidy_rate: float = 0.0  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    EV: dict = {}

    # EH_DHW parameters (instantaneous Electric Heating for Domestic Water) #TODO: Change for plausible values
    EH_DHW__eta_th: float = 1.0  # Thermal efficiency.
    EH_DHW__life_time: int = 25  # Maximum life time in years.
    EH_DHW__inv_base: float = 40.0  # Unsubsidized investment in €/kW.
    EH_DHW__cost_om: float = 0.0096  # Operation and maintenance costs as a fraction of investment costs in 1/year.
    EH_DHW__inv_subsidy_rate: float = 0.0  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    EH_DHW: dict = {}

    # TES_DHW parameters (DHW Thermal Energy Storage) #TODO: Change for plausible values
    TES_DHW__soc_min: float = 0.0  # Minimum state of charge.
    TES_DHW__soc_max: float = 1.0  # Maximum state of charge.
    TES_DHW__eta_standby: float = 0.998  # Standby hourly efficiency (accounts for self-discharge).
    TES_DHW__eta_ch: float = 1.0  # Charging and discharging efficiency.cap_limit_el
    TES_DHW__coeff_ch: float = 10000.0  # Charging and discharging coefficient in Watt per Watthour.
    TES_DHW__init: float = 0.5  # Initial state of charge.
    TES_DHW__T_diff_max: int = 35  # Maximum temperature difference in degree Celsius.
    TES_DHW__T_DHW_needed: int = 50 # Needed DHW temperature in °C.
    TES_DHW__life_time: int = 20  # Maximum life time in years.
    TES_DHW__inv_base: float = 11.0  # Unsubsidized investment in €/liter.
    TES_DHW__cost_om: float = 0.013  # Operation and maintenance costs as a fraction of investment costs in 1/year.
    TES_DHW__inv_subsidy_rate: float = 0.0  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    TES_DHW: dict = {}

    @model_validator(mode='after')
    def build_device_dicts(self) -> 'DecentralDeviceConfig':
        """Build all device dictionaries from individual parameters, including inv_var."""
        return build_nested_dicts(self, compute_inv_var=True)


    model_config = SettingsConfigDict(
        env_prefix="D_",  # Prefix for environment variables
        extra="ignore"
    )

class CentralDeviceConfig(BaseSettings):
    """Configuration for central devices in a district energy system.

    This class defines the default parameters for various central devices such as
    photovoltaic systems (PV), wind turbines (WT), water turbines (WAT),
    solar thermal collectors (STC), combined heat and power systems (CHP),
    boilers (BOI), heat pumps (HP), electric boilers (EB), chillers (CC),
    and various storage systems like TES, BAT, and GS.

    Each device has parameters such as feasibility, efficiency, lifetime, investment costs,
    and operational characteristics.
    """

    # PV parameters (Photovoltaic System)
    PV__feasible: bool = False  # Should this be considered for the central optimization.
    PV__eta: float = 0.199  # Electrical efficiency between 0 and 1.
    PV__beta: float = 35.0  # Tilt angle of the solar collectors in degrees.
    PV__gamma: float = 0  # Azimuth angle (orientation) of the collectors in degrees (0=South, -90=East, 90=West).
    PV__life_time: int = 25  # Maximum life time in years.
    PV__inv_base: float = 1000  # Unsubsidized investment in €/kW.
    PV__cost_om: float = 0.02  # Cost of operation and maintenance as a percentage of investment.
    PV__max_area: float = 10000  # Maximum installation area in square meters.
    PV__min_area: float = 0  # Minimum installation area in square meters.
    PV__G_stc: float = 1  # Global horizontal irradiance under STC in kW/m^2.
    PV__inv_subsidy_rate: float = 0.0  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    PV: dict = {}

    # WT parameters (Wind Turbine)
    WT__feasible: bool = False  # Should this be considered for the central optimization.
    WT__inv_base: float = 1500  # Unsubsidized investment in €/kW.
    WT__life_time: int = 20  # Maximum life time in years.
    WT__cost_om: float = 0.015  # Cost of operation and maintenance as a percentage of investment.
    WT__min_cap: float = 0  # Minimum capacity in kW.
    WT__max_cap: float = 3000  # Maximum capacity in kW.
    WT__h_coeff: float = 0.2  # Hellmann exponent for wind speed correction.
    WT__hub_h: float = 100  # Hub height of the wind turbine in meters.
    WT__ref_h: float = 10  # Reference height for wind speed data in meters.
    WT__norm_power: float = 0.85  # Normalized power output.
    WT__inv_subsidy_rate: float = 0.0  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    WT: dict = {}

    # WAT parameters (Water Turbine)
    WAT__feasible: bool = False  # Should this be considered for the central optimization.
    WAT__inv_base: float = 2000  # Unsubsidized investment in €/kW.
    WAT__life_time: int = 30  # Maximum life time in years.
    WAT__cost_om: float = 0.01  # Cost of operation and maintenance as a percentage of investment.
    WAT__min_cap: float = 0  # Minimum capacity in kW.
    WAT__max_cap: float = 2000  # Maximum capacity in kW.
    WAT__potential: float = 50000  # Maximum available potential in kW.
    WAT__inv_subsidy_rate: float = 0.0  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    WAT: dict = {}

    # STC parameters (Solar Thermal Collector)
    STC__feasible: bool = False  # Should this be considered for the central optimization.
    STC__eta: float = 0.7  # Thermal efficiency between 0 and 1.
    STC__beta: float = 35.0  # Tilt angle of the solar collectors in degrees.
    STC__gamma: float = 0  # Azimuth angle (orientation) of the collectors in degrees (0=South, -90=East, 90=West).
    STC__inv_base: float = 350  # Unsubsidized investment in €/kW.
    STC__life_time: int = 20  # Maximum life time in years.
    STC__cost_om: float = 0.02  # Cost of operation and maintenance as a percentage of investment.
    STC__max_area: float = 5000  # Maximum installation area in square meters.
    STC__min_area: float = 0  # Minimum installation area in square meters.
    STC__g_stc: float = 1  # Global horizontal irradiance under STC in kW/m^2.
    STC__inv_subsidy_rate: float = 0.4  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    STC: dict = {}

    # CHP parameters (Combined Heat and Power)
    CHP__feasible: bool = False  # Should this be considered for the central optimization.
    CHP__inv_base: float = 983  # Unsubsidized investment in €/kW.
    CHP__eta_el: float = 0.4  # Electrical efficiency between 0 and 1.
    CHP__eta_th: float = 0.5  # Thermal efficiency between 0 and 1.
    CHP__life_time: int = 20  # Maximum life time in years.
    CHP__cost_om: float = 0.03  # Cost of operation and maintenance as a percentage of investment.
    CHP__min_cap: float = 0  # Minimum capacity in kW.
    CHP__max_cap: float = 10000  # Maximum capacity in kW.
    CHP__inv_subsidy_rate: float = 0.0  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    CHP: dict = {}

    # BOI parameters (Boiler)
    BOI__feasible: bool = False  # Should this be considered for the central optimization.
    BOI__inv_base: float = 138  # Unsubsidized investment in €/kW.
    BOI__eta_th: float = 0.99  # Thermal efficiency between 0 and 1.
    BOI__life_time: int = 25  # Maximum life time in years.
    BOI__cost_om: float = 0.014  # Cost of operation and maintenance as a percentage of investment.
    BOI__min_cap: float = 0  # Minimum capacity in kW.
    BOI__max_cap: float = 5000  # Maximum capacity in kW.
    BOI__inv_subsidy_rate: float = 0.0  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    BOI: dict = {}

    # GHP parameters (Gas Heat Pump)
    GHP__feasible: bool = False  # Should this be considered for the central optimization.
    GHP__inv_base: float = 1000  # Unsubsidized investment in €/kW.
    GHP__COP: float = 3.5  # Coefficient of Performance (COP).
    GHP__life_time: int = 20  # Maximum life time in years.
    GHP__cost_om: float = 0.02  # Cost of operation and maintenance as a percentage of investment.
    GHP__min_cap: float = 0  # Minimum capacity in kW.
    GHP__max_cap: float = 500  # Maximum capacity in kW.
    GHP__inv_subsidy_rate: float = 0.0  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    GHP: dict = {}

    # HP parameters (Heat Pump)
    HP__feasible: bool = True  # Is an Heat Pump feasible?
    HP__CCOP_feasible: bool = True  # Should it be modeled with a constant COP?
    HP__ASHP_carnot_feasible: bool = False  # Should this be modeled as an Air Source Heat Pump with Carnot efficiency?
    HP__ASHP_model_feasible: bool = False  # COP model for ammonia large scale heat pumps based on DOI: 10.18462/iir.gl.2018.1386
    HP__CSV_feasible: bool = False  # Should this be modeled with a CSV file for the COP?
    HP__inv_base: float = 1110  # Unsubsidized investment in €/kW.
    HP__life_time: int = 20  # Maximum life time in years.
    HP__cost_om: float = 0.033  # Cost of operation and maintenance as a percentage of investment.
    HP__min_cap: float = 0  # Minimum capacity in kW.
    HP__max_cap: float = 500  # Maximum capacity in kW.
    HP__ASHP_carnot_eff: float = 0.4  # Carnot efficiency of the Air Source Heat Pump between 0 and 1.
    HP__ASHP_supply_temp: float = 60  # Supply temperature of the Air Source Heat Pump in Celsius.
    HP__COP_const: float = 4  # Constant Coefficient of Performance (COP).
    HP__inv_subsidy_rate: float = 0.4  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    HP: dict = {}

    # GroundHP parameters (Ground Source Heat Pump)
    GroundHP__feasible: bool = True  # Should this be considered for the central optimization.
    GroundHP__life_time: int = 20  # Maximum life time in years.
    GroundHP__inv_base: float = 1260  # Unsubsidized investment in €/kWth.
    GroundHP__cost_om: float = 0.025  # Cost of operation and maintenance as a percentage of investment.
    GroundHP__min_cap: float = 0  # Minimum capacity in kWth.
    GroundHP__max_cap: float = 500  # Maximum capacity in kWth.
    GroundHP__inv_subsidy_rate: float = 0.4  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    GroundHP: dict = {}

    # EB parameters (Electric Boiler)
    EB__feasible: bool = True  # Should this be considered for the central optimization.
    EB__inv_base: float = 154  # Unsubsidized investment in €/kW.
    EB__eta_th: float = 0.99  # Thermal efficiency between 0 and 1.
    EB__life_time: int = 25  # Maximum life time in years.
    EB__cost_om: float = 0.01  # Cost of operation and maintenance as a percentage of investment.
    EB__min_cap: float = 0  # Minimum capacity in kW.
    EB__max_cap: float = 10000  # Maximum capacity in kW.
    EB__inv_subsidy_rate: float = 0.0  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    EB: dict = {}

    # CC parameters (Chiller)
    CC__feasible: bool = True  # CC using a constant COP.
    CC__CCOP_feasible: bool = True  # Should it be modeled with a constant COP?
    CC__ASCC_model_feasible: bool = False  # COP model for ammonia large scale heat pumps based on DOI: 10.18462/iir.gl.2018.1386
    CC__inv_base: float = 700  # Unsubsidized investment in €/kW.
    CC__COP: float = 3.5  # Coefficient of Performance (COP).
    CC__life_time: int = 20  # Maximum life time in years.
    CC__cost_om: float = 0.02  # Cost of operation and maintenance as a percentage of investment.
    CC__min_cap: float = 0  # Minimum capacity in kW.
    CC__max_cap: float = 100000  # Maximum capacity in kW.
    CC__inv_subsidy_rate: float = 0.0  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    CC: dict = {}

    # AC parameters (Absorption Chiller)
    AC__feasible: bool = False  # Should this be considered for the central optimization.
    AC__inv_base: float = 1000  # Unsubsidized investment in €/kW.
    AC__eta_th: float = 0.75  # Thermal efficiency between 0 and 1.
    AC__life_time: int = 20  # Maximum life time in years.
    AC__cost_om: float = 0.02  # Cost of operation and maintenance as a percentage of investment.
    AC__min_cap: float = 0  # Minimum capacity in kW.
    AC__max_cap: float = 500  # Maximum capacity in kW.
    AC__inv_subsidy_rate: float = 0.0  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    AC: dict = {}

    # BCHP parameters (Biomass Combined Heat and Power)
    BCHP__feasible: bool = False  # Should this be considered for the central optimization.
    BCHP__inv_base: float = 1140  # Unsubsidized investment in €/kW.
    BCHP__eta_el: float = 0.35  # Electrical efficiency between 0 and 1.
    BCHP__eta_th: float = 0.55  # Thermal efficiency between 0 and 1.
    BCHP__life_time: int = 20  # Maximum life time in years.
    BCHP__cost_om: float = 0.03  # Cost of operation and maintenance as a percentage of investment.
    BCHP__min_cap: float = 0  # Minimum capacity in kW.
    BCHP__max_cap: float = 1000  # Maximum capacity in kW.
    BCHP__inv_subsidy_rate: float = 0.4  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    BCHP: dict = {}

    # BBOI parameters (Biomass Boiler)
    BBOI__feasible: bool = False  # Should this be considered for the central optimization.
    BBOI__inv_base: float = 1180  # Unsubsidized investment in €/kW.
    BBOI__eta_th: float = 0.85  # Thermal efficiency between 0 and 1.
    BBOI__life_time: int = 20  # Maximum life time in years.
    BBOI__cost_om: float = 0.02  # Cost of operation and maintenance as a percentage of investment.
    BBOI__min_cap: float = 0  # Minimum capacity in kW.
    BBOI__max_cap: float = 500  # Maximum capacity in kW.
    BBOI__inv_subsidy_rate: float = 0.4  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    BBOI: dict = {}

    # WCHP parameters (Waste Combined Heat and Power)
    WCHP__feasible: bool = False  # Should this be considered for the central optimization.
    WCHP__inv_base: float = 2000  # Unsubsidized investment in €/kW.
    WCHP__eta_el: float = 0.3  # Electrical efficiency between 0 and 1.
    WCHP__eta_th: float = 0.6  # Thermal efficiency between 0 and 1.
    WCHP__life_time: int = 20  # Maximum life time in years.
    WCHP__cost_om: float = 0.03  # Cost of operation and maintenance as a percentage of investment.
    WCHP__min_cap: float = 0  # Minimum capacity in kW.
    WCHP__max_cap: float = 1000  # Maximum capacity in kW.
    WCHP__inv_subsidy_rate: float = 0.0  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    WCHP: dict = {}

    # WBOI parameters (Waste Boiler)
    WBOI__feasible: bool = False  # Should this be considered for the central optimization.
    WBOI__inv_base: float = 3087  # Unsubsidized investment in €/kW.
    WBOI__eta_th: float = 0.8  # Thermal efficiency between 0 and 1.
    WBOI__life_time: int = 20  # Maximum life time in years.
    WBOI__cost_om: float = 0.02  # Cost of operation and maintenance as a percentage of investment.
    WBOI__min_cap: float = 0  # Minimum capacity in kW.
    WBOI__max_cap: float = 500  # Maximum capacity in kW.
    WBOI__inv_subsidy_rate: float = 0.0  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    WBOI: dict = {}

    # ELYZ parameters (Electrolyzer)
    ELYZ__feasible: bool = False  # Should this be considered for the central optimization.
    ELYZ__inv_base: float = 1500  # Unsubsidized investment in €/kW.
    ELYZ__eta_el: float = 0.7  # Electrical efficiency between 0 and 1.
    ELYZ__life_time: int = 20  # Maximum life time in years.
    ELYZ__cost_om: float = 0.03  # Cost of operation and maintenance as a percentage of investment.
    ELYZ__min_cap: float = 0  # Minimum capacity in kW.
    ELYZ__max_cap: float = 1000  # Maximum capacity in kW.
    ELYZ__inv_subsidy_rate: float = 0.0  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    ELYZ: dict = {}

    # FC parameters (Fuel Cell)
    FC__feasible: bool = False  # Should this be considered for the central optimization.
    FC__inv_base: float = 1800  # Unsubsidized investment in €/kW.
    FC__eta_el: float = 0.5  # Electrical efficiency between 0 and 1.
    FC__eta_th: float = 0.4  # Thermal efficiency between 0 and 1.
    FC__life_time: int = 20  # Maximum life time in years.
    FC__cost_om: float = 0.03  # Cost of operation and maintenance as a percentage of investment.
    FC__min_cap: float = 0  # Minimum capacity in kW.
    FC__max_cap: float = 1000  # Maximum capacity in kW.
    FC__enable_heat_diss: bool = True  # Enable/disable heat dissipation for the fuel cell.
    FC__inv_subsidy_rate: float = 0.0  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    FC: dict = {}

    # H2S parameters (Hydrogen Storage)
    H2S__feasible: bool = False  # Should this be considered for the central optimization.
    H2S__inv_base: float = 1200  # Unsubsidized investment in €/kWh.
    H2S__sto_loss: float = 0.0  # Storage loss as a fraction.
    H2S__life_time: int = 20  # Maximum life time in years.
    H2S__cost_om: float = 0.02  # Cost of operation and maintenance as a percentage of investment.
    H2S__min_cap: float = 0  # Minimum capacity in kWh.
    H2S__max_cap: float = 5000  # Maximum capacity in kWh.
    H2S__inv_subsidy_rate: float = 0.0  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    H2S: dict = {}

    # SAB parameters (Sabatier Reactor)
    SAB__feasible: bool = False  # Should this be considered for the central optimization.
    SAB__inv_base: float = 2000  # Unsubsidized investment in €/kW.
    SAB__eta: float = 0.6  # Round-trip efficiency between 0 and 1.
    SAB__life_time: int = 20  # Maximum life time in years.
    SAB__cost_om: float = 0.03  # Cost of operation and maintenance as a percentage of investment.
    SAB__min_cap: float = 0  # Minimum capacity in kW.
    SAB__max_cap: float = 1000  # Maximum capacity in kW.
    SAB__inv_subsidy_rate: float = 0.0  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    SAB: dict = {}

    # TES parameters (Thermal Energy Storage)
    TES__feasible: bool = True  # Should this be considered for the central optimization.
    TES__inv_base: float = 640  # Unsubsidized investment in €/m^3.
    TES__sto_loss: float = 0.01  # Storage loss per hour as a fraction.
    TES__life_time: int = 20  # Maximum life time in years.
    TES__cost_om: float = 0.013  # Cost of operation and maintenance as a percentage of investment.
    TES__min_vol: float = 0  # Minimum storage volume in cubic meters.
    TES__max_vol: float = 5000  # Maximum storage volume in cubic meters.
    TES__delta_T: float = 30  # Temperature difference between charged and discharged state in Celsius.
    TES__soc_init: float = 0.5  # Initial state of charge between 0 and 1.
    TES__inv_subsidy_rate: float = 0.0  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    TES: dict = {}

    # CTES parameters (Cold Thermal Energy Storage)
    CTES__feasible: bool = False  # Should this be considered for the central optimization.
    CTES__inv_base: float = 1300  # Unsubsidized investment in €/m^3.
    CTES__sto_loss: float = 0.01  # Storage loss per hour as a fraction.
    CTES__life_time: int = 20  # Maximum life time in years.
    CTES__cost_om: float = 0.01  # Cost of operation and maintenance as a percentage of investment.
    CTES__min_vol: float = 0  # Minimum storage volume in cubic meters.
    CTES__max_vol: float = 5000  # Maximum storage volume in cubic meters.
    CTES__delta_T: float = 30  # Temperature difference between charged and discharged state in Celsius.
    CTES__inv_subsidy_rate: float = 0.0  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    CTES: dict = {}

    # BAT parameters (Battery Storage)
    BAT__feasible: bool = False  # Should this be considered for the central optimization.
    BAT__inv_base: float = 200  # Unsubsidized investment in €/kWh.
    BAT__life_time: int = 15  # Maximum life time in years.
    BAT__cost_om: float = 0.02  # Cost of operation and maintenance as a percentage of investment.
    BAT__min_cap: float = 0  # Minimum capacity in kWh.
    BAT__max_cap: float = 200  # Maximum capacity in kWh.
    BAT__sto_loss: float = 0.0  # Storage loss as a fraction.
    BAT__soc_init: float = 0.5  # Initial state of charge between 0 and 1.
    BAT__inv_subsidy_rate: float = 0.0  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    BAT: dict = {}

    # GS parameters (Gas Storage)
    GS__feasible: bool = False  # Should this be considered for the central optimization.
    GS__inv_base: float = 150  # Unsubsidized investment in €/kWh.
    GS__life_time: int = 20  # Maximum life time in years.
    GS__cost_om: float = 0.01  # Cost of operation and maintenance as a percentage of investment.
    GS__min_cap: float = 0  # Minimum capacity in kWh.
    GS__max_cap: float = 10000  # Maximum capacity in kWh.
    GS__sto_loss: float = 0.0  # Storage loss as a fraction.
    GS__soc_init: float = 0.5  # Initial state of charge between 0 and 1.
    GS__inv_subsidy_rate: float = 0.0  # Investment subsidy rate as a fraction of investment cost (0 to 1).
    GS: dict = {}

    @model_validator(mode='after')
    def build_device_dicts(self) -> 'CentralDeviceConfig':
        """Build all device dictionaries from individual parameters, including inv_var."""
        return build_nested_dicts(self, compute_inv_var=True)
    
    @model_validator(mode='after')
    def validate_hp_cc_configuration(self) -> 'CentralDeviceConfig':
        """Validate HP model selection after dictionaries are built."""
        hp_dict = getattr(self, 'HP', {})
        cc_dict = getattr(self, 'CC', {})
        
        if not hp_dict:
            raise ValueError("HP configuration is missing. Ensure that the HP dictionary is built correctly.")
        if not cc_dict:
            raise ValueError("CC configuration is missing. Ensure that the CC dictionary is built correctly.")
        
        hp_flags = [
            hp_dict.get('CCOP_feasible', False),
            hp_dict.get('ASHP_carnot_feasible', False),
            hp_dict.get('ASHP_model_feasible', False),
            hp_dict.get('CSV_feasible', False)
        ]
        cc_flags = [
            cc_dict.get('CCOP_feasible', False),
            cc_dict.get('ASCC_model_feasible', False)
        ]
        
        active_count_hp = sum(hp_flags)
        active_count_cc = sum(cc_flags)

        if hp_dict['feasible'] and active_count_hp > 1:
            raise ValueError("Only one HP model configuration can be True.")
            
        if hp_dict['feasible'] and active_count_hp == 0:
            raise ValueError("If HP is feasible, at least one HP model configuration must be True.")
        
        if cc_dict['feasible'] and active_count_cc > 1:
            raise ValueError("Only one CC model configuration can be True.")
        
        if cc_dict['feasible'] and active_count_cc == 0:
            raise ValueError("If CC is feasible, at least one CC model configuration must be True.")
            
        return self

    model_config = SettingsConfigDict(
        env_prefix="C_",
        extra="ignore"
    )

### Global Config Classes ###

class GlobalConfig(BaseModel):
    """
    GlobalConfig class to manage all configurations for the district generator.
    It aggregates all individual configuration classes and is created by :func:`load_global_config`.
    Parameters set in an environment file override the defaults of the config classes.

    Attributes
    ----------
    location : LocationConfig
        Configuration parameters related to the location of the buildings.
    time : TimeConfig
        Configuration parameters related to time settings, such as time resolution and cluster length.
    design_building : DesignBuildingConfig
        Configuration parameters for design aspects of buildings in the district.
    eco : EcoConfig
        Economic parameters, including prices and CO2 emissions for various energy sources.
    physics : PhysicsConfig
        Physical constants and parameters used in the districtgenerator.
    pyomo : PyomoConfig
        Configuration parameters for the Pyomo optimization solver.
    heatgrid : HeatGridConfig
        Configuration parameters for the heat grid, including temperatures and heat transfer.
    ehdo : EHDOConfig
        Configuration parameters for the EHDO (Energy Hub Design Optimization) model.
    decentral : DecentralDeviceConfig
        Configuration parameters for decentralized devices in the district.
    central : CentralDeviceConfig
        Configuration parameters for central devices in the district.
    calendar : CalendarConfig
        Configuration parameters for calendar settings, such as holidays and initial days.
    scenario : Scenario
        The name of the scenario being configured, used for identification and output purposes.
        And type of parallelization for generating profiles
    report : ReportConfig
        Configuration parameters for reporting and output generation, including formats and paths.

    """
    scenario: 'Scenario'
    location: 'LocationConfig'
    time: 'TimeConfig'
    calendar: 'CalendarConfig'
    design_building: 'DesignBuildingConfig'
    physics: 'PhysicsConfig'
    pyomo: 'PyomoConfig'
    heatgrid: 'HeatGridConfig'
    ehdo: 'EHDOConfig'
    eco: 'EcoConfig'
    decentral: 'DecentralDeviceConfig'
    central: 'CentralDeviceConfig'
    report: 'ReportConfig'

def resolve_config_file(env_file: Optional[str] = None, config_dirs: Optional[list] = None) -> Optional[str]:
    """
    Return the path of a configuration file, see :func:`load_global_config`.

    Returns None if no ``env_file`` is given. Raises FileNotFoundError if the file does not exist.
    """
    if env_file is None:
        return None
    env_file = os.fspath(env_file)
    if os.path.isabs(env_file):
        # Absolute paths are used as given
        candidates = [env_file]
    else:
        # Relative paths are searched in the config folders, the first match wins
        search_dirs = [os.fspath(d) for d in (config_dirs or [CONFIGS_DIR])]
        candidates = [os.path.join(d, env_file) for d in search_dirs]
    env_file_path = next((c for c in candidates if os.path.isfile(c)), None)
    if env_file_path is None:
        looked_for = "\n".join(f"  - {c}" for c in candidates)
        raise FileNotFoundError(
            f"Configuration file '{env_file}' not found. Looked for:\n{looked_for}\n"
            f"Pass an absolute path or put the file into one of these config folders."
        )
    return env_file_path


def load_global_config(env_file: Optional[str] = None,
                       config_dirs: Optional[list] = None) -> GlobalConfig:
    """
    Load the global configuration.

    Without an environment file, the defaults defined in the config classes of this module are used.
    With an environment file, every parameter set in it overrides the corresponding default.
    Environment variables of the process (e.g. RANDOM_SEED=42) override both.
    See data/inputs/configs/.env.CONFIG.EXAMPLE for all parameters that can be set.

    Parameters
    ----------
    env_file : Optional[str]
        Name of an environment file (e.g. ".env.CONFIG.FREIBURG") or an absolute path
        (e.g. "c:/path/to/.env.CONFIG.MYPROJECT"). If None, only the defaults are used.
    config_dirs : Optional[list]
        Folders in which a relative ``env_file`` is searched, in this order. The first match is used.
        Defaults to ``[CONFIGS_DIR]`` (``data/inputs/configs``). The Datahandler puts the ``configs`` folder
        of the project in front when ``project_path`` is given.

    Returns
    -------
    GlobalConfig
        An instance of GlobalConfig containing all configurations.

    Raises
    ------
    FileNotFoundError
        If env_file is given but the file does not exist.
    """
    env_file_path = resolve_config_file(env_file, config_dirs)
    logger.info(f"Using config: {env_file_path or 'defaults from defaults.py'}")

    return GlobalConfig(
        location=LocationConfig(_env_file=env_file_path),
        time=TimeConfig(_env_file=env_file_path),
        design_building=DesignBuildingConfig(_env_file=env_file_path),
        eco=EcoConfig(_env_file=env_file_path),
        physics=PhysicsConfig(_env_file=env_file_path),
        pyomo=PyomoConfig(_env_file=env_file_path),
        heatgrid=HeatGridConfig(_env_file=env_file_path),
        ehdo=EHDOConfig(_env_file=env_file_path),
        decentral=DecentralDeviceConfig(_env_file=env_file_path),
        central=CentralDeviceConfig(_env_file=env_file_path),
        calendar=CalendarConfig(_env_file=env_file_path),
        scenario=Scenario(_env_file=env_file_path),
        report=ReportConfig(_env_file=env_file_path)
    )
