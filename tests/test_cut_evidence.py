"""Per-seam evidence: the pure parts (text diff, expected words, output transcript, refusal).

The media part (pictures and waveforms on a rendered synthetic output) is tested with the intent
fixtures; these tests need neither FFmpeg nor ASR.
"""

import pytest
from test_intent import case  # noqa: F401  # the synthetic media fixture

from auto_cut_slicing import cut_evidence
from auto_cut_slicing.errors import SlicingError


class _Context:
    def __init__(self, sources):
        self._sources = sources

    def source(self, source_id):
        return self._sources[source_id]


def _word(text, start_s, end_s):
    return {"text": text, "start_us": int(start_s * 1_000_000), "end_us": int(end_s * 1_000_000)}


WORDS = [_word("那", 0.2, 0.4), _word("今天", 0.4, 0.8), _word("我们", 0.8, 1.0),
         _word("讲", 1.0, 1.2), _word("溶液", 2.0, 2.5), _word("的", 2.5, 2.6), _word("组成", 2.6, 3.0)]


def test_diff_lists_extra_characters_without_judging_them():
    result = cut_evidence._diff("今天我们讲", "那今天我们讲")
    assert result["changes"] == [{"op": "insert", "expected": "", "heard": "那"}]
    assert 0 < result["similarity"] < 1


def test_diff_of_identical_text_has_no_changes():
    result = cut_evidence._diff("溶液的组成", "溶液的组成")
    assert result == {"similarity": 1.0, "changes": []}


def test_expected_words_keep_only_words_inside_each_segment_and_shift_them():
    context = _Context({"talk": {"alignment": {"words": WORDS}}})
    output = {"segments": [
        # Keeps 今天我们讲 (0.4-1.2 s) at target 0; 那 (0.2-0.4 s) lies outside.
        {"source_id": "talk", "source_start_us": 400_000, "duration_us": 800_000, "target_start_us": 0},
        # Keeps 溶液的组成 (2.0-3.0 s) right after, at target 0.8 s.
        {"source_id": "talk", "source_start_us": 2_000_000, "duration_us": 1_000_000,
         "target_start_us": 800_000},
    ]}
    placed = cut_evidence._expected_output_words(context, output)
    assert "".join(w["text"] for w in placed) == "今天我们讲溶液的组成"
    assert placed[0]["start_us"] == 0
    # 今天、我们、讲 are indices 0-2, so 溶液 is the fourth word placed.
    assert placed[3] == {"text": "溶液", "start_us": 800_000, "end_us": 1_300_000}
    assert placed[4] == {"text": "的", "start_us": 1_300_000, "end_us": 1_400_000}


def test_expected_words_skip_a_source_without_alignment():
    context = _Context({"talk": {"alignment": None}})
    output = {"segments": [{"source_id": "talk", "source_start_us": 0, "duration_us": 1_000_000,
                            "target_start_us": 0}]}
    assert cut_evidence._expected_output_words(context, output) == []


def test_output_transcript_breaks_sentences_at_long_pauses(tmp_path):
    target = tmp_path / "output-transcript.txt"
    cut_evidence._write_output_transcript(WORDS, target)
    lines = target.read_text(encoding="utf-8").splitlines()
    # 讲 ends at 1.2 s and 溶液 starts at 2.0 s: an 0.8 s pause, longer than the sentence gap.
    assert lines == ["[1] 0-3 0.20-1.20 那今天我们讲", "[2] 4-6 2.00-3.00 溶液的组成"]


def test_words_between_takes_words_overlapping_the_window():
    picked = cut_evidence._words_between(WORDS, 900_000, 2_100_000)
    assert [w["text"] for w in picked] == ["我们", "讲", "溶液"]


def test_every_seam_of_a_rendered_output_gets_text_picture_and_waveforms(case):
    import copy

    from test_intent import UTTERANCES, _asr, _intent, _render

    from auto_cut_slicing.io import file_sha256, read_json, write_json

    path, plan, video = _render(case, _intent(case), "seams")
    heard = copy.deepcopy(UTTERANCES)
    heard[2] = ("然后结果。", [("然后", 3.0, 3.3), ("结果", 3.3, 3.7)])
    heard[3] = ("最后总结。", [("最后", 4.2, 4.5), ("总结", 4.5, 4.9)])
    video_asr = write_json(case["dir"] / "seams.words.json", _asr(file_sha256(video), heard))
    report = case["dir"] / "seams-qa.json"

    result = cut_evidence.build_cut_evidence(case["context"], plan, "out", video, video_asr, report)
    folder = case["dir"] / "seams-qa-cuts"
    payload = read_json(folder / "cuts.json")
    assert payload["schema"] == cut_evidence.SCHEMA and result["seams"] == len(payload["seams"]) >= 2
    assert result["with_problems"] == 0
    assert {seam["side"] for seam in payload["seams"]} >= {"in", "out"}
    assert (folder / "output-transcript.txt").read_text(encoding="utf-8").startswith("[1] ")
    for name, digest in payload["files_sha256"].items():
        assert file_sha256(folder / name) == digest
    for seam in payload["seams"]:
        for key in ("picture", "source_wave", "output_wave"):
            assert seam[key]["file"] in payload["files_sha256"]
        assert 0 <= seam["source_wave"]["mark_fraction"] <= 1
        assert isinstance(seam["heard_near"], str) and isinstance(seam["expected_near"], str)
        assert set(seam["text_diff"]) == {"similarity", "changes"}
        assert seam["source"]["words_before"] or seam["source"]["words_after"]

    with pytest.raises(SlicingError, match="Refusing to overwrite"):
        cut_evidence.build_cut_evidence(case["context"], plan, "out", video, video_asr, report)


def test_existing_evidence_folder_is_never_replaced(tmp_path):
    report = tmp_path / "qa.json"
    (tmp_path / "qa-cuts").mkdir()
    with pytest.raises(SlicingError, match="Refusing to overwrite"):
        cut_evidence.build_cut_evidence(_Context({}), tmp_path / "plan.json", "out",
                                        tmp_path / "out.mp4", None, report)
