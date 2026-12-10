"""Optional adapter binding for an externally managed Gurobi environment."""

import os
from importlib import import_module
from importlib.util import find_spec
from pathlib import Path

_ADAPTER = "dg_remote_solver"


def remote_enabled() -> bool:
    """Return whether this run explicitly requests remote Gurobi."""
    return os.environ.get("DG_REMOTE_GUROBI") == "1"


def persistent_remote_enabled() -> bool:
    """Return whether the existing fresh-only provider may handle this run."""
    return (
        remote_enabled()
        and os.environ.get("DG_EHDO_PERSISTENT") == "1"
        and not os.environ.get("DG_SOLVER_REPLAY_MANIFEST")
    )


def remote_adapter_path() -> Path | None:
    """Locate the adapter for checkpoint identity without importing it."""
    if not remote_enabled():
        return None
    spec = find_spec(_ADAPTER)
    return Path(spec.origin) if spec is not None and spec.origin else None


def create_remote_solver():
    """Load the operator-provided adapter only after explicit selection."""
    try:
        adapter = import_module(_ADAPTER)
    except ModuleNotFoundError as error:
        if error.name != _ADAPTER:
            raise
        raise RuntimeError(
            "DG_REMOTE_GUROBI=1 requires the external dg_remote_solver adapter. "
            "Disable DG_REMOTE_GUROBI to use local Gurobi."
        ) from error
    solver = adapter.RemoteGurobiSolver()
    solver.available()
    return solver
