"""VM/PMO v3: AI edit intent planning on synthetic media and synthetic ASR.

The synthetic ASR and the hand-written intent stand in for the live ASR service and the AI
step. They verify deterministic mechanics only, not recognition accuracy or AI judgement.
"""

import copy
import hashlib
import json
import shutil
import subprocess
from pathlib import Path

import pytest

from auto_cut_slicing import vm_pmo
from auto_cut_slicing.io import file_sha256, read_json, write_json
from auto_cut_slicing.media import describe_source

ROOT = Path(__file__).resolve().parents[1]
RAW = "0:00-0:05.60，删掉第二遍的“我们再看一下”"
RANGE = "0:00-0:05.60"
UTTERANCES = [
    ("我们开始。", [("我们", 0.2, 0.5), ("开始", 0.5, 0.9)]),
    ("我们再看一下这个实验。", [("我们", 1.2, 1.4), ("再看一下", 1.4, 1.9), ("这个", 1.9, 2.1),
                                ("实验", 2.1, 2.5)]),
    ("然后我们再看一下结果。", [("然后", 3.0, 3.3), ("我们", 3.3, 3.5), ("再看一下", 3.5, 4.0),
                                ("结果", 4.0, 4.4)]),
    ("最后总结。", [("最后", 4.9, 5.2), ("总结", 5.2, 5.6)]),
]
_TONE = "0.5*sin(2*PI*500*t)*(" + "+".join(
    f"between(t,{a},{b})" for _, rows in UTTERANCES for _t, a, b in rows) + ")"


def _alignment(sha):
    return {
        "schema_version": 1, "source_sha256": sha, "provider": "synthetic-fixture",
        "model": "synthetic-fixture", "adapter": "synthetic-fixture",
        "words": [{"text": t, "start": a, "end": b} for _, rows in UTTERANCES for t, a, b in rows],
        "utterances": [{"text": text, "words": [{"text": t, "start": a, "end": b} for t, a, b in rows]}
                       for text, rows in UTTERANCES],
    }


@pytest.fixture
def v3(tmp_path, monkeypatch):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("FFmpeg required for VM/PMO media contract")
    source = tmp_path / "source.mp4"
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=320x180:rate=25:duration=6",
        "-f", "lavfi", "-i", f"aevalsrc='{_TONE}':s=48000:d=6",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac",
        "-shortest", str(source)], check=True, capture_output=True)
    descriptor = describe_source(source)
    manifest = ROOT / "PACKAGE-MANIFEST.json"
    calls = []

    def transcribe(source_descriptor, output, *, config=None, env_path=None):
        calls.append(source_descriptor["path"])
        assert source_descriptor["sha256"] == descriptor["sha256"]
        return write_json(output, _alignment(descriptor["sha256"]))

    monkeypatch.setattr(vm_pmo, "transcribe_source", transcribe)
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    input_data = {
        "protocol": "vm_pmo_review_video", "schema_version": 3, "planning_mode": "ai_intent",
        "ai_session": {"agent": "codex", "model": "test-model", "session_id": "session-1"},
        "package": {"alias": "slicing", "name": "auto-cut-slicing",
                    "version": json.loads(manifest.read_text(encoding="utf-8"))["version"],
                    "manifest_sha256": file_sha256(manifest)},
        "binding": {"task_id": "task-1", "run_id": "run-1", "subject_key": "subject-1",
                    "config_version": "config-1", "stage_id": "initial", "event_id": "event-1"},
        "record": {"base_token": "base-1", "table_id": "table-1", "record_id": "record-1"},
        "review_round": {"round_id": "round-1", "input_snapshot_id": "snapshot-1", "parent": None},
        "source": {"source_id": "source-1", "timeline_basis": "vm_original", "vmid": "vm-1",
                   "sha256": descriptor["sha256"], "bytes": source.stat().st_size,
                   "duration_ms": round(descriptor["duration_us"] / 1000)},
        "instructions": [{"instruction_id": "instruction-1", "source_field_id": "field-1",
                          "raw_text": RAW, "timeline_basis": "vm_original",
                          "applicability": "current_round"}],
        "output_profile": {"id": "review_mp4_v1", "width": 1920, "height": 1080, "fps": 25,
                           "audio": "preserve"},
        "delivery_target": {"attachment_field_id": "attachment-1"},
    }
    context = {
        "protocol": "vm_pmo_review_video", "schema_version": 3, "input_sha256": "0" * 64,
        "run_dir": str(run_dir), "source_path": str(source),
        "plan_path": str(run_dir / "plan.json"),
        "plan_result_path": str(run_dir / "plan-result.json"),
        "result_path": str(run_dir / "result.json"), "output_path": str(run_dir / "review.mp4"),
        "evidence_dir": str(run_dir / "evidence"),
        "intent_context_path": str(run_dir / "intent-context.json"),
        "intent_path": str(run_dir / "edit-intent.json"),
        "analyze_result_path": str(run_dir / "analyze-result.json"),
        "qa_path": str(run_dir / "qa.json"), "qa_review_path": str(run_dir / "qa-review.json"),
    }
    case = {"run_dir": run_dir, "input": input_data, "context": context, "calls": calls,
            "descriptor": descriptor, "input_path": run_dir / "input.json",
            "context_path": run_dir / "execution-context.json"}
    save(case)
    return case


def save(case):
    write_json(case["input_path"], case["input"])
    case["context"]["input_sha256"] = file_sha256(case["input_path"])
    write_json(case["context_path"], case["context"])


def plan(case):
    return vm_pmo.plan_command(case["input_path"], case["context_path"])


def analyze(case):
    return vm_pmo.analyze_command(case["input_path"], case["context_path"])


def _span(raw, text, start=0):
    index = raw.index(text, start)
    return {"instruction_id": "instruction-1", "start": index, "end": index + len(text)}


def _anchor(raw, text, us):
    return {"ref": "user_anchor", "value_us": us, "span": _span(raw, text)}


def intent(case, raw=RAW, *, delete=True, end=None):
    """The intent an AI would write for RAW: keep 0-5.6 s, drop the second repetition."""
    alignment_sha = file_sha256(case["run_dir"] / "alignment.words.json")
    clip_span = _span(raw, RANGE)
    coverage = [{"span": clip_span, "quote": RANGE, "disposition": "operation",
                 "intent_ids": ["clip-1"], "reason": "保留范围"}]
    operations = []
    if delete:
        delete_span = _span(raw, "删掉第二遍的“我们再看一下”")
        coverage.append({"span": delete_span, "quote": "删掉第二遍的“我们再看一下”",
                         "disposition": "operation", "intent_ids": ["del-1"],
                         "reason": "第二次出现，音画同删"})
        operations.append({
            "intent_id": "del-1", "kind": "delete_phrase", "covers": [delete_span],
            "rationale": "第二遍",
            "phrase": {
                "source_id": "source-1", "alignment_sha256": alignment_sha,
                "first_index": 7, "last_index": 8, "text": "我们再看一下",
                "selection": {
                    "method": "user_ordinal", "scope_start_us": 0, "scope_end_us": 5_600_000,
                    "candidates": [
                        {"first_index": 2, "last_index": 3, "start_us": 1_200_000, "end_us": 1_900_000},
                        {"first_index": 7, "last_index": 8, "start_us": 3_300_000, "end_us": 4_000_000},
                    ],
                    "evidence_id": None, "ordinal": 2, "ordinal_span": _span(raw, "第二遍"),
                },
            }})
    return {
        "schema": "auto-cut-slicing/edit-intent", "schema_version": 1, "status": "proposed",
        "author": {"kind": "ai", "agent": "codex", "model": "test-model", "session_id": "session-1"},
        "bindings": {
            "timeline_basis": "vm_original",
            "sources": [{"source_id": "source-1", "sha256": case["descriptor"]["sha256"],
                         "duration_us": case["descriptor"]["duration_us"],
                         "alignment_sha256": alignment_sha}],
            "evidence_manifest_sha256": file_sha256(case["run_dir"] / "evidence" / "manifest.json"),
        },
        "instructions": [{"instruction_id": "instruction-1", "raw_text": raw,
                          "raw_text_sha256": hashlib.sha256(raw.encode()).hexdigest()}],
        "coverage": coverage,
        "outputs": [{"output_id": "review", "clips": [{
            "intent_id": "clip-1", "source_id": "source-1", "covers": [clip_span],
            "start": {"mode": "time", "at": _anchor(raw, "0:00", 0)},
            "end": {"mode": "time", "at": end or _anchor(raw, "0:05.60", 5_600_000)},
            "operations": operations, "must_keep": [], "rationale": "test"}]}],
        "blockers": [],
    }


def write_intent(case, value):
    return write_json(case["context"]["intent_path"], value)


def test_analyze_binds_asr_context_and_full_transcript_once(v3):
    result = analyze(v3)
    assert result["status"] == "ready", result["error"]
    assert result["planning_mode"] == "ai_intent"
    context = read_json(v3["context"]["intent_context_path"])
    assert context["instructions"] == [{"instruction_id": "instruction-1", "raw_text": RAW}]
    assert context["timeline_basis"] == "vm_original"
    assert context["evidence_dir"] == "evidence"
    manifest = read_json(v3["run_dir"] / "evidence" / "manifest.json")
    assert [row["evidence_id"] for row in manifest["entries"]] == ["transcript-full"]
    assert result["evidence_manifest_sha256"] == file_sha256(v3["run_dir"] / "evidence" / "manifest.json")
    assert analyze(v3) == result
    assert len(v3["calls"]) == 1


def test_ai_intent_plans_renders_and_runs_qa(v3):
    assert analyze(v3)["status"] == "ready"
    write_intent(v3, intent(v3))
    receipt = plan(v3)
    assert receipt["status"] == "ready", receipt
    assert receipt["planning_mode"] == "ai_intent"
    assert receipt["intent_sha256"] == file_sha256(v3["context"]["intent_path"])
    assert receipt["blockers"] == []
    assert [row["disposition"] for row in receipt["coverage"]] == ["operation", "operation"]
    saved = read_json(v3["context"]["plan_path"])
    assert saved["rule_cross_check"] == "not_applicable"
    assert saved["ai_session"]["session_id"] == "session-1"
    deletion = next(row for row in saved["operations"] if row["kind"] == "word")
    assert (deletion["intent_id"], deletion["source_start_us"], deletion["source_end_us"]) == (
        "del-1", 3_300_000, 4_000_000)
    assert saved["expected_duration_ms"] == 4_900
    assert saved["instruction_results"][0]["segments"] == [row["segment_id"] for row in saved["segments"]]
    assert plan(v3) == receipt

    rendered = vm_pmo.render_command(v3["input_path"], v3["context_path"], Path(v3["context"]["plan_path"]))
    assert rendered["status"] == "rendered", rendered["error"]
    assert rendered["artifacts"][0]["duration_ms"] == 4_900

    checked = vm_pmo.qa_command(v3["input_path"], v3["context_path"])
    assert checked["status"] == "checked", checked["error"]
    report = read_json(v3["context"]["qa_path"])
    assert checked["qa_sha256"] == file_sha256(v3["context"]["qa_path"])
    statuses = {row["kind"]: row["status"] for row in report["checks"]}
    assert statuses["coverage_complete"] == statuses["operation_compiled"] == "passed"
    assert statuses["unlisted_change"] == statuses["duration_match"] == "passed"
    assert report["bindings"]["plan_sha256"] == file_sha256(v3["context"]["plan_path"])
    assert report["bindings"]["output_sha256"] == rendered["artifacts"][0]["sha256"]
    assert read_json(v3["run_dir"] / "qa-result.json") == checked
    assert vm_pmo.qa_command(v3["input_path"], v3["context_path"]) == checked


def test_plan_requires_analysis_then_intent(v3):
    first = plan(v3)
    assert (first["status"], first["error"]["code"]) == ("blocked", "ANALYSIS_REQUIRED")
    assert first["instruction_results"][0]["raw_text"] == RAW
    assert not Path(v3["context"]["plan_path"]).exists()


def test_missing_intent_blocks_without_plan(v3):
    analyze(v3)
    receipt = plan(v3)
    assert (receipt["status"], receipt["error"]["code"]) == ("blocked", "INTENT_MISSING")
    assert receipt["intent_sha256"] is None
    assert receipt["blockers"] == [receipt["error"]]
    assert not Path(v3["context"]["plan_path"]).exists()


def test_blocked_intent_keeps_ai_blockers(v3):
    analyze(v3)
    value = intent(v3)
    value["status"] = "blocked"
    value["coverage"][1]["disposition"] = "ambiguous"
    value["coverage"][1]["intent_ids"] = []
    value["outputs"][0]["clips"][0]["operations"] = []
    value["blockers"] = [{"code": "INTENT_NEEDS_USER_DECISION", "spans": [value["coverage"][1]["span"]],
                          "message": "两处都可能是要删的那一遍", "missing_evidence": [], "candidates": []}]
    write_intent(v3, value)
    receipt = plan(v3)
    assert (receipt["status"], receipt["error"]["code"]) == ("blocked", "INTENT_BLOCKED"), receipt
    assert receipt["blockers"][0]["code"] == "INTENT_NEEDS_USER_DECISION"
    assert receipt["intent_sha256"] == file_sha256(v3["context"]["intent_path"])


def test_invalid_intent_reports_validator_rules(v3):
    analyze(v3)
    value = intent(v3)
    value["instructions"][0]["raw_text"] = RAW + "。"
    write_intent(v3, value)
    receipt = plan(v3)
    assert (receipt["status"], receipt["error"]["code"]) == ("blocked", "INTENT_INVALID")
    assert "V02" in {row["rule"] for row in receipt["blockers"]}


def test_rule_parser_cross_check_agrees(v3):
    v3["input"]["instructions"][0]["raw_text"] = RANGE
    save(v3)
    analyze(v3)
    write_intent(v3, intent(v3, RANGE, delete=False))
    assert plan(v3)["status"] == "ready"
    assert read_json(v3["context"]["plan_path"])["rule_cross_check"] == "agreed"


def _segment(start_us, end_us, effects=()):
    """A plan output in the engine's own shape: segments are objects, not tuples."""
    return {"duration_us": end_us - start_us,
            "segments": [{"id": "keep-1", "clip_id": "clip-1", "source_id": "source-1",
                          "source_start_us": start_us, "duration_us": end_us - start_us,
                          "target_start_us": 0}],
            "effects": list(effects)}


def test_rule_parser_disagreement_blocks(v3):
    """The two readings cut different words, so the run stops for a human to choose."""
    v3["input"]["instructions"][0]["raw_text"] = RANGE
    save(v3)
    analyze(v3)
    # The fixed patterns stop at 5.60 s; this ends after the whole next sentence instead.
    end = {"ref": "word_edge", "value_us": 6_000_000, "source_id": "source-1",
           "alignment_sha256": file_sha256(v3["run_dir"] / "alignment.words.json"),
           "index": 9, "edge": "end", "text": "总结"}
    value = intent(v3, RANGE, delete=False, end=end)
    value["outputs"][0]["clips"][0]["end"] = {"mode": "time", "at": end}
    write_intent(v3, value)
    receipt = plan(v3)
    assert receipt["status"] == "blocked"
    assert not Path(v3["context"]["plan_path"]).exists()


def test_rule_parser_boundary_inside_silence_agrees(v3):
    """A boundary placed in the pause around the same words is the same cut.

    The fixed patterns put a written time on the clock; the AI puts it on word timing. When no word
    starts between the two boundaries, the longer one only adds silence."""
    v3["input"]["instructions"][0]["raw_text"] = RANGE
    save(v3)
    analyze(v3)
    alignment = vm_pmo.load_alignment(v3["run_dir"] / "alignment.words.json", v3["descriptor"])
    # "最后" starts at 4.90 s, so 5.60 s and 5.90 s both sit inside the pause after "总结".
    rule, ai = _segment(0, 5_600_000), _segment(0, 5_900_000)
    assert vm_pmo._same_cut(rule, ai, alignment)
    # The same gap, but the AI runs past a word that starts inside it ("最后" at 4.90 s).
    assert not vm_pmo._same_cut(_segment(0, 4_500_000), _segment(0, 5_600_000), alignment)
    # Starts are compared by the words they keep: 0 s and 0.20 s both open on the first "我们".
    assert vm_pmo._same_cut(_segment(200_000, 5_600_000), _segment(0, 5_600_000), alignment)
    # The written start 0.30 s lands inside "我们" (0.20-0.50 s); the AI opening on its first sound
    # keeps the same word, as the editing standards ask.
    assert vm_pmo._same_cut(_segment(300_000, 5_600_000), _segment(200_000, 5_600_000), alignment)
    # A start inside "开始" against one before "我们": "我们" ends between them, so the AI keeps a word
    # the fixed patterns drop.
    assert not vm_pmo._same_cut(_segment(600_000, 5_600_000), _segment(200_000, 5_600_000), alignment)


def test_rule_parser_start_difference_is_bounded():
    """Silence alone does not let the starts drift apart by more than the start tolerance."""
    alignment = {"words": [{"text": "好", "start_us": 10_000_000, "end_us": 10_300_000}]}
    assert vm_pmo._same_cut(_segment(9_200_000, 11_000_000), _segment(9_900_000, 11_000_000), alignment)
    assert not vm_pmo._same_cut(_segment(8_000_000, 11_000_000), _segment(9_900_000, 11_000_000),
                                alignment)


def test_standard_clean_cut_in_freeze_is_not_a_feedback_difference():
    """The fixed patterns never add the clean cut-in freeze the editing standards require, so the
    cross-check leaves it out; a freeze that answers a feedback span still has to match."""
    def op(intent_id, covers, standard_rule="clean_cut_in"):
        return {"intent_id": intent_id, "kind": "freeze_cover", "covers": covers,
                "standard_rule": standard_rule, "purpose": "clean_cut_in"}

    value = {"outputs": [{"clips": [{"intent_id": "clip-1", "operations": [
        op("clean-opening", []), op("asked-freeze", [{"instruction_id": "i", "start": 0, "end": 1}]),
    ]}]}]}
    effects = [{"kind": "freeze_frame", "item_id": "clip-1/clean-opening", "source_start_us": 0,
                "source_end_us": 40_000, "frame_time_us": 40_000},
               {"kind": "freeze_frame", "item_id": "clip-1/asked-freeze", "source_start_us": 1_000_000,
                "source_end_us": 2_000_000, "frame_time_us": 2_000_000}]
    kept = vm_pmo._feedback_edits(_segment(0, 5_600_000, effects), value)
    assert [row["item_id"] for row in kept["effects"]] == ["clip-1/asked-freeze"]
    # Without the intent nothing is dropped.
    assert len(vm_pmo._feedback_edits(_segment(0, 5_600_000, effects), None)["effects"]) == 2


def test_rule_parser_written_second_is_not_a_difference(v3):
    """A whole-second end like ``0:04`` names 4.0-5.0 s. The fixed patterns cut on 4.000 s, mid-word;
    the AI keeps the word that starts inside that second. Both honour the written range."""
    analyze(v3)
    alignment = vm_pmo.load_alignment(v3["run_dir"] / "alignment.words.json", v3["descriptor"])
    # Written "0:04": the fixed patterns cut on 4.000 s; the AI keeps "结果" (4.0-4.4 s), which
    # starts inside that second, and stops in the pause before "最后" (4.90 s).
    assert vm_pmo._same_cut(_segment(0, 4_000_000), _segment(0, 4_600_000), alignment, 1_000_000)
    # Without the written precision the same pair is a different cut.
    assert not vm_pmo._same_cut(_segment(0, 4_000_000), _segment(0, 4_600_000), alignment)
    # "总结" starts at 5.20 s, after the written second, so running on to 5.60 s cuts more.
    assert not vm_pmo._same_cut(_segment(0, 4_000_000), _segment(0, 5_600_000), alignment, 1_000_000)
    # Written as 0:04.5 the end is a tenth: "最后" at 4.90 s lies outside it.
    assert not vm_pmo._same_cut(_segment(0, 4_500_000), _segment(0, 5_000_000), alignment, 100_000)


def test_written_end_precision():
    from auto_cut_slicing.instructions import written_end_precision_us
    assert written_end_precision_us("0:00-3:09") == 1_000_000
    assert written_end_precision_us("０:００－３:０９") == 1_000_000
    assert written_end_precision_us("0:00-0:05.60") == 10_000
    assert written_end_precision_us("0:00-0:05.6") == 100_000
    assert written_end_precision_us("0:00-结束") is None
    assert written_end_precision_us("0:00-0:10;0:20-0:30") is None
    assert written_end_precision_us("剪掉“总结”") is None


def test_render_rejects_intent_changed_after_planning(v3):
    analyze(v3)
    write_intent(v3, intent(v3))
    assert plan(v3)["status"] == "ready"
    changed = intent(v3)
    changed["outputs"][0]["clips"][0]["rationale"] = "edited later"
    write_intent(v3, changed)
    rendered = vm_pmo.render_command(v3["input_path"], v3["context_path"], Path(v3["context"]["plan_path"]))
    assert (rendered["status"], rendered["error"]["code"]) == ("blocked", "PLAN_CHANGED")
    assert not Path(v3["context"]["output_path"]).exists()
    with pytest.raises(vm_pmo.VmError, match="intent"):
        plan(v3)


def test_qa_requires_rendered_output(v3):
    analyze(v3)
    write_intent(v3, intent(v3))
    plan(v3)
    checked = vm_pmo.qa_command(v3["input_path"], v3["context_path"])
    assert (checked["status"], checked["error"]["code"]) == ("blocked", "RENDER_REQUIRED")
    assert not Path(v3["context"]["qa_path"]).exists()
    assert read_json(v3["run_dir"] / "qa-result.json") == checked
    assert vm_pmo.qa_command(v3["input_path"], v3["context_path"]) == checked


def test_rule_mode_matches_v2_range_planning_without_analysis(v3):
    v3["input"]["planning_mode"] = "rule"
    del v3["input"]["ai_session"]
    v3["input"]["instructions"][0]["raw_text"] = RANGE
    save(v3)
    receipt = plan(v3)
    assert receipt["status"] == "ready", receipt
    assert (receipt["planning_mode"], receipt["intent_sha256"], receipt["coverage"]) == ("rule", None, None)
    saved = read_json(v3["context"]["plan_path"])
    assert saved["expected_duration_ms"] == 5_600
    assert v3["calls"] == []
    with pytest.raises(vm_pmo.VmError, match="ai_intent"):
        analyze(v3)


@pytest.mark.parametrize("change", ["no_session", "manual_with_ai", "bad_mode", "session_in_rule",
                                    "context_v2_paths", "intent_outside_run", "bad_prior_round",
                                    "qa_reuses_fixed_receipt"])
def test_v3_rejects_invalid_requests(v3, change):
    value = copy.deepcopy(v3["input"])
    context = v3["context"]
    if change == "no_session":
        del value["ai_session"]
    elif change == "manual_with_ai":
        value["manual_revision"] = {"source_sha256": value["source"]["sha256"], "note": "x",
                                    "clips": [{"start_ms": 0, "end_ms": 100}]}
    elif change == "bad_mode":
        value["planning_mode"] = "guess"
    elif change == "session_in_rule":
        value["planning_mode"] = "rule"
    elif change == "context_v2_paths":
        for key in vm_pmo.V3_CONTEXT_PATHS:
            del context[key]
    elif change == "qa_reuses_fixed_receipt":
        context["qa_path"] = str(v3["run_dir"] / "qa-result.json")
    elif change == "intent_outside_run":
        context["intent_path"] = str(v3["run_dir"].parent / "edit-intent.json")
    elif change == "bad_prior_round":
        value["prior_rounds"] = [{"round_id": "round-0"}]
    v3["input"] = value
    save(v3)
    outcome = subprocess.run(
        [__import__("sys").executable, "-m", "auto_cut_slicing.vm_pmo", "plan",
         "--input", str(v3["input_path"]), "--context", str(v3["context_path"])],
        capture_output=True, text=True, encoding="utf-8", cwd=ROOT)
    result = json.loads(outcome.stdout)
    if change in ("context_v2_paths", "intent_outside_run", "qa_reuses_fixed_receipt"):
        # Untrusted context never yields a receipt path; the run fails before planning.
        assert outcome.returncode == 1 and result["status"] == "failed"
        assert result["error"]["code"] in ("INVALID_CONTEXT", "INVALID_INPUT")
    else:
        assert result["status"] == "blocked" and result["error"]["code"] == "INVALID_INPUT", result
    assert not Path(context["plan_path"]).exists()


def test_v3_cli_analyze_reports_blocked_asr(v3, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("service down")

    monkeypatch.setattr(vm_pmo, "transcribe_source", broken)
    result = analyze(v3)
    assert (result["status"], result["error"]["code"]) == ("blocked", "WORD_ALIGNMENT_UNRESOLVED")
    assert read_json(v3["context"]["analyze_result_path"]) == result
    assert plan(v3)["error"]["code"] == "ANALYSIS_REQUIRED"


def test_qa_reverse_asr_transcribes_the_rendered_mp4(v3, monkeypatch):
    analyze(v3)
    write_intent(v3, intent(v3))
    plan(v3)
    rendered = vm_pmo.render_command(v3["input_path"], v3["context_path"], Path(v3["context"]["plan_path"]))
    output_sha = rendered["artifacts"][0]["sha256"]
    seen = []

    def transcribe(source_descriptor, output, *, config=None, env_path=None):
        seen.append(source_descriptor)
        kept = [("我们", 0.2, 0.5), ("开始", 0.5, 0.9), ("我们", 1.2, 1.4), ("再看一下", 1.4, 1.9),
                ("这个", 1.9, 2.1), ("实验", 2.1, 2.5), ("然后", 3.0, 3.3), ("结果", 3.3, 3.7),
                ("最后", 4.2, 4.5), ("总结", 4.5, 4.9)]
        return write_json(output, {
            "schema_version": 1, "source_sha256": output_sha, "provider": "synthetic-fixture",
            "model": "synthetic-fixture", "adapter": "synthetic-fixture",
            "words": [{"text": t, "start": a, "end": b} for t, a, b in kept]})

    monkeypatch.setattr(vm_pmo, "transcribe_source", transcribe)
    checked = vm_pmo.qa_command(v3["input_path"], v3["context_path"], reverse_asr=True)
    assert checked["status"] == "checked", checked["error"]
    assert checked["reverse_asr"] is True
    assert [row["sha256"] for row in seen] == [output_sha]
    assert seen[0]["path"] == v3["context"]["output_path"]
    assert (v3["run_dir"] / "output.words.json").is_file()


def _rendered(v3):
    analyze(v3)
    write_intent(v3, intent(v3))
    plan(v3)
    rendered = vm_pmo.render_command(v3["input_path"], v3["context_path"], Path(v3["context"]["plan_path"]))
    assert rendered["status"] == "rendered", rendered["error"]
    return rendered


def test_qa_writes_seam_evidence_beside_the_report(v3):
    rendered = _rendered(v3)
    checked = vm_pmo.qa_command(v3["input_path"], v3["context_path"])
    assert checked["status"] == "checked", checked["error"]
    qa_path = Path(v3["context"]["qa_path"])
    folder = qa_path.with_name(qa_path.stem + "-cuts")
    cuts = read_json(folder / "cuts.json")
    assert cuts["schema"] == "auto-cut-slicing/cut-evidence"
    assert cuts["video_sha256"] == rendered["artifacts"][0]["sha256"]
    # The deletion leaves one join: an out cut and an in cut around it.
    assert cuts["seams"], cuts
    for seam in cuts["seams"]:
        assert seam["problems"] == [], seam
        for key in ("picture", "source_wave", "output_wave"):
            name = seam[key]["file"]
            assert cuts["files_sha256"][name] == file_sha256(folder / name)
    # Without reverse ASR the heard side is absent, not invented.
    assert cuts["output_transcript"] is None
    assert all(seam["heard_near"] is None for seam in cuts["seams"])


def test_seam_evidence_failure_leaves_qa_unchanged(v3, monkeypatch):
    from auto_cut_slicing import cut_evidence
    from auto_cut_slicing.errors import SlicingError

    _rendered(v3)

    def broken(*args, **kwargs):
        raise SlicingError("ffmpeg unavailable")

    monkeypatch.setattr(cut_evidence, "build_cut_evidence", broken)
    checked = vm_pmo.qa_command(v3["input_path"], v3["context_path"])
    assert checked["status"] == "checked", checked["error"]
    assert checked["qa_sha256"] == file_sha256(v3["context"]["qa_path"])
    qa_path = Path(v3["context"]["qa_path"])
    assert not (qa_path.with_name(qa_path.stem + "-cuts") / "cuts.json").exists()


REVIEW = "结尾截到0:04.40"
# The draft kept 0-3.3 s and 4.0-5.6 s, so 0:04.40 on the draft is 5.1 s in the original.
DRAFT_MAP = [{"source_start_us": 0, "duration_us": 3_300_000, "target_start_us": 0},
             {"source_start_us": 4_000_000, "duration_us": 1_600_000, "target_start_us": 3_300_000}]


def rebase(case):
    data = case["input"]
    data["binding"]["stage_id"] = "review"
    data["review_round"] = {**data["review_round"], "source_basis": "vm_original",
                            "parent": {"kind": "managed_run", "run_id": "run-0", "artifact_id": "artifact-0",
                                       "delivery_id": "delivery-0", "sha256": "e" * 64, "bytes": 10,
                                       "duration_ms": 4900}}
    data["instructions"][0]["applicability"] = "carried_over"
    data["instructions"].append({"instruction_id": "instruction-2", "source_field_id": "field-2",
                                 "raw_text": REVIEW, "timeline_basis": "previous_review_video",
                                 "applicability": "current_round", "time_map_id": "draft-1"})
    data["time_maps"] = [{"time_map_id": "draft-1", "plan_sha256": "f" * 64, "segments": DRAFT_MAP}]
    save(case)


def rebased_intent(case, end_us=5_100_000):
    value = intent(case)
    review_span = {"instruction_id": "instruction-2", "start": REVIEW.index("0:04.40"),
                   "end": REVIEW.index("0:04.40") + len("0:04.40")}
    value["instructions"].append({"instruction_id": "instruction-2", "raw_text": REVIEW,
                                  "raw_text_sha256": hashlib.sha256(REVIEW.encode()).hexdigest()})
    clip = value["outputs"][0]["clips"][0]
    clip["covers"].append(review_span)
    clip["end"] = {"mode": "time", "at": {"ref": "user_anchor", "value_us": end_us, "span": review_span}}
    value["coverage"][0]["reason"] = "保留范围起点；终点由第 2 轮意见取代"
    value["coverage"].append({"span": {"instruction_id": "instruction-2", "start": 0, "end": len(REVIEW)},
                              "quote": REVIEW, "disposition": "operation", "intent_ids": ["clip-1"],
                              "reason": "审核稿 0:04.40 换算到原片 5.10s"})
    value["outputs"][0]["clips"][0]["operations"][0]["phrase"]["selection"]["scope_end_us"] = end_us
    return value


def test_review_on_original_source_maps_cut_times_and_reapplies_earlier_feedback(v3):
    rebase(v3)
    assert analyze(v3)["status"] == "ready"
    context = read_json(v3["context"]["intent_context_path"])
    assert context["timeline_basis"] == "vm_original"
    assert context["instructions"][1]["time_map"] == DRAFT_MAP
    write_intent(v3, rebased_intent(v3))
    receipt = plan(v3)
    assert receipt["status"] == "ready", receipt
    saved = read_json(v3["context"]["plan_path"])
    assert saved["expected_duration_ms"] == 4_400
    assert [row["instruction_id"] for row in saved["instruction_results"]] == ["instruction-1", "instruction-2"]
    assert saved["rule_cross_check"] == "not_applicable"
    rendered = vm_pmo.render_command(v3["input_path"], v3["context_path"], Path(v3["context"]["plan_path"]))
    assert rendered["status"] == "rendered", rendered["error"]


def test_review_on_original_source_rejects_an_unmapped_cut_time(v3):
    rebase(v3)
    assert analyze(v3)["status"] == "ready"
    write_intent(v3, rebased_intent(v3, end_us=4_400_000))
    receipt = plan(v3)
    assert receipt["status"] == "blocked"
    assert any(row.get("rule") == "V07" for row in receipt["blockers"]), receipt["blockers"]


@pytest.mark.parametrize("change", [
    lambda data: data.update(planning_mode="rule", ai_session=None) or data.pop("ai_session"),
    lambda data: data["time_maps"][0]["segments"][1].update(target_start_us=1),
    lambda data: data["instructions"][1].pop("time_map_id"),
    lambda data: data.pop("time_maps"),
    lambda data: data["review_round"].update(source_basis="previous_review_video"),
])
def test_review_on_original_source_rejects_invalid_requests(v3, change):
    rebase(v3)
    change(v3["input"])
    save(v3)
    with pytest.raises(vm_pmo.VmError):
        vm_pmo._validate_input(read_json(v3["input_path"]))


def _rendered_and_checked(v3):
    analyze(v3)
    write_intent(v3, intent(v3))
    plan(v3)
    vm_pmo.render_command(v3["input_path"], v3["context_path"], Path(v3["context"]["plan_path"]))
    checked = vm_pmo.qa_command(v3["input_path"], v3["context_path"])
    assert checked["status"] == "checked", checked["error"]
    return checked


def _write_review(v3, verdict):
    qa_path = Path(v3["context"]["qa_path"])
    request = read_json(qa_path.with_name(qa_path.stem + "-review-request.json"))
    assert request["items"], "the fixture must leave picture items for review"
    hashes, items = {}, []
    for row in request["items"]:
        for frame in row["frames"]:
            hashes[frame["file"]] = frame["sha256"]
        for question in row["questions"]:
            items.append({"check_id": row["check_id"], "question_id": question["question_id"],
                          "verdict": verdict, "observation": "Looked at every listed frame.",
                          "frames": [frame["file"] for frame in row["frames"]]})
    return write_json(v3["context"]["qa_review_path"], {
        "schema": "auto-cut-slicing/qa-review", "schema_version": 1,
        "qa_sha256": file_sha256(qa_path), "reviewer": {"agent": "codex", "model": "test-model"},
        "frames_sha256": hashes, "items": items})


def test_qa_review_receipt_binds_the_merged_report_and_keeps_the_original(v3):
    checked = _rendered_and_checked(v3)
    original = Path(v3["context"]["qa_path"]).read_bytes()
    review = _write_review(v3, "clean")
    result = vm_pmo.qa_review_command(v3["input_path"], v3["context_path"])
    assert result["status"] == "reviewed", result["error"]
    qa_path = Path(v3["context"]["qa_path"])
    # qa-result.json still proves what QA produced; the new receipt proves the merged report.
    assert read_json(v3["run_dir"] / "qa-result.json") == checked
    assert result["qa_sha256_before"] == checked["qa_sha256"]
    assert result["qa_sha256"] == file_sha256(qa_path) != checked["qa_sha256"]
    assert result["review_sha256"] == file_sha256(review)
    assert (v3["run_dir"] / "qa.before-review.json").read_bytes() == original
    assert read_json(v3["run_dir"] / "qa-review-result.json") == result
    assert result["overall"] == read_json(qa_path)["overall"] == "ready_for_review"
    assert vm_pmo.qa_review_command(v3["input_path"], v3["context_path"]) == result


def test_qa_review_defect_fails_and_records_it(v3):
    _rendered_and_checked(v3)
    _write_review(v3, "defect")
    result = vm_pmo.qa_review_command(v3["input_path"], v3["context_path"])
    assert (result["status"], result["overall"]) == ("reviewed", "failed")


@pytest.mark.parametrize("problem", ["missing", "stale", "before_qa"])
def test_qa_review_blocks_without_touching_the_report(v3, problem):
    if problem == "before_qa":
        result = vm_pmo.qa_review_command(v3["input_path"], v3["context_path"])
        assert (result["status"], result["error"]["code"]) == ("blocked", "RENDER_REQUIRED")
        return
    _rendered_and_checked(v3)
    qa_path = Path(v3["context"]["qa_path"])
    original = qa_path.read_bytes()
    if problem == "stale":
        review = read_json(_write_review(v3, "clean"))
        review["qa_sha256"] = "0" * 64
        write_json(v3["context"]["qa_review_path"], review)
    result = vm_pmo.qa_review_command(v3["input_path"], v3["context_path"])
    expected = "REVIEW_MISSING" if problem == "missing" else "REVIEW_INVALID"
    assert (result["status"], result["error"]["code"]) == ("blocked", expected)
    assert qa_path.read_bytes() == original
    assert not (v3["run_dir"] / "qa.before-review.json").exists()
    assert read_json(v3["run_dir"] / "qa-review-result.json") == result
