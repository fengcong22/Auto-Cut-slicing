"""列出或删除本仓库开发过程中留下的产物（默认只列出）。

这个脚本只管开发垃圾，不是产品行为：``.local/`` 里由调试和测试手工建立的
``pytest-*``、``test-*``、``review-*`` 目录，``tmp/`` 下的中间媒体，以及
``.pytest_cache``、``.ruff_cache``、各层 ``__pycache__``。

硬保护（任何参数都不会删）：``.local/config.json``、``.local/eval/``、
``.local/drafts-v5/``、``.local/frame-debug/`` 和仓库自身的受版本控制文件。
"""

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from auto_cut_slicing.cleanup import _tree_newest_mtime, _tree_size  # noqa: E402

PROTECTED = (
    ".local/config.json",
    ".local/eval",
    ".local/drafts-v5",
    ".local/frame-debug",
)
LOCAL_PREFIXES = ("pytest-", "test-", "review-", "pt-", "tb-", "premerge-", "skill-validation")
CACHE_NAMES = (".pytest_cache", ".ruff_cache", "__pycache__")


def _is_protected(path: Path) -> bool:
    for relative in PROTECTED:
        guard = ROOT / relative
        if path == guard or guard.is_relative_to(path) or path.is_relative_to(guard):
            return True
    return False


def _candidates(older_than_days: float, now: float) -> list[dict]:
    cutoff = now - older_than_days * 86400
    rows: list[dict] = []
    for parent in (ROOT / ".local", ROOT / "tmp"):
        if not parent.is_dir():
            continue
        for entry in sorted(parent.iterdir()):
            if entry.name == ".gitkeep" or _is_protected(entry) or entry.is_symlink():
                continue
            if parent.name == ".local" and not entry.name.startswith(LOCAL_PREFIXES):
                continue
            if _tree_newest_mtime(entry) > cutoff:
                continue
            rows.append({"path": entry, "bytes": _tree_size(entry)})
    for parent, dirnames, _ in os.walk(ROOT):
        base = Path(parent)
        if any(part in {".venv", ".git"} for part in base.relative_to(ROOT).parts):
            dirnames[:] = []
            continue
        for name in list(dirnames):
            if name in CACHE_NAMES:
                dirnames.remove(name)
                entry = base / name
                if not _is_protected(entry) and _tree_newest_mtime(entry) <= cutoff:
                    rows.append({"path": entry, "bytes": _tree_size(entry)})
    return rows


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--older-than-days", type=float, default=0)
    parser.add_argument("--apply", action="store_true", help="真正删除；不加时只输出候选清单")
    args = parser.parse_args(argv)

    rows = _candidates(args.older_than_days, time.time())
    if not args.apply:
        print(json.dumps({
            "ok": True,
            "applied": False,
            "candidates": [{"path": str(r["path"]), "bytes": r["bytes"]} for r in rows],
            "would_free_bytes": sum(r["bytes"] for r in rows),
        }, ensure_ascii=False, indent=2))
        return 0

    removed, skipped = [], []
    for row in rows:
        try:
            path = row["path"]
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()
        except OSError as error:
            skipped.append({"path": str(row["path"]), "reason": str(error)})
            continue
        removed.append({"path": str(row["path"]), "bytes": row["bytes"]})
    print(json.dumps({
        "ok": True,
        "applied": True,
        "removed": removed,
        "skipped": skipped,
        "bytes_freed": sum(r["bytes"] for r in removed),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
