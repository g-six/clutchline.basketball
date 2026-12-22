"""Private local MP4 experiment. Does not publish or launch AWS resources."""

import argparse
import hashlib
import json
import os
import time
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from src import analyzer
from src.aggregator import merge
from src.config import Config
from src.cost import Meter
from src.main import Shutdown
from src.media import gemini_clip, probe
from src.schemas import Chunk

from .providers import qwen
from .scan import digest


def clips(plan, duration):
    start, end = plan["start"], plan["end"]
    if not 0 <= start < end <= duration:
        raise ValueError("Invalid experiment interval")
    previous = start
    for a, b in plan["windows"]:
        if (
            not isinstance(a, int)
            or not isinstance(b, int)
            or not previous <= a < b <= end
        ):
            raise ValueError("Expected sorted non-overlapping candidate intervals")
        while a + 20 < b:
            yield a, a + 20
            a += 18
        yield a, b
        previous = b


def run(args):
    plan = json.loads(args.plan.read_text())
    if digest(args.video) != plan["source_sha256"]:
        raise ValueError("Plan belongs to different footage")
    windows = list(clips(plan, probe(args.video)))
    if not windows:
        raise ValueError("Empty plan")
    local = args.provider == "qwen"
    model = args.model or (
        os.getenv("QWEN_MODEL")
        if local
        else os.getenv("GEMINI_MODEL", "gemini-3.8-flash")
    )
    if not model:
        raise ValueError("Supply --model for the local server")
    if not local and not os.getenv("GEMINI_API_KEY"):
        raise ValueError("Set GEMINI_API_KEY before using Gemini")
    cfg = Config(
        media_request_id="0" * 36,
        job_id="experiment",
        s3_bucket="local",
        gemini_api_key="unused" if local else os.environ["GEMINI_API_KEY"],
        gemini_model=model,
        home_jersey_color=args.home_color,
        away_jersey_color=args.away_color,
        video_fps=args.fps,
        gemini_media_resolution="MEDIUM",
        gemini_thinking_level="LOW",
        input_usd_per_million=args.input_rate
        or (None if local else os.getenv("INPUT_USD_PER_MILLION")),
        output_usd_per_million=args.output_rate
        or (None if local else os.getenv("OUTPUT_USD_PER_MILLION")),
        job_budget_usd=args.budget or (None if local else os.getenv("JOB_BUDGET_USD")),
    )
    stamp = hashlib.sha256(
        json.dumps(
            [
                cfg.checkpoint_fingerprint(plan),
                args.provider,
                plan["start"],
                plan["end"],
                windows,
            ],
            sort_keys=True,
        ).encode()
    ).hexdigest()
    out = args.out
    out.mkdir(exist_ok=True, parents=True)
    marker = out / "fingerprint"
    if marker.exists() and marker.read_text() != stamp:
        raise ValueError("Use a separate output directory for each plan and model")
    if not marker.exists() and any(out.iterdir()):
        raise ValueError("Use an empty output directory")
    marker.write_text(stamp)
    state = {
        "provider": args.provider,
        "model": model,
        "partial": True,
        "token_usage": Counter(),
        "plan": plan,
        "clip_count": len(windows),
    }
    meter = Meter(cfg, state)
    state.pop("analysis_settings")
    state["fps"] = args.fps
    events = []
    previous = 0
    api = None
    started = time.monotonic()
    with TemporaryDirectory() as tmp:
        try:
            for i, (start, end) in enumerate(windows):
                dest = out / f"chunk_{i}.json"
                resumed = dest.exists()
                if resumed:
                    chunk = Chunk.model_validate_json(dest.read_text())
                    if (chunk.start, chunk.end, chunk.fingerprint) != (
                        start,
                        end,
                        stamp,
                    ):
                        raise ValueError("Invalid local checkpoint")
                else:
                    if not meter.allowed():
                        raise ValueError(
                            "Budget reached or missing usage. Saved clips can be reused."
                        )
                    if local:
                        plays, usage = qwen(cfg, args.video, start, end)
                    else:
                        if api is None:
                            api = analyzer.client(cfg)
                        with gemini_clip(
                            api, args.video, start, end, Shutdown(), directory=Path(tmp)
                        ) as uri:
                            plays, usage = analyzer.analyze(
                                api, cfg, start, end, clip_uri=uri
                            )
                    chunk = Chunk(
                        start=start,
                        end=end,
                        fingerprint=stamp,
                        events=plays,
                        usage=usage,
                    )
                if any(not start <= e.seconds < end for e in chunk.events):
                    raise ValueError("Timestamp outside clip")
                if not resumed:
                    pending = dest.with_suffix(".tmp")
                    pending.write_text(chunk.model_dump_json())
                    pending.replace(dest)
                merge(events, chunk, previous)
                previous = end
                meter.record(chunk.usage, resumed)
                state.update(
                    completed=i + 1,
                    attempt_seconds=round(time.monotonic() - started, 2),
                )
                (out / "usage.json").write_text(json.dumps(state, indent=2))
                print(
                    i + 1,
                    "/",
                    len(windows),
                    start,
                    end,
                    "resumed" if resumed else "analyzed",
                    flush=True,
                )
        finally:
            if api:
                api.close()
    (out / "events.json").write_text(
        json.dumps([e.model_dump() for e in events], indent=2)
    )
    print("Partial candidate results in", out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument("--plan", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--provider", required=True, choices=["qwen", "gemini"])
    parser.add_argument("--model")
    parser.add_argument("--home-color", required=True)
    parser.add_argument("--away-color", required=True)
    parser.add_argument("--fps", type=int, choices=[1, 2, 3, 4], default=2)
    parser.add_argument("--input-rate", type=float)
    parser.add_argument("--output-rate", type=float)
    parser.add_argument("--budget", type=float)
    run(parser.parse_args())


if __name__ == "__main__":
    main()
