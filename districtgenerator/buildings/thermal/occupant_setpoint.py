# -*- coding: utf-8 -*-
"""
Heating setpoint of residential buildings depending on the thermal quality of the envelope (occupant behaviour).

Occupants of poorly insulated buildings heat to lower temperatures and heat fewer rooms directly than occupants of
well insulated buildings. Following Umweltbundesamt (2022), the setpoint of the directly heated rooms and the share
of indirectly heated rooms are linear functions of the specific transmission heat loss H'T of the whole envelope.

Source:
Umweltbundesamt (2022). *Realitätsnahe Berechnung des Energiebedarfs – Ad-hoc Papier*. 8 July 2022, chapter 4.
Authors: Bernhard von Manteuffel, Markus Offermann (Guidehouse).
"""
import logging

logger = logging.getLogger(__name__)

# Thermal bridge surcharge for opaque components (category A) [table 2, DIN/TS 12831-1] in W/(m²K)
U_THERMAL_BRIDGE = 0.05

# Temperature correction factor of the lower building boundary (ground floor, cellar ceiling), simplified value of
# DIN/TS 18599-2:2025-10, table 6, footnote a
F_X_GROUND = 0.8

# Limits of H'T in W/(m²K): poor envelope above H_T_POOR, good envelope below H_T_GOOD (UBA 2022, chapter 4)
H_T_POOR = 1.0
H_T_GOOD = 0.3

# Setpoint of the directly heated rooms in °C for a poor and a good envelope
T_HEATED_POOR = 18.0
T_HEATED_GOOD = 22.0

# Temperature of the indirectly heated rooms in °C (assumption, not from UBA 2022)
T_INDIRECTLY_HEATED = 15.0

# Night setback in K (UBA 2022, parameter variation after Loga et al. 2019); default of `occupant_setpoint` only,
# the envelopes use the night setback of the config (T_set_min - T_set_min_night)
NIGHT_SETBACK = 3.0

# Share of indirectly heated rooms for a poor and a good envelope, per building type
INDIRECTLY_HEATED_SHARE = {
    "SFH": (0.40, 0.15),
    "TH": (0.40, 0.15),
    "MFH": (0.30, 0.10),
    "AB": (0.30, 0.10),
}


def specific_transmission_loss(areas, u_values, f_x=None, u_thermal_bridge=U_THERMAL_BRIDGE):
    """
    Specific transmission heat loss H'T of the envelope.

    H'T = (sum(F_x,j * U_j * A_j) + dU_TB * sum(A_j)) / sum(A_j), as defined for H'T in the GEG.

    Parameters
    ----------
    areas : dict
        Area of each envelope component in m², e.g. {"wall": ..., "roof": ..., "floor": ..., "window": ...}.
    u_values : dict
        U-value of each component in W/(m²K), same keys as `areas`.
    f_x : dict, optional
        Temperature correction factor of each component; missing components use 1.
    u_thermal_bridge : float, optional
        Thermal bridge surcharge on the whole envelope area in W/(m²K).

    Returns
    -------
    float
        Specific transmission heat loss H'T in W/(m²K).

    Raises
    ------
    ValueError
        If the envelope area is not positive.
    """
    f_x = f_x or {}
    area_total = sum(areas.values())
    if area_total <= 0:
        raise ValueError(f"Envelope area must be positive to compute H'T, got {area_total} m².")
    h_t = sum(f_x.get(component, 1.0) * u_values[component] * area for component, area in areas.items())
    return h_t / area_total + u_thermal_bridge


def occupant_setpoint(h_t_spec, building_type, night_setback=NIGHT_SETBACK):
    """
    Heating setpoint from the thermal quality of the envelope (UBA 2022, chapter 4).

    The setpoint of the directly heated rooms rises linearly from 18 °C (H'T >= 1.0) to 22 °C (H'T <= 0.3), the
    share of indirectly heated rooms falls linearly from 40 % to 15 % (SFH, TH) or from 30 % to 10 % (MFH, AB). The
    indirectly heated rooms are assumed at 15 °C; the building setpoint is the area-weighted mean. The night
    setpoint is the mean setpoint minus `night_setback`.

    Parameters
    ----------
    h_t_spec : float
        Specific transmission heat loss H'T in W/(m²K).
    building_type : str
        Residential building type: "SFH", "TH", "MFH" or "AB".
    night_setback : float, optional
        Night setback of the mean setpoint in K. The default is NIGHT_SETBACK (3 K, UBA 2022).

    Returns
    -------
    dict
        "T_heated": setpoint of the directly heated rooms in °C,
        "indirectly_heated_share": share of indirectly heated rooms,
        "T_set_min": mean setpoint of the building in °C,
        "T_set_min_night": mean setpoint at night in °C.

    Raises
    ------
    ValueError
        If `building_type` is not a residential building type.
    """
    if building_type not in INDIRECTLY_HEATED_SHARE:
        raise ValueError(f"Occupant setpoint is only defined for residential buildings "
                         f"{sorted(INDIRECTLY_HEATED_SHARE)}, got '{building_type}'.")
    # 0 for a poor envelope, 1 for a good envelope
    quality = min(max((H_T_POOR - h_t_spec) / (H_T_POOR - H_T_GOOD), 0.0), 1.0)
    share_poor, share_good = INDIRECTLY_HEATED_SHARE[building_type]

    t_heated = T_HEATED_POOR + quality * (T_HEATED_GOOD - T_HEATED_POOR)
    share = share_poor + quality * (share_good - share_poor)
    t_set_min = T_INDIRECTLY_HEATED * share + t_heated * (1 - share)
    return {"T_heated": t_heated, "indirectly_heated_share": share, "T_set_min": t_set_min,
            "T_set_min_night": t_set_min - night_setback}


class OccupantSetpointMixin:
    """
    H'T and occupant heating setpoint for the envelope classes of the 5R1C and 7R2C models.

    The envelope class sets ``H_T_COMPONENTS``, which maps the components "wall", "roof" and "floor" to the keys of
    ``self.A["opaque"]`` and ``self.U["opaque"]`` as (area key, U-value key). The envelope provides ``A``, ``U``,
    ``usage_short``, ``id`` and ``design_building_data``.
    """

    H_T_COMPONENTS = {"wall": ("wall", "wall"), "roof": ("roof", "roof"), "floor": ("floor", "floor")}

    def calcSpecificTransmissionLoss(self):
        """
        Calculate the specific transmission heat loss H'T of the whole envelope (wall, roof, floor, window; floor
        with F_x), see `specific_transmission_loss`.

        Sets H_T_spec in W/(m²K).

        Returns
        -------
        None.
        """
        areas = {name: self.A["opaque"][a_key] for name, (a_key, _) in self.H_T_COMPONENTS.items()}
        u_values = {name: self.U["opaque"][u_key] for name, (_, u_key) in self.H_T_COMPONENTS.items()}
        areas["window"] = self.A["window"]["sum"]
        u_values["window"] = self.U["window"]
        self.H_T_spec = specific_transmission_loss(areas, u_values, f_x={"floor": F_X_GROUND})

    def adjustSetpointToEnvelope(self):
        """
        Adjust the heating setpoint of a residential building to the thermal quality of its envelope.

        Only used with ``heating_setpoint_mode = "envelope"``. Occupants of poorly insulated buildings heat to lower
        temperatures and heat fewer rooms directly (Umweltbundesamt 2022, chapter 4). The setpoint follows from the
        specific transmission heat loss H'T of the whole envelope (``calcSpecificTransmissionLoss``), see
        `occupant_setpoint`.

        The design heat load keeps T_set_min of the config (T_design_heating, DIN/TS 12831-1). The heating curve
        follows the setpoint of the directly heated rooms (T_heated), as for a heating curve that is set as low as
        the directly heated rooms allow; the indirectly heated rooms (15 °C) do not determine the supply temperature.
        They enter T_set_min as an area-weighted mean; their share is stored as partially_heated_portion. The night
        setback is the one of the config (T_set_min - T_set_min_night), as in heating_setpoint_mode = "fixed".

        Sets H_T_spec (recalculated on every call), T_set_min, T_set_min_night, T_heated, T_room_heating_curve and
        partially_heated_portion.

        Returns
        -------
        None.
        """
        self.calcSpecificTransmissionLoss()
        night_setback = self.design_building_data["T_set_min"] - self.design_building_data["T_set_min_night"]
        setpoint = occupant_setpoint(self.H_T_spec, self.usage_short, night_setback=night_setback)
        self.partially_heated_portion = setpoint["indirectly_heated_share"]
        self.T_set_min = setpoint["T_set_min"]
        self.T_set_min_night = setpoint["T_set_min_night"]
        self.T_heated = setpoint["T_heated"]
        self.T_room_heating_curve = self.T_heated
        logger.debug("Building %s: H'T = %.3f W/(m²K), heating setpoint %.2f °C (night %.2f °C), "
                     "heating curve for %.2f °C", self.id, self.H_T_spec, self.T_set_min, self.T_set_min_night,
                     self.T_room_heating_curve)
