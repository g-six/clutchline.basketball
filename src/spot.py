"""Fargate coordinator. Send only sampled frames and team colors to Batch."""

import json
import os
import re
import subprocess
import time
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4
from zipfile import ZipFile

import boto3
import urllib3

from .progress import log
from .schemas import Chunk

MODEL = "Qwen/Qwen2.5-VL-7B-Instruct"


def frames(path, start, end):
    with TemporaryDirectory() as tmp:
        subprocess.run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-protocol_whitelist",
                "file",
                "-f",
                "mov",
                "-ss",
                str(start),
                "-i",
                str(path),
                "-t",
                str(end - start),
                "-map",
                "0:V:0",
                "-an",
                "-vf",
                "fps=2,scale=560:420:force_original_aspect_ratio=decrease:force_divisible_by=2",
                "-q:v",
                "3",
                tmp + "/%03d.jpg",
            ],
            check=True,
            timeout=300,
        )
        images = sorted(Path(tmp).glob("*.jpg"))
        if not images or len(images) > 40:
            raise ValueError("Unexpected FFmpeg frame count")
        data = BytesIO()
        with ZipFile(data, "w") as archive:
            for image in images:
                archive.write(image, image.name)
        return data.getvalue()


def dispatch(batch, plan, store, stop, root, count):
    lease = plan.removeprefix(store.prefix) + ".lease"
    store.put(lease, json.dumps(time.time()).encode())
    job = batch.submit_job(
        jobName="qwen-" + uuid4().hex,
        jobQueue=os.environ["GPU_QUEUE"],
        jobDefinition=os.environ["GPU_DEFINITION"],
        tags={"clutchline": os.environ["GPU_STACK"]},
        containerOverrides={"environment": [{"name": "PLAN_KEY", "value": plan}]},
    )["jobId"]
    done = False
    try:
        started = time.monotonic()
        running = False
        previous = None
        renewed = started
        while True:
            stop.check()
            if time.monotonic() - renewed > 45:
                store.put(lease, json.dumps(time.time()).encode())
                renewed = time.monotonic()
            info = batch.describe_jobs(jobs=[job])["jobs"]
            status = info[0]["status"] if info else "SUBMITTED"
            running |= status == "RUNNING"
            progress = store.read(
                store.prefix + root + "results/" + job + ".json", optional=True
            )
            completed = (progress or {}).get("completed", 0)
            if (status, completed) != previous:
                log(
                    "gpu_status",
                    batch_id=job,
                    status=status,
                    completed=completed,
                    total=count,
                )
                previous = status, completed
            if status in ("SUCCEEDED", "FAILED"):
                done = True
                if status == "FAILED":
                    raise ValueError(
                        f"Batch GPU job {job} failed. Check GPU logs and resume."
                    )
                return job
            if time.monotonic() - started > (16200 if running else 1800):
                raise ValueError("GPU queue or run timeout")
            time.sleep(10)
    finally:
        if not done:
            batch.terminate_job(
                jobId=job, reason="Fargate coordinator stopped or timed out"
            )


def prepare(cfg, store, stop, path, windows, fingerprint, state):
    root = f"checkpoints/qwen/{fingerprint}/"
    pending = []
    for i, (start, end) in enumerate(windows):
        stop.check()
        raw = store.read(store.prefix + f"checkpoints/chunk_{i}.json", optional=True)
        if raw is not None:
            chunk = Chunk.model_validate(raw)
            if (chunk.fingerprint, chunk.start, chunk.end) != (fingerprint, start, end):
                raise ValueError("Checkpoint configuration mismatch")
        elif (
            store.read(store.prefix + root + f"results/{i}.json", optional=True) is None
        ):
            pending.append((i, start, end))
    revision = store.read(store.prefix + root + "revision.json", optional=True)
    if not revision and pending:
        response = urllib3.request(
            "GET", "https://huggingface.co/api/models/" + MODEL, timeout=20
        )
        if response.status != 200 or not re.fullmatch(
            "[0-9a-f]{40}", response.json().get("sha", "")
        ):
            raise ValueError("Cannot resolve Qwen model revision")
        revision = response.json()["sha"]
        store.put(root + "revision.json", json.dumps(revision).encode())
    state.update(
        model=MODEL,
        model_revision=revision,
        gemini_fallback=cfg.gemini_fallback,
        fallback_model=cfg.gemini_model if cfg.gemini_fallback else None,
        fallback_chunks=[],
    )
    if pending:
        for n, (i, start, end) in enumerate(pending, 1):
            stop.check()
            log("gpu_staging", index=n, total=len(pending))
            store.put(root + f"{i}.zip", frames(path, start, end), "application/zip")
        stop.check()
        key = root + uuid4().hex + ".json"
        store.put(
            key,
            json.dumps(
                {
                    "windows": pending,
                    "revision": revision,
                    "home": cfg.home_jersey_color,
                    "away": cfg.away_jersey_color,
                    "fallback": cfg.gemini_fallback,
                }
            ).encode(),
        )
        state["batch_id"] = dispatch(
            boto3.client("batch"), store.prefix + key, store, stop, root, len(pending)
        )
    return root


def candidate(store, root, index, start, end, fingerprint, fallback):
    raw = store.read(store.prefix + root + f"results/{index}.json")
    if raw == {"invalid": True} and fallback:
        return None
    chunk = Chunk.model_validate(raw)
    if (chunk.fingerprint, chunk.start, chunk.end) != (fingerprint, start, end) or any(
        not start <= e.seconds < end for e in chunk.events
    ):
        raise ValueError("GPU result does not match window")
    if fallback and any(
        e.jersey_number == "UNKNOWN" or e.number_visibility_confidence < 0.7
        for e in chunk.events
    ):
        return None
    return chunk
