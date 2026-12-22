"""Prepare a time-limited local plan without invoking a model."""

import argparse
import json
import os
import re
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory

from src.main import Shutdown
from src.media import download, probe

from .scan import digest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--video-file", type=Path)
    parser.add_argument("--out", type=Path, default=Path("results/pilot"))
    parser.add_argument("--start-from", default="00:38")
    parser.add_argument("--seconds", type=int, default=60)
    args = parser.parse_args()
    if (
        not re.fullmatch(r"\d{2,}:[0-5]\d", args.start_from)
        or not 1 <= args.seconds <= 600
    ):
        parser.error("Use MM:SS and a 1–600 second sample")
    m, s = map(int, args.start_from.split(":"))
    start = m * 60 + s
    args.out.mkdir(exist_ok=True, parents=True)
    path = args.video_file or args.out / "game.mp4"
    if not args.video_file:
        if path.exists():
            parser.error(
                "Use --video-file to reuse the downloaded game or choose a fresh --out folder"
            )
        if not os.getenv("VIDEO_SOURCE_URL"):
            parser.error("Set VIDEO_SOURCE_URL in .env or supply --video-file")
        limit = min(
            int(os.getenv("MAX_VIDEO_SIZE_GB", "40")) * 1024**3,
            shutil.disk_usage(args.out).free - 512 * 1024**2,
        )
        with TemporaryDirectory(dir=args.out) as tmp:
            staged = Path(tmp) / "source.mp4"
            try:
                download(os.environ["VIDEO_SOURCE_URL"], staged, limit, Shutdown())
            except Exception as exc:  # noqa: BLE001 - signed URLs must stay private
                parser.error(
                    f"Download failed ({type(exc).__name__}). Check the URL, free space and size limit."
                )
            probe(staged)
            staged.chmod(0o600)
            os.link(staged, path)
    end = min(start + args.seconds, probe(path))
    if end <= start:
        parser.error("Start is beyond the recording")
    plan = {
        "source_sha256": digest(path),
        "start": start,
        "end": end,
        "windows": [[start, end]],
    }
    dest = args.out / "sample.json"
    dest.write_text(json.dumps(plan, indent=2))
    print(f"Prepared {dest} using {path} · seconds {start}–{end} · no model calls")


if __name__ == "__main__":
    main()
