"""Reclaim disk space from caches and crash leftovers this tool writes itself.

Everything here is dry-run by default. Only the whitelisted names below are ever
considered, and only inside directories the caller names explicitly -- this module
never guesses a root, never walks a home directory and never touches source media.
"""

import os
import shutil
import time
from pathlib import Path
from typing import Any, Iterable

from .errors import SlicingError

# Evidence frame-time caches (evidence.py); keyed by source hash, safe to drop.
_FRAMETIME_ENTRY = ".frametimes-"
# Temporary work directories created next to the outputs they serve.
_STALE_DIR_PREFIXES = (
    ".slicing-stage-",
    ".slicing-render-",
    ".slicing-audio-",
    ".slicing-frame-",
    ".slicing-config-",
    ".slicing-smoke-",
    ".taskboard-",
    ".vm-plan-",
    ".vm-intent-",
    ".vm-qa-",
    ".intent-compile-",
    ".transcribe-",
    "slicing-smoke-",
)
# Half-written atomic writes that the publishing step never renamed.
_PARTIAL_FILE_PREFIXES = (".writing-", ".new-json-")
# Isolated worker bytecode root selected through PYTHONPYCACHEPREFIX.
_BYTECODE_DIR = "worker-bytecode"

SCOPES = {
    "frametimes": "源哈希解码帧时间缓存",
    "stale-temp": "中断残留的临时工作目录",
    "partial-writes": "未发布完成的半成品 JSON",
    "bytecode": "隔离 worker 的字节码缓存",
}


def _scope_members(scope: str) -> tuple[str, tuple[str, ...]]:
    """Return the entry kind ('file' or 'dir') and the prefixes a scope governs."""
    return {
        "frametimes": ("file", (_FRAMETIME_ENTRY,)),
        "stale-temp": ("dir", _STALE_DIR_PREFIXES),
        "partial-writes": ("file", _PARTIAL_FILE_PREFIXES),
        "bytecode": ("dir", (_BYTECODE_DIR,)),
    }[scope]


def _tree_size(path: Path) -> int:
    if path.is_symlink():
        return 0
    if path.is_file():
        return path.stat().st_size
    total = 0
    for parent, dirnames, filenames in os.walk(path, followlinks=False):
        for name in filenames:
            item = Path(parent) / name
            if not item.is_symlink():
                total += item.stat().st_size
        dirnames[:] = [d for d in dirnames if not (Path(parent) / d).is_symlink()]
    return total


def _tree_newest_mtime(path: Path) -> float:
    """Newest modification anywhere in the tree; a live writer keeps this recent."""
    newest = path.stat().st_mtime
    if not path.is_dir() or path.is_symlink():
        return newest
    for parent, dirnames, filenames in os.walk(path, followlinks=False):
        for name in dirnames + filenames:
            item = Path(parent) / name
            if item.is_symlink():
                continue
            try:
                newest = max(newest, item.stat().st_mtime)
            except OSError:
                continue
    return newest


def _is_named(name: str, kind: str, prefixes: Iterable[str]) -> bool:
    if not any(name.startswith(prefix) for prefix in prefixes):
        return False
    if kind != "file":
        return True
    # A frame-time cache is a hash-named JSON file, not an arbitrary prefix match.
    if name.startswith(_FRAMETIME_ENTRY):
        stem = name[len(_FRAMETIME_ENTRY):-len(".json")]
        return name.endswith(".json") and len(stem) == 16 and all(
            character in "0123456789abcdef" for character in stem
        )
    return name.endswith(".json")


def _resolve_root(path: Path) -> Path:
    root = Path(path).expanduser().resolve()
    if not root.is_dir():
        raise SlicingError(f"Cleanup target is not an existing directory: {root}")
    if root.parent == root:
        raise SlicingError("Refusing to clean a filesystem root; name the cache directory")
    if root == Path.home().resolve():
        raise SlicingError("Refusing to clean the home directory; name the cache directory")
    return root


def _collect(root: Path, scope: str, depth: int, max_depth: int) -> list[tuple[str, Path]]:
    kind, prefixes = _scope_members(scope)
    found: list[tuple[str, Path]] = []
    stack = [(root, 0)]
    while stack:
        current, level = stack.pop()
        try:
            entries = list(os.scandir(current))
        except OSError:
            continue
        for entry in entries:
            path = Path(entry.path)
            if entry.is_symlink():
                continue
            matched = _is_named(entry.name, kind, prefixes)
            if matched and (kind == "dir") == entry.is_dir(follow_symlinks=False):
                found.append((kind, path))
                continue
            if not matched and entry.is_dir(follow_symlinks=False) and level < max_depth:
                stack.append((path, level + 1))
    return found


def plan_cleanup(
    *,
    roots: Iterable[Path],
    scopes: Iterable[str],
    older_than_days: float = 0,
    max_depth: int = 3,
    now: float | None = None,
) -> list[dict[str, Any]]:
    """List cleanup candidates without touching the filesystem."""
    if max_depth < 0:
        raise SlicingError("Cleanup depth must not be negative")
    if older_than_days < 0:
        raise SlicingError("Cleanup age must not be negative")
    selected = list(scopes)
    if not selected:
        raise SlicingError("Cleanup needs at least one scope")
    unknown = [scope for scope in selected if scope not in SCOPES]
    if unknown:
        raise SlicingError(f"Unknown cleanup scope: {', '.join(unknown)}")
    if len(selected) != len(set(selected)):
        raise SlicingError("Cleanup scopes must be unique")

    cutoff = (time.time() if now is None else now) - older_than_days * 86400
    resolved: list[Path] = []
    for root in roots:
        path = _resolve_root(root)
        if path not in resolved:
            resolved.append(path)
    if not resolved:
        raise SlicingError("Cleanup needs at least one directory")

    candidates: dict[Path, dict[str, Any]] = {}
    for root in resolved:
        for scope in selected:
            for kind, path in _collect(root, scope, depth=0, max_depth=max_depth):
                if path in candidates:
                    continue
                # Never step outside the directory the user named.
                if not path.resolve().is_relative_to(root):
                    continue
                if _tree_newest_mtime(path) > cutoff:
                    continue
                candidates[path] = {
                    "kind": kind,
                    "scope": scope,
                    "path": str(path),
                    "bytes": _tree_size(path),
                }
    return sorted(candidates.values(), key=lambda row: row["path"])


def apply_cleanup(candidates: list[dict[str, Any]]) -> dict[str, Any]:
    """Delete the planned candidates and report per-path outcomes."""
    removed: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    for row in candidates:
        path = Path(row["path"])
        try:
            if row["kind"] == "dir":
                if path.is_symlink() or not path.is_dir():
                    raise SlicingError("not a plain directory any more")
                shutil.rmtree(path)
            else:
                if path.is_symlink() or not path.is_file():
                    raise SlicingError("not a plain file any more")
                path.unlink()
        except (OSError, SlicingError) as error:
            skipped.append({"path": str(path), "reason": str(error)})
            continue
        removed.append(row)
    return {
        "ok": True,
        "applied": True,
        "removed": removed,
        "skipped": skipped,
        "bytes_freed": sum(row["bytes"] for row in removed),
    }


def clean(
    *,
    roots: Iterable[Path],
    scopes: Iterable[str],
    older_than_days: float = 0,
    max_depth: int = 3,
    apply: bool = False,
    now: float | None = None,
) -> dict[str, Any]:
    candidates = plan_cleanup(
        roots=roots, scopes=scopes, older_than_days=older_than_days,
        max_depth=max_depth, now=now,
    )
    if not apply:
        return {
            "ok": True,
            "applied": False,
            "candidates": candidates,
            "would_free_bytes": sum(row["bytes"] for row in candidates),
        }
    return apply_cleanup(candidates)
