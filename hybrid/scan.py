"""Local candidate discovery. All coordinates are normalized to the source frame."""

import argparse
import hashlib
import json
import math
import re
from pathlib import Path

import cv2


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def windows(markers, start, end, before=8, after=6):
    result = []
    for t in sorted(set(markers)):
        a, b = max(start, t - before), min(end, t + after)
        if a >= b:
            continue
        if result and result[-1][1] >= a:
            result[-1][1] = max(result[-1][1], b)
        else:
            result.append([a, b])
    return result


def box(value):
    x, y, w, h = map(float, value.split(","))
    if not (0 <= x < x + w <= 1 and 0 <= y < y + h <= 1):
        raise argparse.ArgumentTypeError(
            "Use normalized x,y,width,height within the frame"
        )
    return x, y, w, h


def crop(frame, rect):
    x, y, w, h = rect
    height, width = frame.shape[:2]
    return frame[
        int(y * height) : int((y + h) * height), int(x * width) : int((x + w) * width)
    ]


def digits(reader, image):
    if image.size == 0:
        return None
    for item in reader.predict(input=image):
        text = str(item["rec_text"]).strip()
        if re.fullmatch("[0-9]{1,3}", text) and float(item["rec_score"]) >= 0.9:
            return text
    return None


def inspect_frame(result, reader, hoops):
    people = []
    balls = []
    for obj in result.boxes:
        label = result.names[int(obj.cls.item())].lower()
        x, y, w, h = obj.xywhn[0].tolist()
        if label in {"basketball", "sports ball", "ball"}:
            balls.append((x, y))
        if label in {"person", "player"} and obj.id is not None:
            person = {"track": int(obj.id.item()), "box": [x - w / 2, y - h / 2, w, h]}
            if reader is not None and h * result.orig_shape[0] >= 90:
                number = digits(
                    reader,
                    crop(
                        result.orig_img,
                        (max(0, x - w * 0.3), max(0, y - h * 0.31), w * 0.6, h * 0.32),
                    ),
                )
                if number and len(number) <= 2:
                    person["jersey_hint"] = number
            people.append(person)
        if label in {"hoop", "basket", "rim"}:
            hoops = hoops + [(x - w, y - h, 2 * w, 2 * h)]
    near = any(
        a <= x <= a + w and b <= y <= b + h for a, b, w, h in hoops for x, y in balls
    )
    return people, balls, near


def scan(args):
    from ultralytics import YOLO

    reader = None
    if args.ocr or args.score:
        from paddleocr import TextRecognition

        reader = TextRecognition(model_name="PP-OCRv5_mobile_rec", device="cpu")
    detector = YOLO(args.weights)
    cap = cv2.VideoCapture(str(args.video))
    fps = cap.get(cv2.CAP_PROP_FPS)
    if not cap.isOpened() or not fps > 0:
        raise ValueError("Cannot decode video")
    markers = []
    previous = {}
    start = args.start
    end = math.ceil(cap.get(cv2.CAP_PROP_FRAME_COUNT) / fps)
    if args.end is not None:
        end = min(end, args.end)
    if not 0 <= start < end:
        raise ValueError("Invalid scan interval")
    args.out.mkdir(parents=True, exist_ok=True)
    source = digest(args.video)
    stride = max(1, round(fps / args.fps))
    with (args.out / "tracks.jsonl").open("w") as stream:
        cap.set(cv2.CAP_PROP_POS_MSEC, start * 1000)
        i = 0
        while cap.grab():
            i += 1
            if (i - 1) % stride:
                continue
            ok, frame = cap.retrieve()
            if not ok:
                raise ValueError("Frame decode failed")
            t = cap.get(cv2.CAP_PROP_POS_MSEC) / 1000
            if t >= end:
                break
            if t < start:
                continue
            result = detector.track(
                frame, persist=True, tracker="bytetrack.yaml", verbose=False, conf=0.15
            )[0]
            people, balls, near = inspect_frame(
                result, reader if args.ocr else None, args.hoop
            )
            reasons = []
            if near:
                reasons.append("ball_near_hoop")
            if balls and len(people) >= 2 and not args.hoop and not args.score:
                reasons.append("ball_in_play")
            scores = []
            for j, area in enumerate(args.score):
                value = digits(reader, crop(frame, area))
                scores.append(value)
                if value is None:
                    continue
                n = int(value)
                old, pending = previous.get(j, (None, None))
                if n == pending:
                    if old is not None and 1 <= n - old <= 3:
                        reasons.append("score_change")
                    old = n
                previous[j] = old, n
            if reasons:
                markers.append(int(t))
            print(
                json.dumps(
                    {
                        "seconds": round(t, 3),
                        "people": people,
                        "balls": balls,
                        "scores": scores,
                        "reasons": reasons,
                    }
                ),
                file=stream,
            )
    cap.release()
    spans = windows(markers, start, end)
    if not spans:
        raise ValueError(
            "No candidates found. Check tracks.jsonl and detector settings before analysis."
        )
    plan = {"source_sha256": source, "start": start, "end": end, "windows": spans}
    dest = args.out / "plan.json"
    dest.write_text(json.dumps(plan, indent=2))
    print(dest, "· selected seconds", sum(b - a for a, b in spans), "of", end - start)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument("--weights", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--start", type=int, default=0, help="Absolute seconds")
    parser.add_argument("--end", type=int)
    parser.add_argument("--fps", type=int, choices=range(1, 16), default=4)
    parser.add_argument("--hoop", type=box, action="append", default=[])
    parser.add_argument("--score", type=box, action="append", default=[])
    parser.add_argument("--ocr", action="store_true")
    scan(parser.parse_args())


if __name__ == "__main__":
    main()
