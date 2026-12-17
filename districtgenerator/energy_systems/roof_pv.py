"""
PV on the roof segments of the scenario (compas, aix-heat-dev), switched on with PV_ROOF_SEGMENTS.

The segment areas of the scenario (``surfaceAreaSuitableForSolarPV``) are net module areas, so PV covers them
completely: each segment gets as many whole modules as fit on it, with its own tilt and azimuth. Flat roofs
(tilt 0°) get mounted modules with ``FLAT_ROOF_TILT``.

Solar thermal collectors keep their area as in develop (``f_STC`` of the TABULA roof), but their generation is
calculated on the roof segments: the collector area is split over the segments in proportion to their module
area, each part with the tilt and azimuth of its segment. So the specific yield (generation / area) of PV and STC
refers to the same roof surfaces.

Buildings without usable segments use the standard PV calculation on the TABULA roof; their PV generation is
scaled to the area of the whole modules (``capacities["PV"]["area"]``), so that generation / area gives the
specific yield (:func:`match_pv_to_modules`).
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
    PV and STC generation on the roof segments.

    PV covers the module area of each segment. The STC area of develop (``f_STC`` of the TABULA roof) is split over
    the segments in proportion to their module area. If no segment holds a whole module, STC is calculated on the
    TABULA roof (tilt 35°, side ``gamma_PV``) as in develop.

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
    features = building["buildingFeatures"]
    stc_area = building["envelope"].A["opaque"]["roof"] * features["f_STC"]
    module_area = float(sum(segments["areas"]))

    generation_pv = np.zeros(time["timeSteps"])
    generation_stc = np.zeros(time["timeSteps"])
    for area, beta, gamma in zip(segments["areas"], segments["betas"], segments["gammas"]):
        if area <= 0:
            continue
        # One call per segment: PV on the module area, STC on the same area (scaled to the STC share below)
        pv, stc = technologies.calc_pv_and_stc_profile(sun=sun, time=time, site=site, devices=devices,
                                                       area_roof=area, beta=[beta], gamma=[gamma],
                                                       usageFactorPV1=1.0, usageFactorPV2=0, usageFactorSTC=1.0)
        generation_pv += pv
        generation_stc += stc

    if module_area > 0:
        generation_stc *= stc_area / module_area
    else:
        _, generation_stc = technologies.calc_pv_and_stc_profile(sun=sun, time=time, site=site, devices=devices,
                                                                 area_roof=building["envelope"].A["opaque"]["roof"],
                                                                 beta=[35], gamma=[features["gamma_PV"]],
                                                                 usageFactorPV1=0, usageFactorPV2=0,
                                                                 usageFactorSTC=features["f_STC"])
    return generation_pv, generation_stc


def match_pv_to_modules(generation_pv, building):
    """
    Scale the standard PV generation to the area of the whole modules.

    The standard PV calculation gives the generation of the roof share ``f_PV1 + f_PV2`` of the TABULA roof, while
    the capacity counts whole modules only (``capacities["PV"]["area"]``). With PV_ROOF_SEGMENTS, generation and
    capacity of buildings without usable segments are made consistent, so that generation / area is the specific
    yield (as for buildings with segments).

    Parameters
    ----------
    generation_pv : numpy.ndarray
        PV generation of the standard calculation in W.
    building : dict
        Building with ``envelope``, ``buildingFeatures`` and ``capacities``.

    Returns
    -------
    numpy.ndarray
        PV generation of the module area in W (unchanged if the roof share is 0).
    """
    features = building["buildingFeatures"]
    share_area = building["envelope"].A["opaque"]["roof"] * (features["f_PV1"] + features["f_PV2"])
    if share_area <= 0:
        return generation_pv
    return generation_pv * (building["capacities"]["PV"]["area"] / share_area)
