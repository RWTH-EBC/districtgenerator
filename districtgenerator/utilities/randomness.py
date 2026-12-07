"""Repeatable building random streams for the existing stochastic generators."""

from contextlib import contextmanager
from functools import wraps
import hashlib
import json
import math
import random
import threading

import numpy as np


_RANDOM_STATE_LOCK = threading.RLock()


def building_seed(seed, features, phase):
    """Derive a stable seed from scenario seed, building identity and phase."""
    if seed is None:
        return None
    identity = [int(seed), int(features.get("original_bldg_id", features["id"])),
                features.get("mixed_role", ""), phase]
    digest = hashlib.sha256(json.dumps(identity).encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "little")


def gml_id_seed(features):
    """
    Seed derived from the gmlId of a building only (independent of RANDOM_SEED).

    Same derivation as the former compas branch, so a building gets the same geometry in every run and in every
    variant of a district, even if its row id changes. Returns None if the building has no gmlId.
    """
    gml_id = features.get("gmlId")
    if gml_id is None or (isinstance(gml_id, float) and math.isnan(gml_id)) or str(gml_id).strip() == "":
        return None
    return int.from_bytes(hashlib.sha256(str(gml_id).encode("utf-8")).digest()[:8], "little")


def geometry_random(data, features):
    """
    Random source for the geometry of a building (floor area per storey).

    With GEOMETRY_SEED_FROM_GML_ID and a gmlId in the scenario, the geometry is drawn from the gmlId. Otherwise
    the stream of ``building_seed`` with RANDOM_SEED is used, or the global random module without a seed.

    Parameters
    ----------
    data : Datahandler
        Provides ``random_seed`` and ``geometry_seed_from_gml_id``.
    features : dict or pandas.Series
        Features of the building.

    Returns
    -------
    random.Random or module
        Random source with ``randint``.
    """
    seed = gml_id_seed(features) if getattr(data, "geometry_seed_from_gml_id", False) else None
    if seed is None:
        seed = building_seed(data.random_seed, features, "geometry")
    return random if seed is None else random.Random(seed)


def derive_seed(seed, *labels):
    """Derive a stable child seed from a parent seed and labels; None stays None."""
    if seed is None:
        return None
    digest = hashlib.sha256(json.dumps([int(seed), *labels]).encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "little")


@contextmanager
def seeded_random_state(seed):
    """Seed legacy Python/NumPy APIs temporarily; serialize seeded thread access."""
    if seed is None:
        yield
        return
    with _RANDOM_STATE_LOCK:
        python_state = random.getstate()
        numpy_state = np.random.get_state()
        random.seed(seed)
        np.random.seed(seed)
        try:
            yield
        finally:
            random.setstate(python_state)
            np.random.set_state(numpy_state)


def seeded_demand_worker(function):
    """Apply the same per-building stream in process and thread workers."""
    @wraps(function)
    def worker(owner, building, *args, **kwargs):
        seed = owner.get("random_seed") if isinstance(owner, dict) else owner.random_seed
        with seeded_random_state(building_seed(seed, building["buildingFeatures"], "profiles")):
            return function(owner, building, *args, **kwargs)
    return worker
