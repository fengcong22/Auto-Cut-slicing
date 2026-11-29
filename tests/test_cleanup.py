import json
import os
import time

import pytest

from auto_cut_slicing.cleanup import clean, plan_cleanup
from auto_cut_slicing.cli import main
from auto_cut_slicing.errors import SlicingError


def _touch(path, *, age_days=0.0, data=b"x" * 8):
    """Create a file or directory (by suffix) and age it with its parents."""
    if path.suffix:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    else:
        path.mkdir(parents=True, exist_ok=True)
    stamp = time.time() - age_days * 86400
    os.utime(path, (stamp, stamp))
    parent = path.parent
    while parent != parent.parent and parent.parent != parent:
        try:
            os.utime(parent, (stamp, stamp))
        except OSError:
            break
        parent = parent.parent
    return path


def test_plan_cleanup_is_a_dry_run_and_whitelists_names(tmp_path):
    cache = _touch(tmp_path / ".frametimes-0123456789abcdef.json", age_days=5)
    stale = _touch(tmp_path / ".slicing-stage-abcd" / "leftover.mp4", age_days=5)
    partial = _touch(tmp_path / ".writing-1234.json", age_days=5)
    keep = _touch(tmp_path / "final-cut.mp4")
    unrelated = _touch(tmp_path / ".frametimes-notahash.json", age_days=5)

    rows = plan_cleanup(roots=[tmp_path], scopes=["frametimes", "stale-temp", "partial-writes"])
    paths = {row["path"] for row in rows}

    assert str(cache) in paths
    assert str(stale.parent) in paths
    assert str(partial) in paths
    assert str(keep) not in paths
    assert str(unrelated) not in paths
    # A dry run never deletes anything.
    assert cache.exists() and stale.parent.exists() and partial.exists()


def test_clean_deletes_only_stale_entries_and_reports_freed_bytes(tmp_path):
    cache = _touch(tmp_path / ".frametimes-0123456789abcdef.json", age_days=10)
    fresh = _touch(tmp_path / ".frametimes-fedcba9876543210.json")
    stale = _touch(tmp_path / ".vm-plan-xyz" / "plan.json", age_days=10)
    expected = cache.stat().st_size + stale.stat().st_size

    result = clean(roots=[tmp_path], scopes=["frametimes", "stale-temp"],
                   older_than_days=1, apply=True)

    assert result["ok"] is True and result["applied"] is True
    assert result["bytes_freed"] == expected
    assert not cache.exists() and not stale.parent.exists()
    assert fresh.exists()


def test_clean_rejects_unknown_scope_and_missing_root(tmp_path):
    with pytest.raises(SlicingError):
        plan_cleanup(roots=[tmp_path / "missing"], scopes=["frametimes"])
    with pytest.raises(SlicingError):
        plan_cleanup(roots=[tmp_path], scopes=["not-a-scope"])


def test_clean_cli_defaults_to_dry_run(tmp_path, capsys):
    cache = _touch(tmp_path / ".frametimes-0123456789abcdef.json")
    size = cache.stat().st_size

    assert main(["clean", "--root", str(tmp_path)]) == 0
    response = json.loads(capsys.readouterr().out)
    assert response["applied"] is False
    assert response["would_free_bytes"] == size
    assert cache.exists()

    assert main(["clean", "--root", str(tmp_path), "--scope", "frametimes", "--apply"]) == 0
    applied = json.loads(capsys.readouterr().out)
    assert applied["applied"] is True and applied["bytes_freed"] == size
    assert not cache.exists()


def test_clean_never_escapes_the_named_root(tmp_path, capsys):
    outside = tmp_path.parent / f".frametimes-{'0' * 16}.json"
    outside.write_bytes(b"x" * 8)
    try:
        root = tmp_path / "evidence"
        root.mkdir()
        assert main(["clean", "--root", str(root), "--apply"]) == 0
        json.loads(capsys.readouterr().out)
        assert outside.exists()
    finally:
        outside.unlink()
