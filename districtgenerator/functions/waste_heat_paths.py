"""Default repository paths for the local waste-heat inputs and library."""

from pathlib import Path


WASTE_HEAT_DATA = Path(__file__).resolve().parents[1] / "data" / "waste_heat"
WASTE_HEAT_INPUTS = WASTE_HEAT_DATA / "inputs"

DEFAULT_PFA_EXPORT = WASTE_HEAT_INPUTS / "pfa_2025-10-06.xlsx"
DEFAULT_PROFILE_GROUPS = WASTE_HEAT_INPUTS / "pfa_profile_groups.xlsx"
DEFAULT_DWD_GRID = WASTE_HEAT_INPUTS / "dwd_airtemp_mean_1991_2020.asc.gz"
DEFAULT_PLZ_COORDINATES = WASTE_HEAT_INPUTS / "plz_geocoord.xlsx"
DEFAULT_IAT_WORKBOOK = WASTE_HEAT_INPUTS / "iat_2025-08-07.xlsx"
DEFAULT_WZ_CATALOG = WASTE_HEAT_INPUTS / "wz_2025_gliederung.zip"

DEFAULT_PROFILE_LIBRARY = WASTE_HEAT_DATA / "pfa_profile_library.json"
