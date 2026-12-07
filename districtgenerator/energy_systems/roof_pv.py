"""
PV on the roof segments of the scenario (compas, aix-heat-dev), switched on with PV_ROOF_SEGMENTS.

The segment areas of the scenario (``surfaceAreaSuitableForSolarPV``) are net module areas, so PV covers them
completely: each segment gets as many whole modules as fit on it, with its own tilt and azimuth. Flat roofs
(tilt 0°) get mounted modules with ``FLAT_ROOF_TILT``. Solar thermal collectors stay as in develop (``f_STC`` of
the TABULA roof, side ``gamma_PV``). Buildings without usable segments use the standard PV calculation.
"""
import logging
import math

import numpy as np

from districtgenerator.buildings.roof_segments import roof_segments
from districtgenerator.energy_systems import technologies

logger = logging.getLogger(__name__)

# Tilt of mounted modules on flat roofs in degrees
FLAT_ROOF_TILT = 35
# Key in the building dict holding the PV segments used for sizing and generation
ROOF_PV_KEY = "pv_roof_segments"


def prepare_roof_pv(building, devices, enabled):
    """
    Store the PV segments of a building (whole modules per segment) in ``building[ROOF_PV_KEY]``.

    Parameters
    ----------
    building : dict
        Building of the district.
    devices : dict
        Decentral device data (``PV.area_real``: module area in m²).
    enabled : bool
        PV_ROOF_SEGMENTS. If False, the key is removed and the standard PV calculation applies.

    Returns
    -------
    bool
        True if the building gets PV on its roof segments.
    """
    building.pop(ROOF_PV_KEY, None)
    if not enabled:
        return False
    segments, problem = roof_segments(building["buildingFeatures"])
    if segments is None:
        reason = problem or "no roof segments in the scenario"
        logger.debug(f"{building['unique_name']}: standard PV calculation ({reason}).")
        return False

    area_real = devices["PV"]["area_real"]
    modules = [math.floor(area / area_real) for area in segments["areas"]]
    building[ROOF_PV_KEY] = {
        "modules": modules,
        "areas": [n * area_real for n in modules],
        "betas": [beta if beta != 0 else FLAT_ROOF_TILT for beta in segments["betas"]],
        "gammas": segments["gammas"],
    }
    return True


def roof_pv_area(building):
    """Module area in m² on the roof segments, or None if the building uses the standard PV calculation."""
    segments = building.get(ROOF_PV_KEY)
    return None if segments is None else float(sum(segments["areas"]))


def roof_pv_modules(building):
    """Number of modules on the roof segments, or None if the building uses the standard PV calculation."""
    segments = building.get(ROOF_PV_KEY)
    return None if segments is None else int(sum(segments["modules"]))


def calc_roof_pv_and_stc_profile(sun, time, site, devices, building):
    """
    PV generation on the roof segments and STC generation as in develop.

    Parameters
    ----------
    sun : districtgenerator.environment.solar.Sun
        Solar model.
    time, site, devices : dict
        Time, weather and device data of the Datahandler.
    building : dict
        Building with ``building[ROOF_PV_KEY]`` (see :func:`prepare_roof_pv`).

    Returns
    -------
    tuple of numpy.ndarray
        ``(generation_PV, generation_STC)`` in W.
    """
    segments = building[ROOF_PV_KEY]
    generation_pv = np.zeros(time["timeSteps"])
    for area, beta, gamma in zip(segments["areas"], segments["betas"], segments["gammas"]):
        if area <= 0:
            continue
        pv, _ = technologies.calc_pv_and_stc_profile(sun=sun, time=time, site=site, devices=devices,
                                                     area_roof=area, beta=[beta], gamma=[gamma],
                                                     usageFactorPV1=1.0, usageFactorPV2=0, usageFactorSTC=0)
        generation_pv += pv

    features = building["buildingFeatures"]
    _, generation_stc = technologies.calc_pv_and_stc_profile(sun=sun, time=time, site=site, devices=devices,
                                                             area_roof=building["envelope"].A["opaque"]["roof"],
                                                             beta=[35], gamma=[features["gamma_PV"]],
                                                             usageFactorPV1=0, usageFactorPV2=0,
                                                             usageFactorSTC=features["f_STC"])
    return generation_pv, generation_stc
