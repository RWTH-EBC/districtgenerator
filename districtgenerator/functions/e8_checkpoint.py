"""Transactional, opt-in checkpoints for the e8 workflow."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import stat
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4
from zipfile import ZIP_STORED, BadZipFile, ZipFile

import numpy as np

_VERSION = 1
_MAX_BYTES = 512 * 1024**2
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")


class CheckpointError(RuntimeError):
    """Checkpoint infrastructure or integrity failure."""


class CheckpointCorrupt(CheckpointError):
    """A stored generation could not be verified."""


def _json(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def fingerprint(value: Any) -> str:
    """Hash canonical JSON, with explicit boundaries between fields."""
    return hashlib.sha256(_json(value)).hexdigest()


def file_digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _name(value: str) -> str:
    if not _NAME.fullmatch(value):
        raise ValueError(f"Invalid checkpoint name: {value!r}")
    return value


def _regular(path: Path, *, directory: bool = False) -> os.stat_result:
    info = path.lstat()
    valid_type = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
    reparse = getattr(info, "st_file_attributes", 0) & 0x400
    if not valid_type or reparse or (not directory and info.st_nlink != 1):
        raise CheckpointError(f"Unsafe checkpoint path: {path}")
    return info


def _directory(path: Path) -> None:
    if path == path.parent:
        _regular(path, directory=True)
        return
    _directory(path.parent)
    try:
        path.mkdir()
    except FileExistsError:
        _regular(path, directory=True)
    else:
        _sync_directory(path.parent)


@contextmanager
def writer_lock(path: Path):
    """Lock a stable regular file without replacing its inode."""
    import fcntl

    _directory(path.parent)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        _regular(path)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise CheckpointError(f"Checkpoint writer already active: {path}") from exc
        yield
    finally:
        os.close(fd)


def _sync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _write(path: Path, data: bytes) -> None:
    with path.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())


def _encode(value: Any, arrays: dict[str, np.ndarray]) -> Any:
    if isinstance(value, np.ndarray):
        if value.dtype.kind not in "biufc":
            raise ValueError(f"Unsupported checkpoint array dtype: {value.dtype}")
        name = f"a{len(arrays)}"
        arrays[name] = value
        return ["array", name]
    if isinstance(value, np.generic):
        value = value.item()
    if type(value) in (str, int, float, bool) or value is None:
        return ["scalar", value]
    if isinstance(value, dict):
        return ["map", [[_encode(key, arrays), _encode(item, arrays)] for key, item in value.items()]]
    if isinstance(value, (tuple, list)):
        return ["tuple" if isinstance(value, tuple) else "list", [_encode(item, arrays) for item in value]]
    raise ValueError(f"Unsupported checkpoint value: {type(value).__name__}")


def _decode(node: Any, arrays: dict[str, np.ndarray]) -> Any:
    tag, value = node
    if tag == "scalar" and (type(value) in (str, int, float, bool) or value is None):
        return value
    if tag == "array":
        return arrays[value]
    if tag == "map":
        result = {_decode(key, arrays): _decode(item, arrays) for key, item in value}
        if len(result) != len(value):
            raise ValueError("Duplicate checkpoint map key")
        return result
    if tag == "list":
        return [_decode(item, arrays) for item in value]
    if tag == "tuple":
        return tuple(_decode(item, arrays) for item in value)
    raise ValueError(f"Unsupported checkpoint tag: {tag}")


def _read_arrays(path: Path) -> dict[str, np.ndarray]:
    """Bound allocation by checking stored NPY headers against archive sizes."""
    with ZipFile(path) as archive:
        members = archive.infolist()
        if (sum(item.file_size for item in members) > _MAX_BYTES
                or len({item.filename for item in members}) != len(members)):
            raise ValueError("Invalid checkpoint archive sizes")
        arrays = {}
        for item in members:
            if item.compress_type != ZIP_STORED or not re.fullmatch(r"a[0-9]+\.npy", item.filename):
                raise ValueError("Invalid checkpoint archive member")
            with archive.open(item) as stream:
                version = np.lib.format.read_magic(stream)
                if version == (1, 0):
                    shape, _, dtype = np.lib.format.read_array_header_1_0(stream)
                elif version == (2, 0):
                    shape, _, dtype = np.lib.format.read_array_header_2_0(stream)
                else:
                    raise ValueError("Unsupported NPY version")
                if (dtype.kind not in "biufc" or any(length < 0 for length in shape)
                        or math.prod(shape) * dtype.itemsize != item.file_size - stream.tell()):
                    raise ValueError("Invalid checkpoint array header")
            with archive.open(item) as stream:
                arrays[item.filename[:-4]] = np.lib.format.read_array(stream, allow_pickle=False)
        return arrays


@dataclass(frozen=True)
class StageSpec:
    """Identity of a stage, including its validated dependencies."""

    name: str
    inputs: dict[str, Any]
    configuration: dict[str, Any]
    sources: dict[str, str]
    parents: tuple[CheckpointRecord, ...] = ()

    @property
    def identity(self) -> dict[str, Any]:
        return {
            "stage": _name(self.name),
            "inputs": self.inputs,
            "configuration": self.configuration,
            "sources": self.sources,
            "parents": [
                {"stage": record.stage, "key": record.key, "payload_sha256": record.payload_sha256}
                for record in self.parents
            ],
        }

    @property
    def key(self) -> str:
        return fingerprint({"schema": _VERSION, **self.identity})


@dataclass(frozen=True)
class CheckpointRecord:
    """Verified immutable generation and its decoded payload."""

    stage: str
    key: str
    payload_sha256: str
    payload: Any


class E8CheckpointStore:
    """Publish immutable stage generations using same-filesystem renames."""

    def __init__(self, root: Path, scenario: str):
        self.root = Path(os.path.abspath(root)) / f"v{_VERSION}" / _name(scenario)
        _directory(self.root)
        self._writing = False

    @contextmanager
    def writer(self):
        with writer_lock(self.root / ".writer"):
            self._writing = True
            try:
                yield self
            finally:
                self._writing = False

    def _require_writer(self) -> None:
        if not self._writing:
            raise CheckpointError("Checkpoint publication requires the writer lock")

    def _load(self, stage: str, key: str) -> CheckpointRecord | None:
        folder = self.root / _name(stage) / _name(key)
        try:
            _regular(folder.parent, directory=True)
            _regular(folder, directory=True)
        except FileNotFoundError:
            return None
        try:
            pointer = folder / "current"
            try:
                size = _regular(pointer).st_size
            except FileNotFoundError:
                pass
            else:
                if size != 32:
                    raise ValueError("Invalid checkpoint generation pointer")
                generation = pointer.read_text(encoding="ascii")
                if not re.fullmatch(r"[a-f0-9]{32}", generation):
                    raise ValueError("Invalid checkpoint generation name")
                folder = folder / generation
                _regular(folder, directory=True)
            manifest_path = folder / "manifest.json"
            if _regular(manifest_path).st_size > _MAX_BYTES:
                raise ValueError("Oversized checkpoint manifest")
            manifest = json.loads(manifest_path.read_bytes())
            identity = manifest["identity"]
            if (manifest["schema"] != _VERSION or identity["stage"] != stage
                    or fingerprint({"schema": _VERSION, **identity}) != key):
                raise ValueError("Invalid checkpoint identity")
            for parent in identity["parents"]:
                record = self._load(parent["stage"], parent["key"])
                if record is None or record.payload_sha256 != parent["payload_sha256"]:
                    return None
            files = manifest["files"]
            if set(files) not in ({"state.json"}, {"state.json", "arrays.npz"}):
                raise ValueError("Unexpected checkpoint files")
            if not isinstance(files, dict):
                raise TypeError("Invalid checkpoint file table")
            for name, metadata in files.items():
                path = folder / name
                size = _regular(path).st_size
                if size > _MAX_BYTES or size != metadata["size"] or file_digest(path) != metadata["sha256"]:
                    raise ValueError(f"Invalid checkpoint artifact: {name}")
            arrays = _read_arrays(folder / "arrays.npz") if "arrays.npz" in files else {}
            payload = _decode(json.loads((folder / "state.json").read_bytes()), arrays)
            return CheckpointRecord(stage, key, fingerprint(files), payload)
        except (FileNotFoundError, ValueError, TypeError, KeyError, EOFError, BadZipFile) as exc:
            raise CheckpointCorrupt(f"Invalid checkpoint: {folder}") from exc

    def lookup(self, spec: StageSpec) -> CheckpointRecord | None:
        for parent in spec.parents:
            current = self._load(parent.stage, parent.key)
            if current is None or current.payload_sha256 != parent.payload_sha256:
                return None
        return self._load(spec.name, spec.key)

    def commit(self, spec: StageSpec, payload: Any, *, replace: bool = False) -> CheckpointRecord:
        self._require_writer()
        for parent in spec.parents:
            current = self._load(parent.stage, parent.key)
            if current is None or current.payload_sha256 != parent.payload_sha256:
                raise CheckpointError("Cannot commit with an invalid checkpoint parent")
        stage = self.root / _name(spec.name)
        _directory(stage)
        target = stage / spec.key
        try:
            previous = self._load(spec.name, spec.key)
        except CheckpointCorrupt:
            previous = None
        if previous is not None and not replace:
            return previous
        arrays: dict[str, np.ndarray] = {}
        state = _json(_encode(payload, arrays))
        if len(state) > _MAX_BYTES or sum(array.nbytes for array in arrays.values()) > _MAX_BYTES:
            raise ValueError("Checkpoint payload exceeds supported size")
        with tempfile.TemporaryDirectory(prefix=".staging-", dir=stage) as temporary:
            folder = Path(temporary)
            _write(folder / "state.json", state)
            names = ["state.json"]
            if arrays:
                with (folder / "arrays.npz").open("xb") as stream:
                    np.savez(stream, allow_pickle=False, **arrays)
                    stream.flush()
                    os.fsync(stream.fileno())
                names.append("arrays.npz")
            files = {
                name: {"size": (folder / name).stat().st_size, "sha256": file_digest(folder / name)}
                for name in names
            }
            manifest = _json({"schema": _VERSION, "identity": spec.identity, "files": files})
            if len(manifest) > _MAX_BYTES or any(item["size"] > _MAX_BYTES for item in files.values()):
                raise ValueError("Checkpoint artifact exceeds supported size")
            _write(folder / "manifest.json", manifest)
            _sync_directory(folder)
            if target.exists():
                generation = uuid4().hex
                folder.rename(target / generation)
                _sync_directory(target)
                with tempfile.TemporaryDirectory(prefix=".pointer-", dir=target) as pending:
                    pointer = Path(pending) / "current"
                    _write(pointer, generation.encode("ascii"))
                    pointer.replace(target / "current")
                _sync_directory(target)
            else:
                folder.rename(target)
                _sync_directory(stage)
        return CheckpointRecord(spec.name, spec.key, fingerprint(files), payload)

    def record_attempt(self, stage: str, unit: dict[str, Any], category: str, error: BaseException) -> None:
        self._require_writer()
        folder = self.root / "_attempts" / _name(stage)
        _directory(folder)
        with tempfile.TemporaryDirectory(prefix=".staging-", dir=folder) as temporary:
            path = Path(temporary) / "attempt.json"
            _write(path, _json({"schema": _VERSION, "unit": unit, "category": category,
                               "exception": type(error).__name__, "errno": getattr(error, "errno", None),
                               "timestamp_utc": datetime.now(UTC).isoformat()}))
            path.rename(folder / f"{uuid4().hex}.json")
            _sync_directory(folder)


def state_digest(value) -> str:
    """Hash the typed value tree and each array's content, dtype and shape."""
    arrays = {}
    tree = _encode(value, arrays)
    return fingerprint({
        "state": tree,
        "arrays": {
            name: {
                "dtype": array.dtype.str, "shape": array.shape,
                "sha256": hashlib.sha256(np.ascontiguousarray(array)).hexdigest(),
            }
            for name, array in arrays.items()
        },
    })


def read_artifact(path: Path) -> np.ndarray:
    _regular(path)
    return np.frombuffer(path.read_bytes(), dtype=np.uint8)


def restore_artifact(path: Path, content: np.ndarray) -> None:
    if content.dtype != np.uint8 or content.ndim != 1 or not content.size:
        raise ValueError(f"Invalid e8 artifact: {path.name}")
    _directory(path.parent)
    try:
        _regular(path)
    except FileNotFoundError:
        pass
    else:
        if file_digest(path) == hashlib.sha256(content).hexdigest():
            return
    with tempfile.TemporaryDirectory(prefix=".e8-export-", dir=path.parent) as temp:
        staged = Path(temp) / path.name
        _write(staged, content.tobytes())
        staged.replace(path)
        _sync_directory(path.parent)
