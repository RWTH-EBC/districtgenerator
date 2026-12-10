"""Opt-in EHDO client boundary for a host-approved persistent solver transport."""

import hashlib
import json
import math
from collections.abc import Callable, Mapping
from contextlib import contextmanager
from contextvars import ContextVar

from pyomo.common.collections import ComponentMap
from pyomo.core import Constraint, Objective, Var, minimize, value
from pyomo.core.expr.symbol_map import SymbolMap
from pyomo.repn import generate_standard_repn

from districtgenerator.functions.solver_environment import persistent_remote_enabled

PersistentSolve = Callable[..., object | None]
_provider: ContextVar[PersistentSolve | None] = ContextVar(
    "ehdo_persistent_provider", default=None
)


@contextmanager
def approved_provider(provider: PersistentSolve):
    """Bind the host-installed provider for this application run."""
    token = _provider.set(provider)
    try:
        yield
    finally:
        _provider.reset(token)


def solve_candidate(solver, model, options, context):
    """Use the optional route only when legacy evidence handling is inactive."""
    provider = _provider.get()
    if (
        provider is None
        or not persistent_remote_enabled()
        or context.checkpoint is not None
    ):
        return None
    return provider(solver, model, options, context)


def digest(payload) -> str:
    """Hash canonical protocol data with strict finite JSON numbers."""
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def model_identity(model) -> tuple[str, SymbolMap]:
    """Hash the evaluated linear minimization model without writing an LP."""
    from pyomo.core import SOSConstraint

    if next(model.component_data_objects(SOSConstraint, active=True), None) is not None:
        raise ValueError("SOS is outside the approved persistent EHDO model domain")
    hash_ = hashlib.sha256(b"districtgenerator-ehdo-linear-v1\n")

    def add(row):
        hash_.update(json.dumps(row, separators=(",", ":"), allow_nan=False).encode())
        hash_.update(b"\n")

    def number(obj):
        evaluated = value(obj)
        if evaluated is None:
            raise ValueError("Missing coefficient or bound")
        result = float(evaluated)
        if not math.isfinite(result):
            raise ValueError("Nonfinite coefficient or bound")
        return result or 0.0

    def bound(obj):
        return None if obj is None else number(obj)

    identifiers = ComponentMap()
    symbols = SymbolMap()
    for var in model.component_data_objects(Var, active=True, sort=True):
        name = var.name
        identifiers[var] = len(identifiers)
        symbols.addSymbol(var, name)
        kind = "B" if var.is_binary() else "I" if var.is_integer() else "C"
        if kind == "C" and not var.is_continuous():
            raise ValueError("Unsupported variable domain")
        add(
            [
                "v",
                name,
                kind,
                bound(var.lb),
                bound(var.ub),
                var.fixed,
                number(var) if var.fixed else None,
            ]
        )

    def expression(expr):
        repn = generate_standard_repn(expr, compute_values=True)
        if repn is None or (not repn.is_linear() and not repn.is_constant()):
            raise ValueError("Nonlinear model outside the persistent EHDO domain")
        terms = [
            (identifiers[var], coefficient)
            for var, coef in zip(repn.linear_vars, repn.linear_coefs, strict=True)
            if (coefficient := number(coef))
        ]
        terms.sort()
        return [number(repn.constant), terms]

    for con in model.component_data_objects(Constraint, active=True, sort=True):
        lower, body, upper = con.to_bounded_expression(evaluate_bounds=True)
        add(["r", con.name, bound(lower), bound(upper), expression(body)])

    objectives = list(model.component_data_objects(Objective, active=True))
    if len(objectives) != 1 or objectives[0].sense != minimize:
        raise ValueError("Expected one minimization objective")
    symbols.addSymbol(objectives[0], objectives[0].name)
    add(["o", objectives[0].name, expression(objectives[0].expr)])
    return hash_.hexdigest(), symbols


def read_scientific_evidence(validate_primal, model, symbols, raw: Mapping, options):
    """Apply the existing remote result conversion and full primal validation."""
    status = raw["status"]
    if (
        type(status) is not int
        or status not in (2, 3, 9, 15)
        or raw["model_sense"] != 1
    ):
        raise ValueError("Untrusted persistent solver status or objective sense")
    bound = raw["objective_bound"]
    count = raw["solution_count"]
    if type(count) is not int or count < 0:
        raise ValueError("Invalid solution count")
    if status == 3:
        if bound is not None or count:
            raise ValueError("Inconsistent infeasibility evidence")
    elif type(bound) not in (int, float) or not abs(bound) < 1e100:
        raise ValueError("Missing or invalid global lower bound")
    if count:
        objective = raw["objective"]
        if type(objective) not in (int, float) or not math.isfinite(objective):
            raise ValueError("Invalid primal objective")
        if bound > objective + 0.01:
            raise ValueError("Global lower bound exceeds the primal objective")
        validate_primal(model, raw, symbols, options)
    elif status == 2:
        raise ValueError("Optimal result has no primal")
    elif raw["objective"] is not None or raw["variables"]:
        raise ValueError("Primal data contradict the solution count")
    return raw
