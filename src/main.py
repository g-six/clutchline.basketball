import json
import os
import re
import signal
import sys
import time
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory

from botocore.exceptions import ClientError
from pydantic import ValidationError

from . import analyzer
from .aggregator import export, merge
from .config import Config
from .cost import Meter
from .progress import log
from .s3_io import Store
from .schemas import Chunk, Roster


class Stopped(BaseException):
    pass


class Shutdown:
    requested = False
    interruptible = False

    def handle(self, signum, frame):
        self.requested = True
        if self.interruptible:
            raise Stopped()

    def check(self):
        if self.requested:
            raise Stopped()


def run(cfg, store, stop):
    started = time.monotonic()
    if not cfg.media_request_id:
        return process(cfg, store, stop, started)
    from .media import prepare

    with TemporaryDirectory(prefix="video-") as tmp:
        path = Path(tmp) / "game.mp4"
        stop.interruptible = True
        try:
            log("preparing_mp4", job_id=cfg.job_id)
            cfg, meta, calibration = prepare(cfg, store, path, stop)
        finally:
            stop.interruptible = False
        log("mp4_ready", job_id=cfg.job_id, youtube_url=cfg.youtube_url)
        return process(cfg, store, stop, started, path, meta, calibration)


def process(cfg, store, stop, started, path=None, meta=None, calibration=None):
    fingerprint = cfg.checkpoint_fingerprint(meta)
    state = {
        "job_id": cfg.job_id,
        "fingerprint": fingerprint,
        "chunks_processed": 0,
        "chunks_resumed": 0,
        "video_duration_seconds": cfg.video_duration_seconds,
        "start_from_seconds": cfg.start_from_seconds,
        "model": cfg.gemini_model,
        "token_usage": Counter(),
    }
    state.update(meta or {})
    meter = Meter(cfg, state)
    events = []
    api = None
    previous_end = 0
    try:
        roster = (
            Roster.model_validate(store.read(cfg.roster_s3_key))
            if cfg.roster_s3_key
            else Roster()
        )
        windows = list(cfg.windows())
        log(
            "analysis_plan",
            total=len(windows),
            start=cfg.start_from_seconds,
            end=cfg.video_duration_seconds,
        )
        gpu_root = None
        if cfg.analysis_engine == "qwen":
            from . import spot

            gpu_root = spot.prepare(cfg, store, stop, path, windows, fingerprint, state)
        for index, (start, end) in enumerate(windows):
            stop.check()
            log("chunk_start", index=index, total=len(windows), start=start, end=end)
            name = f"chunk_{index}.json"
            raw = store.read(store.prefix + "checkpoints/" + name, optional=True)
            chunk = None
            if raw is None and gpu_root:
                chunk = spot.candidate(
                    store, gpu_root, index, start, end, fingerprint, cfg.gemini_fallback
                )
            if raw is None and chunk is None:
                if gpu_root and not cfg.gemini_fallback:
                    raise ValueError("Gemini fallback is disabled")
                if not meter.allowed():
                    log(
                        "budget_stop",
                        job_id=cfg.job_id,
                        limit=cfg.job_budget_usd,
                        spent=state["estimated_job_usd"],
                    )
                    raise ValueError(
                        "Job budget reached or usage missing. Check billing before resuming."
                    )
                stop.interruptible = True
                try:
                    stop.check()
                    if api is None:
                        api = analyzer.client(cfg)
                    if path:
                        from .media import gemini_clip

                        with gemini_clip(api, path, start, end, stop) as uri:
                            log("gemini_analysis")
                            plays, usage = analyzer.analyze(
                                api, cfg, start, end, clip_uri=uri
                            )
                    else:
                        log("gemini_analysis")
                        plays, usage = analyzer.analyze(api, cfg, start, end)
                finally:
                    stop.interruptible = False
                if gpu_root:
                    usage["provider"] = "gemini"
                chunk = Chunk(
                    events=plays,
                    usage=usage,
                    fingerprint=fingerprint,
                    start=start,
                    end=end,
                )
            elif raw is not None:
                chunk = Chunk.model_validate(raw)
                if (chunk.fingerprint, chunk.start, chunk.end) != (
                    fingerprint,
                    start,
                    end,
                ):
                    raise ValueError("Checkpoint configuration mismatch")
                state["chunks_resumed"] += 1
            if any(not start <= e.seconds < end for e in chunk.events):
                raise ValueError("Timestamp outside chunk")
            if raw is None:
                store.checkpoint(name, chunk.model_dump())
            state["chunks_processed"] += 1
            if gpu_root and chunk.usage.get("provider") == "gemini":
                state["fallback_chunks"].append(index)
            amount = meter.record(chunk.usage, raw is not None)
            if state.get("estimated_job_usd") is not None:
                state["projected_job_usd"] = round(
                    state["estimated_job_usd"] * len(windows) / (index + 1), 6
                )
            log(
                "chunk_complete",
                job_id=cfg.job_id,
                index=index,
                total=len(windows),
                end=end,
                resumed=raw is not None,
                event_count=len(chunk.events),
                tokens=chunk.usage.get("total_token_count"),
                estimated_chunk_usd=amount,
                estimated_job_usd=state.get("estimated_job_usd"),
                estimated_attempt_usd=state.get("estimated_attempt_usd"),
                projected_job_usd=state.get("projected_job_usd"),
            )
            merge(events, chunk, previous_end)
            previous_end = end
        stop.check()
        folder = Path("/tmp") / cfg.job_id
        folder.mkdir(exist_ok=True, mode=0o700)
        state.update(
            status="success",
            event_count=len(events),
            duration_seconds=round(time.monotonic() - started, 3),
        )
        log("export", event_count=len(events))
        export(folder, events, cfg, roster, state, calibration)
        if (
            os.getenv("SITE_BUCKET")
            and os.getenv("PUBLISH_SITE", "true").lower() == "true"
        ):
            from .site import publish

            swatches = {
                side: os.environ[side + "_HEX"]
                for side in ("HOME", "AWAY")
                if os.getenv(side + "_HEX")
            }
            if (
                path
                and not gpu_root
                and len(swatches) < 2
                and events
                and meter.allowed()
            ):
                log("jersey_sampling")
                from .jersey import extract

                stop.interruptible = True
                try:
                    sampled, usage = extract(
                        api or analyzer.client(cfg), cfg, path, events, stop
                    )
                    if usage:
                        meter.record(usage)
                    state["sampled_jersey_hex"] = sampled
                    swatches = {**sampled, **swatches}
                except Exception as exc:  # noqa: BLE001 - optional styling must not block stats
                    log("jersey_color_fallback", error=type(exc).__name__)
                finally:
                    stop.interruptible = False
            state["jersey_hex"] = swatches
            log("publishing_site")
            state["site_url"] = publish(
                store.client,
                os.environ["SITE_BUCKET"],
                os.environ["SITE_URL"],
                cfg.job_id,
                folder,
                {"HOME": cfg.home_jersey_color, "AWAY": cfg.away_jersey_color},
                cfg.youtube_url,
                bool(meta)
                and (
                    state.get("youtube_privacy") not in ("public", "unlisted")
                    or state.get("requested_privacy") == "private"
                ),
                stop.check,
                swatches,
            )
            (folder / "job_manifest.json").write_text(json.dumps(state, indent=2))
        extra = ("shot_chart.csv", "unresolved_shot_locations.csv") if meta else ()
        log("saving_outputs")
        for filename in (
            "events.csv",
            "events.json",
            "player_box_score.csv",
            "unknown_events.csv",
            "game_report.html",
            "team_box_score.csv",
            "summary_report.md",
            *extra,
            "job_manifest.json",
        ):
            stop.check()
            path = folder / filename
            mime = {
                ".html": "text/html; charset=utf-8",
                ".csv": "text/csv",
                ".md": "text/markdown",
                ".json": "application/json",
            }
            store.put("output/" + filename, path.read_bytes(), mime[path.suffix])
        log("complete", **state)
    except (Stopped, Exception):
        state.update(
            status="stopped" if stop.requested else "failed",
            duration_seconds=round(time.monotonic() - started, 3),
        )
        log("interrupted", **state)
        store.checkpoint("last_interruption.json", state)
        raise
    finally:
        if api:
            api.close()


def gemini_failure(exc):
    # Log only selected provider fields. SDK response objects can contain headers.
    message = str(exc.message or "")
    key = os.environ.get("GEMINI_API_KEY", "").strip()
    if key:
        message = message.replace(key, "[redacted]")
    message = re.sub(r"(?i)https?://\S+|AIza[\w-]{30,}", "[redacted]", message)
    message = re.sub(
        r"(?i)(?:api[_ -]?key|x-goog-api-key|authorization)\s*[:=]\s*(?:bearer )?\S+",
        "[redacted]",
        message,
    )
    return {
        "http_status": exc.code,
        "gemini_status": exc.status,
        "gemini_message": " ".join(message.split())[:800],
    }


def main():
    stop = Shutdown()
    signal.signal(signal.SIGTERM, stop.handle)
    try:
        cfg = Config.load()
        run(cfg, Store(cfg), stop)
        return int(stop.requested)
    except Stopped:
        log("sigterm")
    except Exception as exc:  # noqa: BLE001 - process boundary
        # Never print SDK request data, credentials or environment values.
        details = {}
        if isinstance(exc, ValidationError):
            details["fields"] = [e["loc"] for e in exc.errors(include_input=False)]
        if isinstance(exc, ClientError):
            details["aws_error"] = exc.response.get("Error", {}).get("Code")
            details["aws_operation"] = exc.operation_name
            details["aws_request_id"] = exc.response.get("ResponseMetadata", {}).get(
                "RequestId"
            )
        if isinstance(exc, analyzer.errors.APIError):
            details.update(gemini_failure(exc))
        if type(exc) is ValueError:
            details["reason"] = str(exc)
        log("failed", error=type(exc).__name__, **details)
    return 1


if __name__ == "__main__":
    sys.exit(main())
