"""Audit and optionally fill missing MP4 checkpoints without invoking Gemini or ECS."""

import argparse
import json
import os
import re
from collections import defaultdict
from pathlib import Path

import boto3
from botocore.exceptions import BotoCoreError, ClientError
from pydantic import ValidationError

from .config import Config
from .schemas import Chunk

JOB = r"[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}"
KEY = re.compile(
    rf"jobs/({JOB})/(checkpoints/(?:media\.json|last_interruption\.json|chunk_\d+\.json)|output/job_manifest\.json)"
)


def recover(s3, bucket, target, home, away, fps, seconds, overlap, apply=False):
    files = defaultdict(set)
    for page in s3.get_paginator("list_objects_v2").paginate(
        Bucket=bucket, Prefix="jobs/"
    ):
        for item in page.get("Contents", []):
            match = KEY.fullmatch(item["Key"])
            if match:
                files[match[1]].add(match[2])

    def read(job, name):
        with s3.get_object(Bucket=bucket, Key=f"jobs/{job}/{name}")["Body"] as body:
            data = json.load(body)
        if not isinstance(data, dict):
            raise TypeError("Invalid checkpoint object")
        return data

    media = "checkpoints/media.json"
    interrupted = "checkpoints/last_interruption.json"
    manifest = "output/job_manifest.json"
    if (
        target not in files
        or media not in files[target]
        or interrupted not in files[target]
    ):
        raise ValueError(
            "Need the failed MP4 job's media.json and last_interruption.json. Check the bucket, job ID and retention window."
        )
    if manifest in files[target]:
        raise ValueError(
            "Target already has a completion manifest. Inspect its outputs first."
        )
    meta = read(target, media)
    state = read(target, interrupted)
    if state["job_id"] != target or state["source_sha256"] != meta["source_sha256"]:
        raise ValueError("Inconsistent target metadata")
    cfg = Config(
        job_id=target,
        s3_bucket=bucket,
        gemini_api_key="offline",
        media_request_id="0" * 36,
        video_duration_seconds=state["video_duration_seconds"],
        start_from_seconds=state.get("start_from_seconds", 0),
        gemini_model=state["model"],
        gemini_media_resolution=state.get("analysis_settings", {}).get(
            "resolution", "HIGH"
        ),
        gemini_thinking_level=state.get("analysis_settings", {}).get(
            "thinking", "DEFAULT"
        ),
        home_jersey_color=home,
        away_jersey_color=away,
        video_fps=fps,
        chunk_seconds=seconds,
        overlap_seconds=overlap,
    )

    def fingerprint(job, info):
        return cfg.model_copy(
            update={"job_id": job, "youtube_url": info.get("youtube_url")}
        ).checkpoint_fingerprint(info)

    expected = fingerprint(target, meta)
    if expected != state["fingerprint"]:
        raise ValueError(
            "Target settings mismatch. Check exact jersey labels, FPS, chunk and overlap seconds."
        )
    windows = list(cfg.windows())

    def checked(job, name, index, digest):
        chunk = Chunk.model_validate(read(job, name))
        if (
            chunk.fingerprint != digest
            or (chunk.start, chunk.end) != windows[index]
            or any(not chunk.start <= e.seconds < chunk.end for e in chunk.events)
        ):
            raise ValueError(
                "Checkpoint does not match recording, settings or interval"
            )
        return chunk

    existing = set()
    missing = {}
    for index in range(len(windows)):
        name = f"checkpoints/chunk_{index}.json"
        if name in files[target]:
            checked(target, name, index, expected)
            existing.add(index)
        else:
            missing[index] = name
    print(f"{target} · {len(existing)}/{len(windows)} verified in target")
    selected = {}
    for job in sorted(files):
        if job == target:
            continue
        if media not in files[job]:
            print(job, "· no MP4 metadata")
            continue
        info = read(job, media)
        if info.get("source_sha256") != meta["source_sha256"]:
            print(job, "· different recording")
            continue
        digest = fingerprint(job, info)
        new = 0
        rejected = 0
        for i, name in missing.items():
            if name not in files[job] or i in selected:
                continue
            try:
                chunk = checked(job, name, i, digest)
            except (TypeError, ValueError):
                rejected += 1
                continue
            selected[i] = (job, chunk)
            new += 1
        print(f"{job} · {new} additional chunks, {rejected} incompatible")
    pending = sorted(set(missing) - set(selected))
    print(
        f"Reusable: {len(existing) + len(selected)}/{len(windows)} · still missing: {len(pending)}"
    )
    for i, (job, chunk) in sorted(selected.items()):
        print(f"chunk_{i}.json · {chunk.start}–{chunk.end}s from {job}")
    if not apply:
        print("Preview only. No writes or Gemini requests.")
        return
    for i, (job, chunk) in sorted(selected.items()):
        s3.put_object(
            Bucket=bucket,
            Key=f"jobs/{target}/{missing[i]}",
            IfNoneMatch="*",
            ContentType="application/json",
            Tagging="clutchline=job-artifact",
            Body=chunk.model_copy(update={"fingerprint": expected})
            .model_dump_json()
            .encode(),
        )
        print(f"Imported chunk {i} from {job}")
    print("Import finished. Resume the original command with --job-id", target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--job-id", required=True)
    parser.add_argument("--home-color", required=True)
    parser.add_argument("--away-color", required=True)
    parser.add_argument("--fps", type=float, default=4)
    parser.add_argument("--chunk-seconds", type=int, default=180)
    parser.add_argument("--overlap-seconds", type=int, default=15)
    parser.add_argument(
        "--apply",
        action="store_true",
        help="Write only missing target chunks after verification",
    )
    args = parser.parse_args()
    settings = Path(".env.aws")
    env = (
        dict(
            line.split("=", 1)
            for line in settings.read_text().splitlines()
            if "=" in line
        )
        if settings.exists()
        else {}
    )
    bucket = os.getenv("S3_BUCKET") or env.get("S3_BUCKET")
    if not bucket:
        parser.error("Set S3_BUCKET or load the deployment's .env.aws")
    try:
        s3 = boto3.client(
            "s3",
            region_name=os.getenv("AWS_DEFAULT_REGION")
            or env.get("AWS_DEFAULT_REGION"),
        )
        recover(
            s3,
            bucket,
            args.job_id,
            args.home_color,
            args.away_color,
            args.fps,
            args.chunk_seconds,
            args.overlap_seconds,
            args.apply,
        )
    except ValidationError:
        parser.error(
            "Invalid settings or corrupt target chunk. Inspect the original job."
        )
    except (ClientError, BotoCoreError, TypeError, ValueError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
