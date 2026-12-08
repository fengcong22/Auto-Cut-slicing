import pytest

from auto_cut_slicing import runtime
from auto_cut_slicing.errors import SlicingError
from auto_cut_slicing.io import read_json


@pytest.fixture
def isolated_repository(tmp_path, monkeypatch):
    monkeypatch.setattr(runtime, "REPOSITORY_ROOT", tmp_path)
    for name in runtime.ASR_CREDENTIAL_VARIABLES:
        monkeypatch.delenv(name, raising=False)
    return tmp_path


def _capture_worker(monkeypatch):
    captured = {}

    def worker(action, payload_path, result_path):
        captured["action"] = action
        captured["payload"] = read_json(payload_path)
        return {"schema_version": 1, "words": []}

    monkeypatch.setattr(runtime, "run_worker", worker)
    return captured


def test_missing_asr_credentials_fail_before_the_worker_with_the_expected_path(
    isolated_repository, tmp_path, monkeypatch
):
    source = tmp_path / "source.mp4"
    source.write_bytes(b"video")
    captured = _capture_worker(monkeypatch)

    with pytest.raises(SlicingError, match=r"volc-asr\.env"):
        runtime.transcribe_source(source, tmp_path / "out" / "alignment.json")

    assert captured == {}
    assert not (tmp_path / "out" / "alignment.json").exists()


def test_vendored_runtime_env_file_is_not_a_credential_source(isolated_repository, monkeypatch):
    vendored = isolated_repository / "vendor" / "auto-cut-lite"
    vendored.mkdir(parents=True)
    (vendored / ".env").write_text("VOLC_ASR_API_KEY=stale\n", encoding="utf-8")

    with pytest.raises(SlicingError, match="ASR credentials are not configured"):
        runtime.asr_env_path()


def test_repository_local_credentials_are_passed_to_the_worker(
    isolated_repository, tmp_path, monkeypatch
):
    credentials = isolated_repository / ".local" / "volc-asr.env"
    credentials.parent.mkdir()
    credentials.write_text("VOLC_ASR_API_KEY=placeholder\n", encoding="utf-8")
    source = tmp_path / "source.mp4"
    source.write_bytes(b"video")
    captured = _capture_worker(monkeypatch)

    runtime.transcribe_source(source, tmp_path / "alignment.json")

    assert captured["action"] == "transcribe"
    assert captured["payload"]["env_path"] == str(credentials.resolve())


def test_environment_credentials_keep_the_repository_default_path(isolated_repository, monkeypatch):
    monkeypatch.setenv("VOLC_ASR_API_KEY", "placeholder")

    assert runtime.asr_env_path() == (isolated_repository / ".local" / "volc-asr.env").resolve()


def test_explicit_credential_file_must_exist(isolated_repository, tmp_path):
    with pytest.raises(SlicingError, match="ASR credential file is missing"):
        runtime.asr_env_path(tmp_path / "absent.env")

    present = tmp_path / "custom.env"
    present.write_text("VOLC_ASR_API_KEY=placeholder\n", encoding="utf-8")
    assert runtime.asr_env_path(present) == present.resolve()
