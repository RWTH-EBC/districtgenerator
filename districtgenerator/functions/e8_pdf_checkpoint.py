"""Checkpoint the rendered certificate separately from the scientific KPIs."""

import sys
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from reportlab.pdfbase import pdfmetrics

from districtgenerator.functions.e8_checkpoint import (
    StageSpec,
    file_digest,
    read_artifact,
    restore_artifact,
    state_digest,
)
from districtgenerator.functions.e8_checkpoint_state import lookup
from districtgenerator.functions.e8_kpi_checkpoint import kpi_state


def export_certificate(data):
    store = getattr(data, "_e8_checkpoint_store", None)
    export = data.KPIs.create_certificate
    if (store is None
            or not isinstance(data.report_config, dict) or not isinstance(data.resultPath, (str, Path))):
        export(data=data, result_path=data.resultPath)
        return

    configuration = {key: value for key, value in data.report_config.items() if key != "kpi_save_type"}
    font_names = [configuration.get("fonts", {}).get(key) for key in ("regular", "bold")]
    if any(name is None or not getattr(getattr(pdfmetrics.getFont(name), "face", None), "builtIn", False) for name in font_names):
        export(data=data, result_path=data.resultPath)
        return

    source_root = Path(__file__).resolve().parents[1]
    sources = (
        "classes/certificate_generator.py", "functions/opti_central.py",
        "functions/e8_pdf_checkpoint.py", "functions/e8_kpi_checkpoint.py",
    )
    translations = source_root / "data" / "report_translations.json"

    def spec_inputs():
        return {
            "translations": file_digest(translations),
            "kpis": state_digest(kpi_state(data.KPIs)),
            "report_data": state_digest((
                data.scenario_name, data.resultsOptimization,
                {key: data.site[key] for key in ("zip", "TRYYear", "TRYType")},
                data.ecoData["observation_time"], data.time, data.clusters, data.clusterWeights,
                data.centralDevices.get("capacities", {}), data.central_device_data,
                [{
                    "name": building["unique_name"], "features": dict(building["buildingFeatures"]),
                    "capacities": building.get("capacities"),
                    "ev_Wh": building["user"].ev_capacity,
                } for building in data.district],
                getattr(data, "pipeline_nodes", {}), getattr(data, "pipeline_topology", {}),
                data.pipeline,
            )),
        }

    try:
        inputs = spec_inputs()
        config_digest = state_digest(configuration)
    except (ValueError, TypeError, KeyError):
        export(data=data, result_path=data.resultPath)
        return
    spec = StageSpec(
        "certificate_pdf", inputs,
        {
            "presentation": config_digest, "python": list(sys.version_info[:3]),
            "packages": {name: version(name) for name in ("reportlab", "pandas", "numpy")},
        },
        {name: file_digest(source_root / name) for name in sources},
    )
    name = f"Quartiersenergieausweis_{data.scenario_name}.pdf"
    destination = Path(data.resultPath) / name
    cached = lookup(store, spec)
    if (cached is not None and isinstance(cached.payload, dict)
            and _complete_pdf(cached.payload.get("pdf"))
            and file_digest(translations) == inputs["translations"]):
        restore_artifact(destination, cached.payload["pdf"])
        return

    with TemporaryDirectory(prefix=".e8-certificate-", dir=store.root) as temporary:
        export(data=data, result_path=temporary)
        pdf = read_artifact(Path(temporary) / name)
        if not _complete_pdf(pdf):
            raise ValueError("The energy certificate is incomplete")
        restore_artifact(destination, pdf)
        if file_digest(translations) == inputs["translations"]:
            store.commit(spec, {"pdf": pdf}, replace=cached is not None)


def _complete_pdf(content):
    """Check the header, end marker and ReportLab cross-reference offset."""
    if not isinstance(content, np.ndarray) or content.dtype != np.uint8 or content.ndim != 1:
        return False
    if content[:5].tobytes() != b"%PDF-":
        return False
    marker, found, trailer = content[-128:].tobytes().strip().rpartition(b"startxref")
    if not found or not marker or not trailer.endswith(b"%%EOF"):
        return False
    try:
        xref = int(trailer[:-5].strip())
    except ValueError:
        return False
    return 0 < xref < content.size and content[xref:xref + 4].tobytes() == b"xref"
