"""CLI for the independent slicing workflow backed by the vendored runtime."""

import argparse
import json
import sys
from pathlib import Path

from .errors import SlicingError
from .io import write_json, write_new_json


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise SlicingError(message)


def parser() -> argparse.ArgumentParser:
    root = JsonArgumentParser(
        prog="auto-cut-slicing", description="视频切片、拼接、删词和删段落"
    )
    commands = root.add_subparsers(dest="command", required=True)
    doctor = commands.add_parser("doctor", help="检查 FFmpeg 和内嵌运行时的完整性")
    doctor.add_argument("--config", type=Path)
    transcribe = commands.add_parser(
        "transcribe", help="调用现有火山词级 ASR，生成源文件绑定的时间戳"
    )
    transcribe.add_argument("source", type=Path)
    transcribe.add_argument("--output", required=True, type=Path)
    transcribe.add_argument(
        "--env", type=Path, help="火山 ASR 凭据文件；默认使用仓库内 .local/volc-asr.env"
    )
    plan = commands.add_parser("plan", help="校验任务并编译确定性的压缩时间轴")
    plan.add_argument("job", type=Path)
    plan.add_argument("--output", required=True, type=Path)
    draft = commands.add_parser("draft", help="编译任务并输出独立切片或拼接的可编辑剪映草稿")
    draft.add_argument("job", type=Path)
    draft.add_argument("--drafts-root", required=True, type=Path)
    draft.add_argument("--output-id", action="append", help="可重复；默认生成任务内所有输出")
    draft.add_argument("--receipt", type=Path)
    render = commands.add_parser("render", help="明确导出 MP4（草稿之外的可选输出）")
    render.add_argument("job", type=Path)
    render.add_argument("--output-id", required=True)
    render.add_argument("--output", required=True, type=Path)
    run = commands.add_parser("run", help="Taskboard 批量 MP4；单条失败后继续其他成片")
    run.add_argument("request", type=Path)
    run.add_argument("--result", required=True, type=Path)
    run.add_argument("--resume", action="store_true")
    visual = commands.add_parser("inspect-freeze", help="分析选帧之后的画面变化边界候选")
    visual.add_argument("source", type=Path)
    visual.add_argument("--frame-time", required=True)
    visual.add_argument("--end")
    evidence = commands.add_parser("evidence", help="生成源哈希绑定的剪辑证据（AI 规划用）")
    kinds = evidence.add_subparsers(dest="evidence_command", required=True)
    for name, text in (("transcript", "导出时间窗内的词、句和停顿"),
                       ("find-phrase", "列出短语的全部完整词元匹配"),
                       ("frames", "导出真实解码帧图片"),
                       ("audio-gap", "测量词尾衰减和下一词起音，给出可切窗口")):
        sub = kinds.add_parser(name, help=text)
        sub.add_argument("--context", required=True, type=Path)
        sub.add_argument("--source", required=True)
        sub.add_argument("--id", required=True)
    kinds.choices["transcript"].add_argument("--start")
    kinds.choices["transcript"].add_argument("--end")
    kinds.choices["transcript"].add_argument(
        "--around", help="以该时间为中心取窗口，代替 --start/--end")
    kinds.choices["transcript"].add_argument("--radius-words", type=int, default=20)
    kinds.choices["find-phrase"].add_argument("--text", required=True)
    kinds.choices["find-phrase"].add_argument("--scope-start")
    kinds.choices["find-phrase"].add_argument("--scope-end")
    kinds.choices["find-phrase"].add_argument("--anchor")
    kinds.choices["frames"].add_argument("--at", required=True, action="append")
    kinds.choices["frames"].add_argument("--neighbors", type=int, default=0)
    gap = kinds.choices["audio-gap"].add_mutually_exclusive_group(required=True)
    gap.add_argument("--after-word", type=int)
    gap.add_argument("--at")
    intent = commands.add_parser("intent", help="校验或编译 AI 剪辑意图")
    actions = intent.add_subparsers(dest="intent_command", required=True)
    for name in ("validate", "compile"):
        sub = actions.add_parser(name)
        sub.add_argument("intent", type=Path)
        sub.add_argument("--context", required=True, type=Path)
    actions.choices["compile"].add_argument("--job", required=True, type=Path)
    actions.choices["compile"].add_argument("--receipt", required=True, type=Path)
    actions.choices["compile"].add_argument("--plan", type=Path)
    qa = commands.add_parser("qa", help="检查成片是否落实剪辑意图（不代表最终验收）")
    qa.add_argument("--context", required=True, type=Path)
    qa.add_argument("--intent", required=True, type=Path)
    qa.add_argument("--plan", required=True, type=Path)
    qa.add_argument("--output-id", required=True)
    qa.add_argument("--video", required=True, type=Path)
    qa.add_argument("--video-asr", type=Path)
    qa.add_argument("--report", required=True, type=Path)
    review = commands.add_parser(
        "qa-review", help="把 AI 看图结论合并进 QA 报告（只改画面的 needs_human 项）")
    review.add_argument("--report", required=True, type=Path)
    review.add_argument("--review", required=True, type=Path)
    cuts = commands.add_parser(
        "cut-evidence", help="为成片每个接缝生成复核证据（听写对照、停顿、画面、波形；不判通过与否）")
    cuts.add_argument("--context", required=True, type=Path)
    cuts.add_argument("--plan", required=True, type=Path)
    cuts.add_argument("--output-id", required=True)
    cuts.add_argument("--video", required=True, type=Path)
    cuts.add_argument("--video-asr", type=Path)
    cuts.add_argument("--report", required=True, type=Path)
    return root


def _cli_us(value):
    from .alignment import parse_time_us

    if value is None:
        return None
    try:
        value = float(value) if ":" not in value else value
    except ValueError:
        pass
    if isinstance(value, float):
        from decimal import Decimal

        value = Decimal(str(value))
    return parse_time_us(value, field="command-line time")


def dispatch(args) -> dict:
    if args.command == "run":
        from .batch import run_request

        return run_request(args.request, args.result, resume=args.resume)
    if args.command == "cut-evidence":
        from .context import EditContext
        from .cut_evidence import build_cut_evidence

        return build_cut_evidence(EditContext(args.context), args.plan, args.output_id,
                                  args.video, args.video_asr, args.report)
    if args.command == "inspect-freeze":
        from .alignment import parse_time_us
        from .visual import analyze_freeze

        # CLI timestamps follow the same seconds/clock rules as jobs.
        def seconds(value):
            try:
                value = float(value)
            except ValueError:
                pass
            return parse_time_us(value) / 1_000_000

        return {"ok": True, **analyze_freeze(
            args.source, seconds(args.frame_time), end=seconds(args.end) if args.end else None
        )}
    if args.command == "evidence":
        from . import evidence
        from .context import EditContext

        context = EditContext(args.context)
        if args.evidence_command == "transcript":
            if args.around is not None:
                if args.start is not None or args.end is not None:
                    raise SlicingError("Use either --around or --start/--end, not both")
                return evidence.transcript_around(
                    context, args.source, args.id, _cli_us(args.around),
                    radius_words=args.radius_words)
            if args.start is None or args.end is None:
                raise SlicingError("transcript needs --around or both --start and --end")
            return evidence.transcript_window(
                context, args.source, args.id, _cli_us(args.start), _cli_us(args.end))
        if args.evidence_command == "find-phrase":
            return evidence.find_phrase(
                context, args.source, args.id, args.text,
                scope_start_us=_cli_us(args.scope_start) or 0,
                scope_end_us=_cli_us(args.scope_end), anchor_us=_cli_us(args.anchor))
        if args.evidence_command == "audio-gap":
            return evidence.audio_gap(context, args.source, args.id,
                                      after_word=args.after_word, at_us=_cli_us(args.at))
        return evidence.frames(
            context, args.source, args.id, [_cli_us(v) for v in args.at], neighbors=args.neighbors)
    if args.command == "intent":
        from .context import EditContext
        from .intent import IntentError, compile_intent, validate

        context = EditContext(args.context)
        if args.intent_command == "validate":
            return validate(args.intent, context)
        try:
            return compile_intent(args.intent, context, args.job, args.receipt, args.plan)
        except IntentError as error:
            return {"ok": False, "problems": error.problems}
    if args.command == "qa-review":
        from .qa import apply_review

        return apply_review(args.report, args.report.with_name(args.report.stem + "-frames"),
                            args.review)
    if args.command == "qa":
        from .context import EditContext
        from .qa import run_qa

        return run_qa(EditContext(args.context), args.intent, args.plan, args.output_id,
                      args.video, args.video_asr, args.report)
    if args.command == "doctor":
        from .media import find_tool
        from .runtime import verify_runtime

        return {
            "ok": True,
            "ffmpeg": find_tool("ffmpeg"),
            "ffprobe": find_tool("ffprobe"),
            "runtime": verify_runtime(args.config),
        }
    if args.command == "transcribe":
        from .runtime import transcribe_source

        if args.output.exists():
            raise SlicingError(f"Refusing to overwrite: {args.output}")
        return transcribe_source(args.source, args.output, env_path=args.env)

    if args.command == "plan" and args.output.exists():
        raise SlicingError(f"Refusing to overwrite: {args.output}")
    if args.command == "draft" and args.receipt and args.receipt.exists():
        raise SlicingError(f"Refusing to overwrite receipt: {args.receipt}")

    from .planner import compile_job

    plan = compile_job(args.job)
    if args.command == "plan":
        write_new_json(args.output, plan)
        return {
            "ok": True,
            "plan_path": str(args.output.resolve()),
            "outputs": [
                {
                    "id": row["id"],
                    "duration_us": row["duration_us"],
                    "segment_count": len(row["segments"]),
                }
                for row in plan["outputs"]
            ],
        }
    if args.command == "draft":
        from .drafts import write_draft

        selected = args.output_id or [row["id"] for row in plan["outputs"]]
        available = {row["id"] for row in plan["outputs"]}
        if len(selected) != len(set(selected)) or not set(selected) <= available:
            raise SlicingError("Output IDs must be unique and declared in the job")
        # Preflight the entire batch before generating any draft.
        chosen = [row for row in plan["outputs"] if row["id"] in selected]
        for row in chosen:
            destination = (args.drafts_root / row["name"]).resolve()
            if destination.exists():
                raise SlicingError(f"Draft already exists: {row['name']}")
            if args.receipt and args.receipt.resolve().is_relative_to(destination):
                raise SlicingError("Batch receipt must be outside generated draft directories")
        receipt = {
            "ok": False,
            "status": "in_progress",
            "job_sha256": plan["job_sha256"],
            "planned_output_ids": [row["id"] for row in chosen],
            "drafts": [],
        }
        if args.receipt:
            write_new_json(args.receipt, receipt)
        try:
            for row in chosen:
                receipt["drafts"].append(
                    write_draft(plan, row["id"], args.drafts_root)
                )
                if args.receipt:
                    write_json(args.receipt, receipt)
        except Exception as error:
            receipt.update(status="failed", error=str(error))
            if args.receipt:
                write_json(args.receipt, receipt)
            raise
        receipt.update(ok=True, status="complete")
        if args.receipt:
            write_json(args.receipt, receipt)
        return receipt
    if args.command == "render":
        from .render import render_output

        return render_output(plan, args.output_id, args.output)
    raise SlicingError("Unknown command")


def main(argv=None) -> int:
    arguments = list(argv) if argv is not None else sys.argv[1:]
    batch_command = arguments[:1] == ["run"]
    if arguments[:1] in (["run"], ["evidence"], ["intent"], ["qa"], ["qa-review"]) and hasattr(sys.stdout, 'reconfigure'):
        # Taskboard consumes UTF-8 JSON even when the Windows host defaults to a code page.
        sys.stdout.reconfigure(encoding='utf-8')
    try:
        args = parser().parse_args(arguments)
        result = dispatch(args)
    except (SlicingError, OSError, ValueError, KeyError, TypeError) as error:
        if batch_command:
            from .batch import error_receipt

            result = {"ok": False, "status": "failed", "error": error_receipt(error)}
        else:
            result = {"ok": False, "error": str(error)}
        print(json.dumps(result, ensure_ascii=False), file=sys.stdout if batch_command else sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    return 0 if result.get("ok", True) else 1
