"""Scientific identities and typed solver state for e8 checkpoints."""

from __future__ import annotations

import hashlib
import shutil
import sys
import tempfile
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

import numpy as np
import pyomo.environ as pyo

from districtgenerator.functions.e8_checkpoint import (
    CheckpointCorrupt,
    StageSpec,
    file_digest,
    fingerprint,
)
from districtgenerator.functions.solver_environment import (
    remote_adapter_path,
    remote_enabled,
)


def failure_category(error: Exception) -> str:
    if isinstance(error, OSError) or str(error).startswith(
        ("Remote solver request failed", "Solver timeout", "Solver exchange unavailable")
    ):
        return "infrastructure_error"
    return "evaluation_error"


def attempt(store, stage, unit, category, error):
    """Preserve the original failure if its diagnostic also cannot be written."""
    try:
        store.record_attempt(stage, unit, category, error)
    except OSError as diagnostic:
        error.add_note(f"Checkpoint attempt could not be recorded: {diagnostic}")


def lookup(store, spec):
    try:
        return store.lookup(spec)
    except CheckpointCorrupt as error:
        attempt(store, spec.name, {"key": spec.key}, "corrupt_checkpoint", error)
        return None


def model_digest(model, root: Path) -> str:
    """Hash the same symbolic LP representation used by the remote adapter."""
    with tempfile.TemporaryDirectory(prefix=".model-", dir=root) as temporary:
        path = Path(temporary) / "model.lp"
        _, symbol_map = model.write(str(path), io_options={"symbolic_solver_labels": True})
        try:
            return file_digest(path)
        finally:
            model.solutions.symbol_map.pop(symbol_map, None)


class CandidateLP:
    """One private symbolic LP snapshot for one synchronous candidate invocation."""

    def __init__(self, model, directory: Path):
        self.model = model
        self.path = directory / "model.lp"
        _, symbol_id = model.write(
            str(self.path), io_options={"symbolic_solver_labels": True}
        )
        self.symbols = model.solutions.symbol_map.pop(symbol_id)
        self.sha256 = file_digest(self.path)

    def verify(self, model):
        if model is not self.model or file_digest(self.path) != self.sha256:
            raise OSError("Remote solver request failed: prepared LP identity changed")

    def copy_verified(self, model, target: Path):
        """Hash exactly the bytes written into the unpublished request."""
        if model is not self.model:
            raise OSError("Remote solver request failed: prepared LP belongs to another model")
        digest = hashlib.sha256()
        with self.path.open("rb") as source, target.open("xb") as destination:
            while chunk := source.read(1024 * 1024):
                destination.write(chunk)
                digest.update(chunk)
        if digest.hexdigest() != self.sha256:
            raise OSError("Remote solver request failed: prepared LP identity changed")



def source_digests(stage: str) -> dict[str, str]:
    directory = Path(__file__).parent
    filenames = [
        "e8_checkpoint.py", "e8_checkpoint_state.py", "solver_config.py",
        "industrie_optimierung_bridge.py", "industrie_deterministisch.py",
    ]
    if stage == "ehdo_candidate":
        filenames.extend(("opti_dimensioning_central_devices.py", "ehdo_local_appsi.py"))
    else:
        filenames.append("opti_central.py")
    return {name: file_digest(directory / name) for name in filenames}


def solver_identity(config):
    name = config["solver_name"]
    remote = name == "gurobi" and remote_enabled()
    packages = {}
    for package in ("pyomo", "numpy", "gurobipy"):
        try:
            packages[package] = version(package)
        except PackageNotFoundError:
            packages[package] = None
    executable = config.get("solver_executable")
    executable_names = (executable,) if executable else (
        ("gurobi.sh", "gurobi_cl") if name == "gurobi" else (name,)
    )
    binaries = {}
    if not remote:
        for executable_name in executable_names:
            location = shutil.which(executable_name)
            if location is not None:
                binaries[Path(location).name] = file_digest(Path(location))
    identity = {
        "name": name, "remote": remote, "python": list(sys.version_info[:3]),
        "packages": packages,
        "binaries": binaries,
    }
    if remote:
        adapter = remote_adapter_path()
        if adapter is not None:
            identity["adapter_sha256"] = file_digest(adapter)
    return identity


def solve_spec(
    store, stage, model, unit, config, options, *,
    parents=(), persistent=None, prepared_lp: CandidateLP | None = None,
    solver_details=None, local_native_digest=None, local_verification=None,
):
    if local_native_digest is not None:
        identity = {
            "model_sha256": local_native_digest,
            "model_identity_kind": "ehdo-local-native-v1",
            "verification": local_verification,
        }
    elif persistent is None:
        identity = {
            "model_sha256": (
                prepared_lp.sha256 if prepared_lp is not None
                else model_digest(model, store.root)
            )
        }
    else:
        identity = {
            "model_sha256": persistent.identity,
            "model_identity_kind": "ehdo-appsi-v1",
            "release_sha256": persistent.release,
        }
    return StageSpec(
        stage,
        {**identity, **unit},
        {
            "parameters_sha256": fingerprint(options),
            "solver": solver_identity(config) if solver_details is None else solver_details,
        },
        source_digests(stage),
        parents,
    )


def primal_state(model):
    """Capture only finite values and explicit absence, in model component order."""
    variables = list(model.component_data_objects(pyo.Var, descend_into=True))
    values = np.zeros(len(variables), dtype=np.float64)
    present = np.zeros(len(variables), dtype=bool)
    for index, variable in enumerate(variables):
        if variable.value is not None:
            present[index] = True
            values[index] = variable.value
    if not np.isfinite(values).all():
        raise ValueError("Nonfinite EHDO primal")
    return {"variables": _variable_digest(variables), "values": values, "present": present}


def _variable_digest(variables):
    digest = hashlib.sha256()
    for variable in variables:
        name = variable.name.encode()
        digest.update(len(name).to_bytes(8, "big"))
        digest.update(name)
    return digest.hexdigest()


def restore_primal(model, primal):
    variables = list(model.component_data_objects(pyo.Var, descend_into=True))
    values, present = primal["values"], primal["present"]
    if (values.dtype != np.float64 or present.dtype != np.bool_
            or values.shape != (len(variables),) or values.shape != present.shape
            or not np.isfinite(values).all() or primal["variables"] != _variable_digest(variables)):
        raise ValueError("EHDO primal does not match model variables")
    for variable, value, exists in zip(variables, values, present, strict=True):
        variable.set_value(float(value) if exists else None, skip_validation=True)


def solver_evidence(results, bound):
    """Record the structured result used by the existing bound classifier."""
    return {
        "status": str(results.solver.status),
        "termination": str(results.solver.termination_condition),
        "message": str(getattr(results.solver, "message", "") or ""),
        "termination_message": str(getattr(results.solver, "termination_message", "") or ""),
        "lower_bound_EUR_a": bound,
    }


def restore_solver_evidence(evidence):
    from pyomo.opt import SolverResults, SolverStatus, TerminationCondition

    result = SolverResults()
    result.solver.status = SolverStatus(evidence["status"])
    result.solver.termination_condition = TerminationCondition(evidence["termination"])
    result.solver.message = evidence["message"]
    result.solver.termination_message = evidence["termination_message"]
    result.problem.lower_bound = evidence["lower_bound_EUR_a"]
    return result


def supports_remote_receipts(solver) -> bool:
    return callable(getattr(solver, "restore_checkpoint_result", None))


def read_remote_receipt(results, spec):
    """Accept only a receipt bound to this solve and its effective parameters."""
    receipt = getattr(results, "dg_solver_receipt", None)
    if not isinstance(receipt, dict):
        return None
    kind = spec.inputs.get("model_identity_kind")
    if kind is None:
        if receipt.get("schema_version") != 1:
            return None
        model_digest_key = "model_sha256"
    else:
        if (
            receipt.get("schema_version") != 2
            or receipt.get("model_identity_kind") != kind
            or receipt.get("release_sha256") != spec.inputs.get("release_sha256")
            or receipt.get("candidate") != spec.inputs.get("candidate")
        ):
            return None
        model_digest_key = "scientific_model_sha256"
    if (receipt.get(model_digest_key) != spec.inputs["model_sha256"]
            or receipt.get("parameters_sha256") != spec.configuration["parameters_sha256"]
            or receipt.get("termination_condition") != str(results.solver.termination_condition)
            or receipt.get("source") not in {"fresh_remote", "approved_replay"}
            or type(receipt.get("solution_count")) is not int):
        return None
    for field in ("job_id", "options_sha256", "result_sha256", "adapter", "solver"):
        if not receipt.get(field):
            return None
    return receipt
