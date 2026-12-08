"""Vendored Auto-Cut runtime: identity, verification, and the worker boundary."""

import subprocess
import sys
from pathlib import Path

from .errors import SlicingError
from .io import read_json

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
RUNTIME_RELATIVE = Path("vendor") / "auto-cut-lite"
MANIFEST_NAME = "VENDOR.json"

# Files whose absence breaks draft writing or transcription outright. The
# self-locating contract is scripts/jy_wrapper.py plus scripts/vendor under it;
# both are listed here so a half-copied runtime fails loudly instead of degrading.
REQUIRED_INTERFACES = (
    "scripts/jy_wrapper.py",
    "scripts/utils/env_setup.py",
    "scripts/vendor/pyJianYingDraft/__init__.py",
    "scripts/vendor/pyJianYingDraft/assets/draft_content_template.json",
    "scripts/vendor/pyJianYingDraft/assets/draft_meta_info.json",
    "audio_sound/volc_asr.py",
)


def runtime_root(config_path=None) -> Path:
    """Resolve the vendored runtime root; an explicit config file may override it."""
    if config_path:
        value = read_json(Path(config_path).expanduser().resolve())
        if isinstance(value, dict) and value.get("runtime_root"):
            return Path(value["runtime_root"]).expanduser().resolve()
    return (REPOSITORY_ROOT / RUNTIME_RELATIVE).resolve()


def verify_runtime(config_path=None) -> dict:
    root = runtime_root(config_path)
    if not root.is_dir():
        raise SlicingError(f"Vendored runtime is missing: {root}")
    manifest_path = root / MANIFEST_NAME
    if not manifest_path.is_file():
        raise SlicingError(f"Vendored runtime manifest is missing: {manifest_path}")
    manifest = read_json(manifest_path)
    if not isinstance(manifest, dict) or manifest.get("repository") != "auto-cut-lite":
        raise SlicingError("Vendored runtime manifest is not the expected Auto-Cut Lite snapshot")
    if manifest.get("mode") != "vendored" or not manifest.get("revision"):
        raise SlicingError("Vendored runtime manifest must pin a revision")
    missing = [name for name in REQUIRED_INTERFACES if not (root / name).is_file()]
    if missing:
        raise SlicingError(
            "Vendored runtime is incomplete; missing " + ", ".join(sorted(missing))
        )
    return {
        "status": "pass",
        "repository": "auto-cut-lite",
        "mode": "vendored",
        "revision": manifest["revision"],
        "vendored_at": manifest.get("vendored_at"),
        "runtime_root": str(root),
        "runtime_python": sys.executable,
    }


def _run(command, root) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            command,
            cwd=root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError as exc:
        raise SlicingError(f"Cannot execute the vendored runtime: {exc}") from exc


def run_worker(action, payload_path, result_path) -> dict:
    receipt = verify_runtime()
    worker = REPOSITORY_ROOT / "auto_cut_slicing" / "draft_worker.py"
    result_path = Path(result_path).resolve()
    if result_path.exists():
        raise SlicingError("Worker result destination already exists")
    # Ignore ambient PYTHONPATH and user site customization. The worker injects
    # only the three vendored roots; bytecode caches stay out of the source tree.
    command = [
        sys.executable,
        "-I",
        "-B",
        "-X",
        f"pycache_prefix={result_path.parent / 'worker-bytecode'}",
        str(worker),
        "--action",
        action,
        "--payload",
        str(Path(payload_path).resolve()),
        "--result",
        str(result_path),
    ]
    completed = _run(command, receipt["runtime_root"])
    if not result_path.is_file():
        raise SlicingError(
            "Runtime worker failed before producing a result; "
            "verify the vendored runtime dependencies"
        )
    result = read_json(result_path)
    if completed.returncode or not result.get("ok"):
        raise SlicingError(result.get("error", "Runtime worker failed"))
    return result["data"]


def transcribe_source(source, output, *, env_path=None) -> dict:
    import tempfile

    from .io import file_sha256, write_json, write_new_json

    source_path = Path(source["path"] if isinstance(source, dict) else source).resolve(strict=True)
    expected_hash = source.get("sha256") if isinstance(source, dict) else None
    source_hash = file_sha256(source_path)
    if expected_hash and expected_hash != source_hash:
        raise SlicingError("Source changed before transcription")
    destination = Path(output).resolve()
    if destination.exists():
        raise SlicingError("Transcription output already exists")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".transcribe-", dir=destination.parent) as temporary:
        payload_path = write_json(
            Path(temporary) / "payload.json",
            {
                "source_path": str(source_path),
                "source_sha256": source_hash,
                "env_path": str(Path(env_path).resolve()) if env_path else None,
                "work_dir": temporary,
            },
        )
        result = run_worker("transcribe", payload_path, Path(temporary) / "result.json")
    if file_sha256(source_path) != source_hash:
        raise SlicingError("Source changed during transcription")
    write_new_json(destination, result)
    return result
