"""Catalog of hypothetical waste heat sites and their supported size inputs.

This is a catalog, not a set of calibrated models. A WZ profile group is a hint
for selecting empirical data, not evidence of a particular plant or carrier.
Individual streams at a site are classified separately by pfa_sources.
"""

from dataclasses import dataclass
from typing import ClassVar, Literal


@dataclass(frozen=True)
class SizeInput:
    key: str
    label: str
    unit: str


ANNUAL_HEAT = SizeInput("annual_heat_kwh", "Bekannte Jahresabwaerme an der Quelle", "kWh/a")
IT_POWER = SizeInput("it_power_kw", "Elektrische IT-Leistung", "kW_el")
EFFLUENT = SizeInput("effluent_flow_m3_h", "Mittlerer Ablaufvolumenstrom", "m3/h")
POPULATION_EQUIVALENT = SizeInput("population_equivalent", "Einwohnerwerte", "EW")


@dataclass(frozen=True)
class WasteHeatSiteType:
    label: str
    alternatives: tuple[SizeInput, ...] = ()
    standard: ClassVar[SizeInput] = ANNUAL_HEAT

    @property
    def size_inputs(self) -> tuple[SizeInput, ...]:
        return (self.standard, *self.alternatives)


SITE_TYPES = {
    "data_center_air": WasteHeatSiteType("Rechenzentrum, luftgekuehlt", (IT_POWER,)),
    "data_center_liquid": WasteHeatSiteType(
        "Rechenzentrum, direkt fluessigkeitsgekuehlt", (IT_POWER,)
    ),
    "wastewater_treatment_effluent": WasteHeatSiteType(
        "Klaeranlage, gereinigter Ablauf", (EFFLUENT, POPULATION_EQUIVALENT)
    ),
    "pulp_paper": WasteHeatSiteType("Zellstoff-, Papier- und Pappenherstellung"),
    "paper_converting": WasteHeatSiteType("Verarbeitung von Papier und Pappe"),
    "beverages": WasteHeatSiteType("Getraenkeherstellung"),
    "dairy": WasteHeatSiteType("Molkerei"),
    "meat_fish": WasteHeatSiteType("Fleisch- und Fischverarbeitung"),
    "bakery": WasteHeatSiteType("Back- und Teigwaren"),
    "food_processing": WasteHeatSiteType("Sonstige Lebensmittel- und Futtermittelverarbeitung"),
    "wood_processing": WasteHeatSiteType("Holzverarbeitung und -trocknung"),
    "textile_finishing": WasteHeatSiteType("Textilveredlung"),
    "glass": WasteHeatSiteType("Glasherstellung"),
    "ceramics": WasteHeatSiteType("Keramikherstellung"),
    "cement_clinker": WasteHeatSiteType("Zementklinkerherstellung"),
    "lime": WasteHeatSiteType("Kalkherstellung"),
    "gypsum": WasteHeatSiteType("Gipsherstellung"),
    "steel": WasteHeatSiteType("Eisen- und Stahlerzeugung"),
    "nonferrous_metals": WasteHeatSiteType("NE-Metallerzeugung"),
    "foundry": WasteHeatSiteType("Giesserei"),
    "plastics_rubber": WasteHeatSiteType("Kunststoff- und Gummiverarbeitung"),
    "chemicals": WasteHeatSiteType("Chemie- und Pharmaproduktion"),
    "laundry": WasteHeatSiteType("Waescherei"),
    "mineral_products": WasteHeatSiteType("Weitere mineralische Produkte und Baustoffe"),
    "metal_treatment": WasteHeatSiteType("Metallbearbeitung, Oberflaechenveredlung und Waermebehandlung"),
    "manufacturing": WasteHeatSiteType("Weitere Fertigung und Montage"),
    "mining_refining": WasteHeatSiteType("Rohstoffgewinnung und Raffinerie"),
    "cold_storage": WasteHeatSiteType("Kuehlhaus oder Kuehllogistikstandort"),
    "food_retail": WasteHeatSiteType("Lebensmittelhandel am Standort"),
    "heating_plant": WasteHeatSiteType("Eigenstaendiges Heizwerk oder Heizkraftwerk"),
    "thermal_power_plant": WasteHeatSiteType("Thermisches Kraftwerk"),
    "waste_thermal_treatment": WasteHeatSiteType("Thermische Abfallbehandlungsanlage"),
    "hospital": WasteHeatSiteType("Krankenhaus"),
    "hotel": WasteHeatSiteType("Hotel"),
    "service_site": WasteHeatSiteType("Sonstiger Gewerbe- oder Dienstleistungsstandort"),
    "custom_site": WasteHeatSiteType("Sonstiger Standort mit bekannter Jahresabwaerme"),
}

IndustryProfileMode = Literal["reference_site", "typical_industry"]
NON_PFA_SITE_TYPES = frozenset({
    "data_center_air", "data_center_liquid", "wastewater_treatment_effluent", "custom_site",
})


# Profile grouping workbook codes (G01-G62) map to candidate site types, not
# to the heat carriers of individual PfA potentials.
PROFILE_GROUP_SITE_TYPES = {
    "G01": ("custom_site",),
    "G02": ("mining_refining",),
    "G03": ("mining_refining", "mineral_products"),
    "G04": ("meat_fish",),
    "G05": ("food_processing",),
    "G06": ("food_processing",),
    "G07": ("dairy",),
    "G08": ("bakery",),
    "G09": ("food_processing",),
    "G10": ("beverages",),
    "G11": ("manufacturing",),
    "G12": ("textile_finishing",),
    "G13": ("manufacturing",),
    "G14": ("wood_processing",),
    "G15": ("wood_processing", "manufacturing"),
    "G16": ("pulp_paper",),
    "G17": ("paper_converting",),
    "G18": ("manufacturing",),
    "G19": ("mining_refining",),
    "G20": ("chemicals",),
    "G21": ("chemicals",),
    "G22": ("chemicals",),
    "G23": ("plastics_rubber",),
    "G24": ("glass",),
    "G25": ("ceramics",),
    "G26": ("cement_clinker", "lime", "gypsum", "mineral_products"),
    "G27": ("mineral_products",),
    "G28": ("mineral_products",),
    "G29": ("steel", "nonferrous_metals", "metal_treatment"),
    "G30": ("foundry",),
    "G31": ("metal_treatment", "manufacturing"),
    "G32": ("metal_treatment",),
    "G33": ("manufacturing",),
    "G34": ("manufacturing",),
    "G35": ("manufacturing",),
    "G36": ("manufacturing",),
    "G37": ("manufacturing",),
    "G38": ("manufacturing",),
    "G39": ("manufacturing", "metal_treatment"),
    "G40": ("manufacturing", "metal_treatment"),
    "G41": ("manufacturing",),
    "G42": ("manufacturing",),
    "G43": ("thermal_power_plant", "heating_plant", "custom_site"),
    "G44": ("wastewater_treatment_effluent",),
    "G45": ("waste_thermal_treatment", "custom_site"),
    "G46": ("waste_thermal_treatment", "custom_site"),
    "G47": ("cold_storage", "service_site"),
    "G48": ("food_retail", "service_site"),
    "G49": ("custom_site",),
    "G50": ("cold_storage", "custom_site"),
    "G51": ("cold_storage", "custom_site"),
    "G52": ("hotel",),
    "G53": ("service_site",),
    "G54": ("data_center_air", "data_center_liquid", "service_site"),
    "G55": ("service_site",),
    "G56": ("service_site",),
    "G57": ("service_site",),
    "G58": ("service_site",),
    "G59": ("hospital",),
    "G60": ("service_site",),
    "G61": ("laundry",),
    "G62": ("plastics_rubber",),
}
