"""CLI for the independent slicing workflow; no upstream workflow dispatch."""

import argparse
import json
import sys
from pathlib import Path

from .errors import SlicingError
from .io import write_json, write_new_json


class JsonArgumentParser(argparse.ArgumentParser):
    def error(self, message):
        raise SlicingError(message)


def _cleanup_scopes() -> dict:
    from .cleanup import SCOPES

    return SCOPES


def parser() -> argparse.ArgumentParser:
    root = JsonArgumentParser(
        prog="auto-cut-slicing", description="视频切片、拼接、删词和删段落"
    )
    commands = root.add_subparsers(dest="command", required=True)
    configure = commands.add_parser("configure", help="保存本机 Auto-Cut Lite 源码依赖位置")
    configure.add_argument("--upstream-root", required=True, type=Path)
    configure.add_argument("--upstream-python", type=Path)
    doctor = commands.add_parser("doctor", help="检查 FFmpeg 和锁定的源码依赖")
    doctor.add_argument("--config", type=Path)
    clean = commands.add_parser(
        "clean", help="列出或删除本工具写出的缓存和中断残留（默认只列出）"
    )
    clean.add_argument(
        "--root", required=True, action="append", type=Path,
        help="可重复；只清理显式给出的目录，从不推测根目录",
    )
    clean.add_argument(
        "--scope", action="append", choices=sorted(_cleanup_scopes()),
        help="可重复；默认全部范围",
    )
    clean.add_argument(
        "--older-than-days", type=float, default=0,
        help="只处理最近 N 天未改动的条目；默认 0 表示全部",
    )
    clean.add_argument("--max-depth", type=int, default=3, help="目录内的递归深度，默认 3")
    clean.add_argument("--apply", action="store_true", help="真正删除；不加时只输出候选清单")
    transcribe = commands.add_parser(
        "transcribe", help="调用现有火山词级 ASR，生成源文件绑定的时间戳"
    )
    transcribe.add_argument("source", type=Path)
    transcribe.add_argument("--output", required=True, type=Path)
    transcribe.add_argument("--env", type=Path)
    transcribe.add_argument("--config", type=Path)
    plan = commands.add_parser("plan", help="校验任务并编译确定性的压缩时间轴")
    plan.add_argument("job", type=Path)
    plan.add_argument("--output", required=True, type=Path)
    draft = commands.add_parser("draft", help="编译任务并输出独立切片或拼接的可编辑剪映草稿")
    draft.add_argument("job", type=Path)
    draft.add_argument("--drafts-root", required=True, type=Path)
    draft.add_argument("--output-id", action="append", help="可重复；默认生成任务内所有输出")
    draft.add_argument("--config", type=Path)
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
    kinds.choices["transcript"].add_argument("--start", required=True)
    kinds.choices["transcript"].add_argument("--end", required=True)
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
    if args.command == "clean":
        from .cleanup import SCOPES, clean

        return clean(
            roots=args.root,
            scopes=args.scope or list(SCOPES),
            older_than_days=args.older_than_days,
            max_depth=args.max_depth,
            apply=args.apply,
        )
    if args.command == "configure":
        from .upstream import load_config, validate_upstream

        config = {"upstream_root": str(args.upstream_root.resolve())}
        if args.upstream_python:
            config["upstream_python"] = str(args.upstream_python.resolve())
        # Resolve defaults without loading another machine's saved configuration.
        import tempfile

        with tempfile.TemporaryDirectory(prefix="slicing-config-") as temporary:
            path = write_json(Path(temporary) / "config.json", config)
            config = load_config(path)
        receipt = validate_upstream(config)
        destination = Path(__file__).resolve().parents[1] / ".local" / "config.json"
        write_json(destination, config)
        return {"ok": True, "config_path": str(destination), "dependency": receipt}
    if args.command == "doctor":
        from .media import find_tool
        from .upstream import load_config, validate_upstream

        return {
            "ok": True,
            "ffmpeg": find_tool("ffmpeg"),
            "ffprobe": find_tool("ffprobe"),
            "dependency": validate_upstream(load_config(args.config)),
        }
    if args.command == "transcribe":
        from .upstream import load_config, transcribe_source

        if args.output.exists():
            raise SlicingError(f"Refusing to overwrite: {args.output}")
        return transcribe_source(
            args.source, args.output, config=load_config(args.config), env_path=args.env
        )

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
        from .upstream import load_config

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
        config = load_config(args.config)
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
                    write_draft(plan, row["id"], args.drafts_root, config=config)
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
