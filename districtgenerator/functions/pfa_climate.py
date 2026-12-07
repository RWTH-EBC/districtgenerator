"""Match PfA postcodes to the DWD Climate Data Center annual mean (1991-2020).

The 1 km grid is sampled at postcode coordinates in waste_heat/inputs. The
weather value is a model input, not a measured process temperature.
"""

import gzip
from pathlib import Path

import numpy as np
import pandas as pd
from pyproj import Transformer

from .pfa_sites import SITE_ID
from .waste_heat_paths import DEFAULT_PLZ_COORDINATES


DWD_GRID_URL = (
    "https://opendata.dwd.de/climate_environment/CDC/grids_germany/multi_annual/air_temperature_mean/"
    "grids_germany_multi_annual_air_temp_mean_1991_2020_17.asc.gz"
)


def _postcode(values):
    text = values.astype("string").str.strip().str.replace(r"\.0$", "", regex=True)
    return text.where(text.str.fullmatch(r"\d{4,5}")).str.zfill(5)


def _postcode_temperatures(dwd_grid, plz_coordinates):
    dwd_grid = Path(dwd_grid)
    opener = gzip.open if dwd_grid.suffix.lower() == ".gz" else open
    with opener(dwd_grid, "rt", encoding="ascii") as grid:
        header = {key.lower(): float(value) for key, value in (grid.readline().split() for _ in range(6))}
        values = np.loadtxt(grid)
    expected = (header["nrows"], header["ncols"])
    size = header["cellsize"]
    if values.shape != expected or size != 1000:
        raise ValueError("Expected the DWD 1 km ASCII temperature grid.")
    x0 = header["xllcorner"] if "xllcorner" in header else header["xllcenter"] - size / 2
    y0 = header["yllcorner"] if "yllcorner" in header else header["yllcenter"] - size / 2

    coords = pd.read_excel(plz_coordinates, dtype={"Unnamed: 0": str})
    plz = _postcode(coords["Unnamed: 0"])
    if plz.dropna().duplicated().any():
        raise ValueError("Postcode coordinates must be unique.")
    x, y = Transformer.from_crs(4326, 31467, always_xy=True).transform(
        coords["lng"].to_numpy(), coords["lat"].to_numpy()
    )
    col = np.floor((x - x0) / size)
    row = values.shape[0] - 1 - np.floor((y - y0) / size)
    inside = (col >= 0) & (row >= 0) & (col < values.shape[1]) & (row < values.shape[0])
    sampled = np.full(len(coords), np.nan)
    sampled[inside] = values[row[inside].astype(int), col[inside].astype(int)]
    sampled[sampled == header["nodata_value"]] = np.nan
    return pd.Series(sampled / 10, index=plz).dropna()  # The DWD grid stores tenths of a degree.


def source_annual_air_mean(potentials, dwd_grid, *, plz_coordinates=DEFAULT_PLZ_COORDINATES):
    """Return a fixed annual mean per PfA site, approximated at its postcode centroid."""
    temperatures = _postcode_temperatures(dwd_grid, plz_coordinates)
    postcode = _postcode(potentials["PLZ"])
    if SITE_ID in potentials:
        groups = postcode.groupby(potentials[SITE_ID])
        unique_at_site = groups.transform("first").where(groups.transform("nunique").eq(1))
        postcode = unique_at_site.where(potentials[SITE_ID].notna(), postcode)
    return postcode.map(temperatures).astype(float)
