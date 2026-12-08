"""
Legacy options of the former compas branch (aix-heat-dev), both off by default and currently not used by compas:

- USE_SCENARIO_U_VALUES: measured U-values of the scenario (columns ``thermalTransmittance{Facade,Roof,Floor,Window}``)
  replace the TABULA U-values of residential buildings. Empty cells and 0 keep the TABULA value.
- CALC_INSULATION_THICKNESS: additional insulation in m that the opaque components of residential buildings need to
  reach their U-values (5R1C only), stored in ``envelope.thick_req``.
"""
import math
from numbers import Real

# Scenario column and envelope component (the 7R2C model calls the floor "groundfloor")
U_VALUE_COLUMNS = (("thermalTransmittanceFacade", "wall"), ("thermalTransmittanceRoof", "roof"),
                   ("thermalTransmittanceFloor", "floor"), ("thermalTransmittanceWindow", "window"))
# Thermal conductivity of the additional insulation in W/(m K)
INSULATION_LAMBDA = 0.04
# Smaller additional insulation is not built
MIN_INSULATION_THICKNESS = 0.03


def _u_value(value):
    """Given U-value as float, or None for missing, empty, 0 or invalid values."""
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(number) or number <= 0:
        return None
    return number


def apply_scenario_u_values(U, building_params, floor_key="floor"):
    """
    Replace the U-values in ``U`` by the U-values of the scenario where given.

    Parameters
    ----------
    U : dict
        U-values of the envelope, ``U["opaque"][component]`` and ``U["window"]`` in W/(m² K).
    building_params : dict or pandas.Series
        Features of the building (one row of the scenario file).
    floor_key : str, optional
        Name of the floor component: "floor" (5R1C) or "groundfloor" (7R2C).

    Returns
    -------
    list of str
        Components whose U-value was replaced.
    """
    replaced = []
    for column, component in U_VALUE_COLUMNS:
        value = _u_value(building_params.get(column))
        if value is None:
            continue
        if component == "window":
            U["window"] = value
        else:
            U["opaque"][floor_key if component == "floor" else component] = value
        replaced.append(component)
    return replaced


def insulation_thickness(envelope, components=("wall", "roof", "floor")):
    """
    Additional insulation per opaque component to reach its U-value ``envelope.U["opaque"]``.

    Parameters
    ----------
    envelope : Envelope
        5R1C envelope with layer thicknesses ``d``, conductivities ``Lambda`` and surface resistances.
    components : tuple of str
        Opaque components in the order of the result.

    Returns
    -------
    list of float
        Insulation thickness in m per component; 0 if none is needed or less than MIN_INSULATION_THICKNESS.
    """
    thickness = []
    for component in components:
        r_total = (sum(envelope.d["opaque"][component] / envelope.Lambda["opaque"][component])
                   + envelope.R_si["opaque"][component] + envelope.R_se["opaque"][component])
        u_target = envelope.U["opaque"][component]
        r_target = 1 / u_target if u_target > 0 else float("inf")
        d_insulation = (r_target - r_total) * INSULATION_LAMBDA
        thickness.append(d_insulation if d_insulation > MIN_INSULATION_THICKNESS else 0)
    return thickness
