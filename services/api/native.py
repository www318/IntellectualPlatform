"""ctypes bridge to the C++ and Rust retrieval kernels in ``engines/``.

Both kernels are optional: when the shared libraries are not built the
retrieval path keeps its pure-Python implementation. ``make native`` builds
them into ``build/native/lib``; ``IPX_NATIVE_LIB_DIR`` points somewhere else and
``IPX_NATIVE_SEARCH=0`` disables the bridge entirely.

The exported C ABI is deliberately tiny and allocation-free:

* ``ipx_cosine_similarity(const float*, const float*, size_t) -> double``
* ``ipx_rrf_fuse(size_t lists, size_t entries, const uint32_t* ranks,
  const double* weights, double k, double* out)``
"""
from __future__ import annotations

import ctypes
import logging
import os
import sys
from pathlib import Path
from typing import Sequence

logger = logging.getLogger("ipx.native")

REPO_ROOT = Path(__file__).resolve().parents[2]

_COSINE_FILES = {
    "darwin": ("libipx_search.dylib",),
    "win32": ("ipx_search.dll",),
    "linux": ("libipx_search.so",),
}
_RRF_FILES = {
    "darwin": ("libipx_retrieval_core.dylib",),
    "win32": ("ipx_retrieval_core.dll",),
    "linux": ("libipx_retrieval_core.so",),
}

_state: dict[str, object] = {}


def _library_dirs() -> list[Path]:
    configured = os.getenv("IPX_NATIVE_LIB_DIR", "").strip()
    candidates = [Path(configured)] if configured else []
    candidates += [
        REPO_ROOT / "build" / "native" / "lib",
        REPO_ROOT / "build" / "native" / "cpp",
        REPO_ROOT / "engines" / "cpp-search" / "build",
        REPO_ROOT / "engines" / "rust-executor" / "target" / "release",
    ]
    return candidates


def _find(names: tuple[str, ...]) -> Path | None:
    for directory in _library_dirs():
        for name in names:
            candidate = directory / name
            if candidate.is_file():
                return candidate
    return None


def _load(names: tuple[str, ...]):
    path = _find(names)
    if path is None:
        return None, None
    try:
        return ctypes.CDLL(str(path)), path
    except OSError as error:  # pragma: no cover - platform dependent
        logger.warning("cannot load native kernel %s: %s", path, error)
        return None, None


def _disabled() -> bool:
    return os.getenv("IPX_NATIVE_SEARCH", "1").strip().lower() in {"0", "false", "off", "no"}


def _cosine_library():
    if _disabled():
        return None
    if "cosine" not in _state:
        library, path = _load(_COSINE_FILES.get(sys.platform, _COSINE_FILES["linux"]))
        if library is not None:
            library.ipx_cosine_similarity.restype = ctypes.c_double
            library.ipx_cosine_similarity.argtypes = [
                ctypes.POINTER(ctypes.c_float),
                ctypes.POINTER(ctypes.c_float),
                ctypes.c_size_t,
            ]
        _state["cosine"] = library
        _state["cosine_path"] = path
    return _state["cosine"]


def _rrf_library():
    if _disabled():
        return None
    if "rrf" not in _state:
        library, path = _load(_RRF_FILES.get(sys.platform, _RRF_FILES["linux"]))
        if library is not None:
            library.ipx_rrf_fuse.restype = None
            library.ipx_rrf_fuse.argtypes = [
                ctypes.c_size_t,
                ctypes.c_size_t,
                ctypes.POINTER(ctypes.c_uint32),
                ctypes.POINTER(ctypes.c_double),
                ctypes.c_double,
                ctypes.POINTER(ctypes.c_double),
            ]
        _state["rrf"] = library
        _state["rrf_path"] = path
    return _state["rrf"]


def reset() -> None:
    """Drop the cached handles (tests use this after switching environments)."""
    _state.clear()


def available() -> dict[str, bool]:
    """Which kernels are linked in this process."""
    return {"cosine": _cosine_library() is not None, "rrf": _rrf_library() is not None}


def paths() -> dict[str, str | None]:
    available()
    return {
        "cosine": str(_state.get("cosine_path")) if _state.get("cosine_path") else None,
        "rrf": str(_state.get("rrf_path")) if _state.get("rrf_path") else None,
    }


def cosine_similarity(left: Sequence[float], right: Sequence[float]) -> float | None:
    """Native cosine similarity, or ``None`` when the kernel is unavailable."""
    library = _cosine_library()
    if library is None or not left or len(left) != len(right):
        return None
    size = len(left)
    left_buffer = (ctypes.c_float * size)(*left)
    right_buffer = (ctypes.c_float * size)(*right)
    return float(library.ipx_cosine_similarity(left_buffer, right_buffer, size))


def rrf_fuse_scores(
    rank_matrix: Sequence[Sequence[int]], weights: Sequence[float], k: float
) -> list[float] | None:
    """Fused score per entry for a row-major matrix of one-based ranks.

    A rank of 0 means "this list did not retrieve the entry". ``None`` is
    returned when the Rust kernel is unavailable so the caller can fall back to
    the Python loop.
    """
    library = _rrf_library()
    if library is None or not rank_matrix:
        return None
    lists, entries = len(rank_matrix), len(rank_matrix[0])
    if entries == 0 or any(len(row) != entries for row in rank_matrix):
        return None
    flattened = [int(rank) for row in rank_matrix for rank in row]
    ranks = (ctypes.c_uint32 * len(flattened))(*flattened)
    factors = (ctypes.c_double * lists)(*[float(weight) for weight in weights])
    out = (ctypes.c_double * entries)()
    library.ipx_rrf_fuse(lists, entries, ranks, factors, float(k), out)
    return [float(value) for value in out]
