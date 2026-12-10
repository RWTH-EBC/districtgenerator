"""Process-local Standard APPSI for deterministic linear EHDO."""

import hashlib
import json
import math
import os
import random
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import cast

import numpy as np
from pyomo.environ import Constraint, Objective, Var, value
from pyomo.opt import SolverResults, SolverStatus, TerminationCondition
from pyomo.opt.results.solution import SolutionSet

from districtgenerator.functions.solver_environment import remote_enabled

_UNSUPPORTED = (
    "NumQNZs",
    "NumQConstrs",
    "NumSOS",
    "NumGenConstrs",
    "NumPWLObjVars",
    "IsMultiObj",
)
_NUMERIC = ("LB", "UB", "Obj", "RHS")
_LABELS = ("ConstrName", "VarName", "VType", "Sense")


_MODES = {"legacy", "lp-checkpoint", "standard", "sampled", "strict"}
_mode_override: ContextVar[str | None] = ContextVar("ehdo_local_mode", default=None)


def _validated_mode(mode: str) -> str:
    if mode not in _MODES:
        raise ValueError(
            f"Unknown local EHDO mode: {mode!r}. Choose from {', '.join(sorted(_MODES))}."
        )
    return mode


@contextmanager
def local_mode_override(mode: str | None):
    """Apply an explicit choice for one e8 evaluation."""
    token = _mode_override.set(None if mode is None else _validated_mode(mode))
    try:
        yield
    finally:
        _mode_override.reset(token)


def local_mode() -> str:
    """Select the local EHDO backend without changing other solver calls."""
    if remote_enabled():
        return "legacy"
    override = _mode_override.get()
    return _validated_mode(
        os.environ.get("DG_EHDO_LOCAL", "legacy") if override is None else override
    )


def sample_candidates(candidates: tuple[str, ...]) -> frozenset[str]:
    """Select the baseline and up to two distinct nonbaseline candidates."""
    others = sorted(candidates[1:])
    return frozenset(
        (*candidates[:1], *random.Random(20261209).sample(others, min(2, len(others))))
    )


def _require_linear(native):
    if native.ModelSense != 1 or any(getattr(native, field) for field in _UNSUPPORTED):
        raise ValueError("Local EHDO APPSI requires a single linear minimization model")


def _matrix(model):
    matrix = model.getA()
    matrix.eliminate_zeros()
    matrix.sort_indices()
    return matrix


def native_checkpoint_identity(native) -> str:
    """Bind reusable evidence to the exact live ordered native model."""
    _require_linear(native)
    digest = hashlib.sha256(b"districtgenerator-local-appsi-checkpoint-v1\n")

    def add(data: bytes):
        digest.update(len(data).to_bytes(8, "little"))
        digest.update(data)

    add(
        json.dumps(
            (native.NumVars, native.NumConstrs, native.ModelSense, native.ObjCon),
            allow_nan=False,
        ).encode()
    )
    for name in _LABELS:
        add(json.dumps(native.getAttr(name), ensure_ascii=True).encode())
    for name in _NUMERIC:
        add(np.asarray(native.getAttr(name), dtype="<f8").tobytes())
    matrix = _matrix(native)
    for array, dtype in (
        (matrix.indptr, "<i8"),
        (matrix.indices, "<i8"),
        (matrix.data, "<f8"),
    ):
        add(np.asarray(array, dtype=dtype).tobytes())
    return digest.hexdigest()


def compare_linear_models(native, reference, column_names):
    """Compare two native snapshots after aligning the Pyomo LP writer labels."""
    _require_linear(native)
    _require_linear(reference)
    orders = []
    for left, right in (
        (native.getAttr("ConstrName"), reference.getAttr("ConstrName")),
        (column_names, reference.getAttr("VarName")),
    ):
        if not orders:
            if any(
                not label.startswith(("c_e_", "c_l_", "c_u_"))
                or not label.endswith("_")
                for label in right
            ):
                raise ValueError("Unsupported LP row labels")
            right = [label[4:-1] for label in right]
        a, b = np.argsort(left), np.argsort(right)
        if len(set(left)) != len(left) or not np.array_equal(
            np.asarray(left)[a], np.asarray(right)[b]
        ):
            raise ValueError("APPSI and LP model labels differ")
        orders.append((a, b))
    (rows_a, rows_b), (cols_a, cols_b) = orders
    for attr in ("RHS", "Sense", "LB", "UB", "VType", "Obj"):
        a, b = (rows_a, rows_b) if attr in ("RHS", "Sense") else (cols_a, cols_b)
        left = np.asarray(native.getAttr(attr))[a]
        right = np.asarray(reference.getAttr(attr))[b]
        if attr in ("Sense", "VType"):
            equal = np.array_equal(left, right)
        else:
            equal = np.allclose(left, right, rtol=1e-12, atol=1e-10)
            if attr == "Obj":
                equal = equal and np.array_equal(left == 0, right == 0)
        if not equal:
            raise ValueError(f"APPSI and LP differ for {attr}")
    if not np.array_equal(
        (np.asarray(native.getAttr("LB")) == np.asarray(native.getAttr("UB")))[cols_a],
        (np.asarray(reference.getAttr("LB")) == np.asarray(reference.getAttr("UB")))[
            cols_b
        ],
    ):
        raise ValueError("APPSI and LP fixation patterns differ")
    left = _matrix(native)[rows_a, :][:, cols_a].tocsr()
    right = _matrix(reference)[rows_b, :][:, cols_b].tocsr()
    left.sort_indices()
    right.sort_indices()
    if not (
        np.array_equal(left.indptr, right.indptr)
        and np.array_equal(left.indices, right.indices)
        and np.allclose(left.data, right.data, rtol=1e-12, atol=1e-10)
        and math.isclose(native.ObjCon, reference.ObjCon, rel_tol=1e-12, abs_tol=1e-10)
    ):
        raise ValueError("APPSI and LP matrix or objective offset differs")


def validate_loaded_primal(model, objective_value, options):
    """Independently verify the loaded values using the scientific Pyomo model."""
    ftol = float(options.get("FeasibilityTol", 1e-6))
    itol = float(options.get("IntFeasTol", 1e-5))
    for var in model.component_data_objects(Var, active=True):
        # Pyomo may retain unused, uninitialized variables outside the native model.
        if var.value is None and not var.fixed:
            continue
        if var.value is None:
            raise ValueError(f"Uninitialized fixed variable: {var.name}")
        x = float(var.value)
        lb, ub = var.bounds
        if (
            not math.isfinite(x)
            or (lb is not None and x < lb - ftol)
            or (ub is not None and x > ub + ftol)
            or (var.is_integer() and abs(x - round(x)) > itol)
        ):
            raise ValueError(f"Invalid local primal variable: {var.name}")
    for con in model.component_data_objects(Constraint, active=True):
        lb, body, ub = con.to_bounded_expression(evaluate_bounds=True)
        evaluated = value(body)
        if evaluated is None:
            raise ValueError(f"Uninitialized local primal constraint: {con.name}")
        x = float(evaluated)
        if (
            not math.isfinite(x)
            or (lb is not None and x < lb - ftol)
            or (ub is not None and x > ub + ftol)
        ):
            raise ValueError(f"Invalid local primal constraint: {con.name}")
    objective = next(model.component_data_objects(Objective, active=True))
    evaluated = value(objective)
    if evaluated is None or not math.isclose(
        float(evaluated), objective_value, rel_tol=1e-8, abs_tol=0.01
    ):
        raise ValueError("Local primal objective disagrees with Pyomo")


class LocalAppsi:
    """Own one native session and optionally compare before actual optimization."""

    def __init__(self, mode: str, candidates: tuple[str, ...]):
        from pyomo.contrib.appsi.solvers import Gurobi

        self.solver = Gurobi()
        self.solver.config.symbolic_solver_labels = True
        self.mode = mode
        self.sample = (
            sample_candidates(candidates) if mode == "sampled" else frozenset()
        )
        self.model = None
        self.native = None
        self.timings: dict[str, float] = {}

    def close(self):
        if self.native is not None:
            self.native.dispose()
            self.native = None
        self.model = None

    def prepare(self, model, candidate: str, *, checkpoint: bool):
        self.timings = {}
        tick = perf_counter()
        if self.model is not model:
            self.close()
            self.solver.set_instance(model)
            self.model = model
            self.native = self.solver._solver_model
        else:
            self.solver.update()
        self.solver._update_gurobi_model()
        native = self.native
        if native is None or native is not self.solver._solver_model:
            raise RuntimeError("APPSI lost the local EHDO model")
        _require_linear(native)
        self.timings["synchronization_s"] = perf_counter() - tick
        if self.mode == "strict" or candidate in self.sample:
            tick = perf_counter()
            self.verify(model)
            self.timings["verification_s"] = perf_counter() - tick
        if checkpoint:
            tick = perf_counter()
            identity = native_checkpoint_identity(native)
            self.timings["checkpoint_identity_s"] = perf_counter() - tick
            return identity
        return None

    def verify(self, model):
        import gurobipy as gp

        with TemporaryDirectory(prefix="ehdo-appsi-check-") as directory:
            path = Path(directory) / "reference.lp"
            _, sid = model.write(str(path), io_options={"symbolic_solver_labels": True})
            model.solutions.symbol_map.pop(sid)
            names = {
                var.index: self.solver.symbol_map.byObject[key]
                for key, var in self.solver._pyomo_var_to_solver_var_map.items()
            }
            native = self.native
            if native is None:
                raise RuntimeError("No synchronized model for the reference comparison")
            with gp.read(str(path)) as reference:
                compare_linear_models(
                    native, reference, [names[i] for i in range(native.NumVars)]
                )

    def solve(self, model, options, logfile):
        native = self.native
        if native is None or self.model is not model:
            raise RuntimeError("Local EHDO model was not prepared")
        native.reset(1)
        native.resetParams()
        native.setParam("LogFile", str(logfile))
        native.setParam("LogToConsole", 0)
        for key, value_ in options.items():
            native.setParam(key, value_)
        native.optimize()
        status = native.Status
        terms = {
            2: TerminationCondition.optimal,
            3: TerminationCondition.infeasible,
            7: TerminationCondition.maxIterations,
            8: TerminationCondition.maxIterations,
            9: TerminationCondition.maxTimeLimit,
            15: TerminationCondition.other,
        }
        result = SolverResults()
        result.solver.status = (
            SolverStatus.ok if status in terms else SolverStatus.error
        )
        result.solver.termination_condition = terms.get(
            status, TerminationCondition.unknown
        )
        result.solver.termination_message = (
            "User specified an objective limit (USER_OBJ_LIMIT)"
            if status == 15
            else f"Gurobi status {status}"
        )
        result.solver.time = native.Runtime
        if status in terms and status != 3:
            bound = native.ObjBound
            if math.isfinite(bound) and abs(bound) < 1e100:
                result.problem.lower_bound = bound
            if native.SolCount:
                tick = perf_counter()
                # Prevent omitted native variables from inheriting an old candidate value.
                for var in model.component_data_objects(Var, active=True):
                    if not var.fixed:
                        var.set_value(None)
                self.solver.load_vars()
                objective = native.ObjVal
                if not math.isfinite(objective) or bound > objective + 0.01:
                    raise ValueError("Invalid local Gurobi objective or bound")
                validate_loaded_primal(model, objective, options)
                cast(SolutionSet, result.solution).add()
                self.timings["primal_validation_s"] = perf_counter() - tick
        return result
