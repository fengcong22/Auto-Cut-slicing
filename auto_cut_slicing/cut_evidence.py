"""Per-seam evidence of a rendered output, for the AI that reviews and repairs a round.

QA judges a few fixed checks; a repair session needs to see every seam the way an editor would:
what the output is heard to say around it, what the plan says it should say, how the source
sounds at the cut, and what the picture does across the join. This module writes that evidence
for every cut of one output (the same cuts ``qa._cuts`` checks), next to the QA report:

    <report stem>-cuts/
        cuts.json                      one entry per seam (schema auto-cut-slicing/cut-evidence v1)
        output-transcript.txt          the whole reverse ASR, one numbered sentence per line
        seam-NNN-picture.png           output frame ~0.2 s before | ~0.2 s after the join
        seam-NNN-source-wave.png       source waveform +-1.5 s around the cut
        seam-NNN-output-wave.png       output waveform +-1.5 s around the join

Nothing here decides pass or fail. Differences between heard and expected text are listed as
evidence; reverse ASR misrecognises homophones and single characters, and judging that is the
reviewer's job. Existing folders are never replaced.
"""

import difflib
import subprocess
from pathlib import Path
from typing import Any

from .alignment import normalized_text
from .context import EditContext
from .errors import SlicingError
from .io import file_sha256, read_json, write_new_json

SCHEMA = "auto-cut-slicing/cut-evidence"
SCHEMA_VERSION = 1
NEAR_US = 1_500_000          # heard/expected text and waveforms span this far each side of a seam
PICTURE_PAD_US = 200_000     # each half of the picture pair is taken this far from the join
SOURCE_WORDS = 12            # source words listed each side of a cut
PICTURE_WIDTH = 640
WAVE_SIZE = "1200x240"
SENTENCE_GAP_US = 600_000    # output transcript lines break at pauses this long


def _ffmpeg():
    from .media import find_tool

    return find_tool("ffmpeg")


def _run(args):
    try:
        subprocess.run(args, check=True, capture_output=True)
    except (OSError, subprocess.CalledProcessError) as error:
        detail = getattr(error, "stderr", b"") or b""
        raise SlicingError(f"FFmpeg failed: {detail.decode('utf-8', 'replace')[-400:] or error}") from error


def _seconds(us: int) -> str:
    return f"{max(0, us) / 1_000_000:.6f}"


def _produced(target: Path) -> bool:
    # FFmpeg exits 0 without writing anything when a seek lands past the last decodable frame.
    return target.is_file() and target.stat().st_size > 0


def _picture_pair(video: Path, join_us: int, duration_us: int, target: Path) -> bool:
    """Writes the before|after pair. Returns True when the right half is the stream's last frame
    (a seam at the very end of the output, where nothing follows the join)."""
    before = max(0, join_us - PICTURE_PAD_US)
    after = min(max(0, duration_us - 40_000), join_us + PICTURE_PAD_US)
    stack = f"[0:v]scale={PICTURE_WIDTH}:-2,setsar=1[a];[1:v]scale={PICTURE_WIDTH}:-2,setsar=1[b];[a][b]hstack"
    head = [_ffmpeg(), "-hide_banner", "-loglevel", "error", "-nostdin", "-ss", _seconds(before), "-i", str(video)]
    _run([*head, "-ss", _seconds(after), "-i", str(video), "-filter_complex", stack,
          "-frames:v", "1", str(target)])
    if _produced(target):
        return False
    # The audio may outlast the video stream: take the right half from the end of the stream instead.
    _run([*head, "-sseof", "-0.5", "-i", str(video), "-filter_complex",
          stack.replace("[1:v]", "[1:v]reverse,"), "-frames:v", "1", str(target)])
    if not _produced(target):
        raise SlicingError(f"No frame could be decoded around {join_us}us")
    return True


def _waveform(media: Path, center_us: int, duration_us: int, target: Path) -> dict[str, int]:
    start = max(0, center_us - NEAR_US)
    end = min(duration_us, center_us + NEAR_US)
    if end <= start:
        raise SlicingError("Waveform window is empty")
    _run([_ffmpeg(), "-hide_banner", "-loglevel", "error", "-nostdin",
          "-ss", _seconds(start), "-t", _seconds(end - start), "-i", str(media),
          "-filter_complex", f"[0:a]aformat=channel_layouts=mono,showwavespic=s={WAVE_SIZE}:scale=sqrt[w]",
          "-map", "[w]", "-frames:v", "1", str(target)])
    if not _produced(target):
        raise SlicingError(f"No audio could be decoded around {center_us}us")
    # The mark position lets the reviewer find the cut on the picture without guessing.
    return {"window_start_us": start, "window_end_us": end, "mark_us": center_us,
            "mark_fraction": round((center_us - start) / (end - start), 4)}


def _words_between(words, start_us, end_us):
    return [w for w in words if w["end_us"] > start_us and w["start_us"] < end_us]


def _text(words) -> str:
    return "".join(normalized_text(w["text"]) for w in words)


def _expected_output_words(context: EditContext, output: dict[str, Any]) -> list[dict[str, Any]]:
    """Source words the plan keeps, placed on the output timeline (segments play at source speed)."""
    placed = []
    for segment in output["segments"]:
        alignment = context.source(segment["source_id"])["alignment"]
        if alignment is None:
            continue
        a = segment["source_start_us"]
        b = a + segment["duration_us"]
        shift = segment["target_start_us"] - a
        for word in alignment["words"]:
            if word["start_us"] >= a and word["end_us"] <= b:
                placed.append({"text": word["text"], "start_us": word["start_us"] + shift,
                               "end_us": word["end_us"] + shift})
    placed.sort(key=lambda w: w["start_us"])
    return placed


def _diff(expected: str, heard: str) -> dict[str, Any]:
    matcher = difflib.SequenceMatcher(a=expected, b=heard, autojunk=False)
    changes = [{"op": op, "expected": expected[i1:i2], "heard": heard[j1:j2]}
               for op, i1, i2, j1, j2 in matcher.get_opcodes() if op != "equal"]
    return {"similarity": round(matcher.ratio(), 4), "changes": changes}


def _write_output_transcript(words, target: Path) -> None:
    lines, current, number = [], [], 0
    for index, word in enumerate(words):
        if current and word["start_us"] - words[index - 1]["end_us"] >= SENTENCE_GAP_US:
            number += 1
            lines.append(_line(number, current, words))
            current = []
        current.append(index)
    if current:
        lines.append(_line(number + 1, current, words))
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _line(number, indices, words) -> str:
    first, last = indices[0], indices[-1]
    text = "".join(words[i]["text"] for i in indices)
    return (f"[{number}] {first}-{last} {words[first]['start_us'] / 1e6:.2f}-"
            f"{words[last]['end_us'] / 1e6:.2f} {text}")


def _source_side(context, segment, cut_us):
    source = context.source(segment["source_id"])
    alignment = source["alignment"]
    if alignment is None:
        return {"source_id": segment["source_id"], "words_before": [], "words_after": [], "gap": None,
                "note": "source has no word alignment"}
    words = alignment["words"]
    before = [i for i, w in enumerate(words) if w["end_us"] <= cut_us][-SOURCE_WORDS:]
    after = [i for i, w in enumerate(words) if w["start_us"] >= cut_us][:SOURCE_WORDS]
    inside = [i for i, w in enumerate(words) if w["start_us"] < cut_us < w["end_us"]]
    row = lambda i: {"index": i, "text": words[i]["text"], "start_us": words[i]["start_us"],
                     "end_us": words[i]["end_us"]}
    gap = None
    if before and after and not inside:
        from .audio import analyze_gap

        try:
            gap = analyze_gap(source["path"], words, before[-1], source["duration_us"])
        except SlicingError as error:
            gap = {"error": str(error)}
    return {"source_id": segment["source_id"], "cut_us": cut_us,
            "inside_word": row(inside[0]) if inside else None,
            "words_before": [row(i) for i in before], "words_after": [row(i) for i in after], "gap": gap}


def build_cut_evidence(context: EditContext, plan_path, output_id: str, video, video_asr, report_path) -> dict:
    """Write the evidence folder for every seam of ``output_id`` and return its summary."""
    from .alignment import load_alignment
    from .media import describe_source
    from .qa import _cuts

    report_path = Path(report_path)
    folder = report_path.with_name(report_path.stem + "-cuts")
    if folder.exists():
        raise SlicingError(f"Refusing to overwrite: {folder}")
    plan = read_json(plan_path)
    output = next((row for row in plan.get("outputs", []) if row["id"] == output_id), None)
    if output is None:
        raise SlicingError(f"Plan has no output {output_id}")
    video = Path(video)
    descriptor = describe_source(video)
    heard_words = load_alignment(video_asr, descriptor)["words"] if video_asr is not None else None
    expected_words = _expected_output_words(context, output)
    durations = {sid: context.source(sid)["duration_us"] for sid in {s["source_id"] for s in output["segments"]}}

    folder.mkdir(parents=True)
    files: dict[str, str] = {}

    def keep(path: Path) -> str:
        files[path.name] = file_sha256(path)
        return path.name

    if heard_words is not None:
        transcript = folder / "output-transcript.txt"
        _write_output_transcript(heard_words, transcript)
        keep(transcript)

    seams = []
    for number, (segment, side, cut, target) in enumerate(_cuts(output, durations), start=1):
        name = f"seam-{number:03d}"
        expected = _text(_words_between(expected_words, target - NEAR_US, target + NEAR_US))
        entry: dict[str, Any] = {
            "seam": number, "check_prefix": f"cut{number}", "clip_id": segment["clip_id"], "side": side,
            "target_us": target, "source": _source_side(context, segment, cut),
            "expected_near": expected, "heard_near": None, "text_diff": None,
        }
        if heard_words is not None:
            heard = _text(_words_between(heard_words, target - NEAR_US, target + NEAR_US))
            entry["heard_near"] = heard
            entry["text_diff"] = _diff(expected, heard)
        problems = []
        try:
            picture = folder / f"{name}-picture.png"
            at_end = _picture_pair(video, target, descriptor["duration_us"], picture)
            entry["picture"] = {"file": keep(picture), "left_us": max(0, target - PICTURE_PAD_US),
                                "right_us": None if at_end else target + PICTURE_PAD_US,
                                "right_is_last_frame": at_end}
        except SlicingError as error:
            problems.append(f"picture: {error}")
        try:
            wave = folder / f"{name}-source-wave.png"
            info = _waveform(Path(context.source(segment["source_id"])["path"]), cut,
                             durations[segment["source_id"]], wave)
            entry["source_wave"] = {"file": keep(wave), **info}
        except SlicingError as error:
            problems.append(f"source waveform: {error}")
        try:
            wave = folder / f"{name}-output-wave.png"
            info = _waveform(video, target, descriptor["duration_us"], wave)
            entry["output_wave"] = {"file": keep(wave), **info}
        except SlicingError as error:
            problems.append(f"output waveform: {error}")
        entry["problems"] = problems
        seams.append(entry)

    payload = {
        "schema": SCHEMA, "schema_version": SCHEMA_VERSION, "output_id": output_id,
        "plan_sha256": file_sha256(Path(plan_path)), "video_sha256": file_sha256(video),
        "video_asr_sha256": file_sha256(Path(video_asr)) if video_asr is not None else None,
        "near_us": NEAR_US, "picture_pad_us": PICTURE_PAD_US,
        "output_transcript": "output-transcript.txt" if heard_words is not None else None,
        "files_sha256": files, "seams": seams,
        "limitations": [
            "Reverse ASR misrecognises homophones and single characters; a text difference is a lead, not a verdict.",
            "Waveforms show energy, not words; a low trough is not proof of silence.",
            "expected_near assumes segments play at source speed.",
        ],
    }
    write_new_json(folder / "cuts.json", payload)
    return {"ok": True, "path": str((folder / "cuts.json").resolve()), "seams": len(seams),
            "with_problems": sum(1 for s in seams if s["problems"])}
