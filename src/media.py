"""Ingest an MP4 on ephemeral disk and send bounded clips to Gemini."""

import hashlib
import ipaddress
import json
import math
import re
import shutil
import socket
import subprocess
import time
from contextlib import contextmanager
from urllib.parse import urljoin, urlsplit

import urllib3
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

from .progress import Transfer, log

MIB = 1024**2


def download(url, path, limit, stop):
    """Pin each HTTPS connection to a verified public IPv4 address, including redirects."""
    for _ in range(6):
        u = urlsplit(url)
        if (
            u.scheme != "https"
            or not u.hostname
            or u.username is not None
            or u.port not in (None, 443)
            or "\\" in u.netloc
            or u.fragment
        ):
            raise ValueError("Expected a direct HTTPS video URL on port 443")
        ip = socket.gethostbyname(u.hostname)
        address = ipaddress.ip_address(ip)
        if not address.is_global or address.is_multicast:
            raise ValueError("Video host must resolve to a public address")
        with urllib3.HTTPSConnectionPool(
            ip,
            server_hostname=u.hostname,
            assert_hostname=u.hostname,
            timeout=urllib3.Timeout(connect=10, read=90),
        ) as pool:
            target = (u.path or "/") + ("?" + u.query if u.query else "")
            response = pool.urlopen(
                "GET",
                target,
                headers={"Host": u.hostname, "Accept-Encoding": "identity"},
                preload_content=False,
                redirect=False,
                retries=False,
            )
            try:
                if response.status in (301, 302, 303, 307, 308):
                    url = urljoin(url, response.headers["Location"])
                    continue
                if response.status != 200:
                    raise ValueError(f"MP4 download returned HTTP {response.status}")
                size = int(response.headers.get("Content-Length", 0))
                if size > limit:
                    raise ValueError("MP4 exceeds the configured size limit")
                progress = Transfer(stop, size)
                with path.open("wb") as f:
                    for block in response.stream(MIB, decode_content=False):
                        if f.tell() + len(block) > limit:
                            raise ValueError("MP4 exceeds the configured size limit")
                        f.write(block)
                        progress(len(block))
                return
            finally:
                response.close()
    raise ValueError("Too many MP4 redirects")


def probe(path):
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-protocol_whitelist",
            "file",
            "-f",
            "mov",
            "-select_streams",
            "V:0",
            "-show_entries",
            "stream=width,height,duration:format=duration",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        timeout=90,
        check=False,
    )
    if result.returncode:
        raise ValueError("FFprobe could not read an MP4")
    data = json.loads(result.stdout)
    if not data.get("streams"):
        raise ValueError("MP4 contains no video")
    stream = data["streams"][0]
    duration = float(stream.get("duration") or data["format"].get("duration", 0))
    if not 0 < duration <= 43200 or not stream.get("width") or not stream.get("height"):
        raise ValueError("Expected playable video up to 12 hours")
    return math.ceil(duration)


def youtube_upload(path, req, stop):
    api = build(
        "youtube",
        "v3",
        credentials=Credentials(token=req["token"]),
        cache_discovery=False,
    )
    media = MediaFileUpload(
        str(path), mimetype="video/mp4", chunksize=16 * MIB, resumable=True
    )
    try:
        request = api.videos().insert(
            part="snippet,status",
            notifySubscribers=False,
            body={
                "snippet": {"title": req["title"], "categoryId": "17"},
                "status": {"privacyStatus": req["privacy"]},
            },
            media_body=media,
        )
        result = None
        while result is None:
            stop.check()
            _, result = request.next_chunk(num_retries=4)
        if result.get("status", {}).get("uploadStatus") in (
            "failed",
            "rejected",
            "deleted",
        ):
            raise ValueError("YouTube rejected the upload")
        return {
            "youtube_url": "https://www.youtube.com/watch?v=" + result["id"],
            "youtube_privacy": result.get("status", {}).get("privacyStatus", "unknown"),
        }
    finally:
        media.stream().close()
        api.close()


def prepare(cfg, store, path, stop):
    root = f"ingest/{cfg.media_request_id}/"

    def remove(name):
        store.client.delete_object(Bucket=store.bucket, Key=root + name)

    req = store.read(root + "request.json")
    remove("request.json")
    if req["job"] != cfg.job_id or req["privacy"] not in (
        "private",
        "unlisted",
        "public",
    ):
        raise ValueError("Invalid media request")
    limit = min(
        40 * 1024 * MIB,
        int(req["limit"]) * 1024 * MIB,
        shutil.disk_usage(path.parent).free - 3 * 1024 * MIB,
    )
    if req.get("url"):
        download(req["url"], path, limit, stop)
    else:
        key = root + "source.mp4"
        try:
            size = store.client.head_object(Bucket=store.bucket, Key=key)[
                "ContentLength"
            ]
            if size > limit:
                raise ValueError("Insufficient disk or oversized input")
            store.client.download_file(
                store.bucket, key, str(path), Callback=Transfer(stop, size)
            )
        finally:
            remove("source.mp4")
    stop.check()
    log("probing_mp4", size=path.stat().st_size)
    total = probe(path)
    end = cfg.video_duration_seconds or total
    if not cfg.start_from_seconds < end <= total:
        raise ValueError("Analysis range is outside the video")
    log("checking_mp4", duration=total)
    with path.open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    meta = {
        "source_sha256": digest,
        "source_duration_seconds": total,
        "upload": req["upload"],
    }
    replay = req.get("replay")
    if replay is not None:
        if (
            req["upload"]
            or not re.fullmatch(r"[a-zA-Z0-9_-]{11}", replay["id"])
            or replay["privacy"] not in ("public", "unlisted")
        ):
            raise ValueError("Invalid YouTube replay")
        if abs(total - replay["duration"]) > 1:
            raise ValueError("YouTube replay and MP4 durations differ")
        meta.update(
            youtube_url="https://www.youtube.com/watch?v=" + replay["id"],
            youtube_privacy=replay["privacy"],
        )
    prev = store.read(store.prefix + "checkpoints/media.json", optional=True)
    if (
        prev
        and not req["upload"]
        and prev.get("youtube_url") != meta.get("youtube_url")
    ):
        raise ValueError("Use a new job ID when changing YouTube replays")
    if req.get("calibration") and req["calibration"].get("source_sha256") != digest:
        raise ValueError("Court calibration belongs to another source file")
    if prev is not None:
        if any(prev.get(k) != v for k, v in meta.items()) or (
            req["upload"]
            and (
                prev.get("title") != req["title"]
                or prev.get("requested_privacy") != req["privacy"]
            )
        ):
            raise ValueError(
                "Job ID already belongs to a different MP4 or upload configuration"
            )
        meta = prev
    else:
        if (
            store.read(store.prefix + "checkpoints/chunk_0.json", optional=True)
            is not None
        ):
            raise ValueError("Use a new job ID for an MP4")
        if req["upload"]:
            meta.update(title=req["title"], requested_privacy=req["privacy"])
            log("youtube_upload")
            meta.update(youtube_upload(path, req, stop))
        store.checkpoint("media.json", meta)
    return (
        cfg.model_copy(
            update={
                "youtube_url": meta.get("youtube_url"),
                "video_duration_seconds": end,
            }
        ),
        meta,
        req.get("calibration"),
    )


def clip(path, out, start, end):
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-y",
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
            "scale=w='min(iw,1920)':h='min(ih,1080)':force_original_aspect_ratio=decrease:force_divisible_by=2",
            "-c:v",
            "libx264",
            "-threads",
            "6",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            "veryfast",
            "-crf",
            "18",
            "-maxrate",
            "14M",
            "-bufsize",
            "28M",
            "-movflags",
            "+faststart",
            str(out),
        ],
        stderr=subprocess.PIPE,
        timeout=1800,
        check=True,
    )
    if not 0 < out.stat().st_size < 1900 * MIB:
        raise ValueError("Invalid clip size. Reduce CHUNK_SECONDS.")


@contextmanager
def gemini_clip(api, path, start, end, stop, directory=None):
    out = (directory or path.parent) / "clip.mp4"
    log("encoding_clip")
    clip(path, out, start, end)
    stop.check()
    log("gemini_upload", size=out.stat().st_size)
    uploaded = api.files.upload(file=out, config={"mime_type": "video/mp4"})
    try:
        log("gemini_processing")
        deadline = time.monotonic() + 600
        while uploaded.state == "PROCESSING" and time.monotonic() < deadline:
            stop.check()
            time.sleep(3)
            uploaded = api.files.get(name=uploaded.name)
        if uploaded.state != "ACTIVE" or not uploaded.uri:
            raise ValueError("Gemini did not finish processing the video clip")
        yield uploaded.uri
    finally:
        out.unlink(missing_ok=True)
        try:
            api.files.delete(name=uploaded.name)
        except Exception:  # noqa: BLE001 - remote cleanup must not discard a completed call
            print('{"message":"gemini_clip_cleanup_pending"}', flush=True)
