import hashlib
import json
import os
import re
import signal
import sys
import time
from collections import Counter
from pathlib import Path

from pydantic import ValidationError

from . import analyzer
from .aggregator import export, merge
from .config import Config
from .s3_io import Store
from .schemas import Chunk, Roster


def log(message, **fields):
    print(json.dumps(dict(message=message, **fields)), flush=True)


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
    inputs = cfg.model_dump(
        exclude={"gemini_api_key", "roster_s3_key", "home_team_name", "away_team_name"}
    )
    # Keep existing full-video checkpoints compatible.
    if cfg.start_from_seconds == 0:
        inputs.pop("start_from_seconds")
    fingerprint = hashlib.sha256(
        json.dumps([1, inputs], sort_keys=True).encode()
    ).hexdigest()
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
    events = []
    api = None
    previous_end = 0
    try:
        roster = (
            Roster.model_validate(store.read(cfg.roster_s3_key))
            if cfg.roster_s3_key
            else Roster()
        )
        for index, (start, end) in enumerate(cfg.windows()):
            stop.check()
            name = f"chunk_{index}.json"
            raw = store.read(store.prefix + "checkpoints/" + name, optional=True)
            if raw is None:
                stop.interruptible = True
                try:
                    stop.check()
                    if api is None:
                        api = analyzer.client(cfg)
                    plays, usage = analyzer.analyze(api, cfg, start, end)
                finally:
                    stop.interruptible = False
                chunk = Chunk(
                    events=plays,
                    usage=usage,
                    fingerprint=fingerprint,
                    start=start,
                    end=end,
                )
            else:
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
            state["token_usage"].update(
                {
                    k: v
                    for k, v in chunk.usage.items()
                    if k.endswith("token_count") and isinstance(v, int)
                }
            )
            log(
                "chunk_complete",
                job_id=cfg.job_id,
                index=index,
                resumed=raw is not None,
                event_count=len(chunk.events),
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
        export(folder, events, cfg, roster, state)
        for filename in (
            "events.csv",
            "events.json",
            "player_box_score.csv",
            "team_box_score.csv",
            "summary_report.md",
            "job_manifest.json",
        ):
            stop.check()
            path = folder / filename
            mime = {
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
        if hasattr(exc, "response") and isinstance(exc.response, dict):
            details["aws_error"] = exc.response.get("Error", {}).get("Code")
        if isinstance(exc, analyzer.errors.APIError):
            details.update(gemini_failure(exc))
        if type(exc) is ValueError:
            details["reason"] = str(exc)
        log("failed", error=type(exc).__name__, **details)
    return 1


if __name__ == "__main__":
    sys.exit(main())
