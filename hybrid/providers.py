"""Run the same clip with Gemini or a local OpenAI-compatible vision server."""

import base64
import json
import os
from urllib.parse import urlsplit

import cv2
import httpx2 as httpx

from src.analyzer import instruction
from src.schemas import Plays


def local_endpoint():
    url = os.getenv("QWEN_ENDPOINT", "http://127.0.0.1:8000/v1/chat/completions")
    parts = urlsplit(url)
    if (
        parts.scheme not in {"http", "https"}
        or parts.hostname not in {"127.0.0.1", "localhost", "::1"}
        or parts.username
        or parts.query
        or parts.fragment
    ):
        raise ValueError("Use a loopback Qwen endpoint")
    return url


def qwen(cfg, path, start, end):
    url = local_endpoint()
    cap = cv2.VideoCapture(str(path))
    content = []
    try:
        for i in range(int((end - start) * cfg.video_fps)):
            t = i / cfg.video_fps
            cap.set(cv2.CAP_PROP_POS_MSEC, 1000 * (start + t))
            ok, image = cap.read()
            if not ok:
                break
            height, width = image.shape[:2]
            if width > 960:
                image = cv2.resize(image, (960, int(height * 960 / width)))
            ok, data = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 85])
            if not ok:
                raise ValueError("JPEG encoding failed")
            content.extend(
                [
                    {"type": "text", "text": f"Elapsed clip seconds {t:.2f}"},
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": "data:image/jpeg;base64,"
                            + base64.b64encode(data).decode()
                        },
                    },
                ]
            )
    finally:
        cap.release()
    if not content:
        raise ValueError("No frames available")
    content.append(
        {
            "type": "text",
            "text": "Return JSON matching " + json.dumps(Plays.model_json_schema()),
        }
    )
    body = {
        "model": cfg.gemini_model,
        "messages": [
            {"role": "system", "content": instruction(cfg, True)},
            {"role": "user", "content": content},
        ],
        "response_format": {"type": "json_object"},
        "temperature": 0,
    }
    with httpx.Client(timeout=360, trust_env=False) as client:
        result = client.post(url, json=body).raise_for_status().json()
    choice = result["choices"][0]
    if choice["finish_reason"] != "stop":
        raise ValueError("Incomplete Qwen response")
    events = Plays.model_validate_json(choice["message"]["content"]).events
    for e in events:
        e.player_name = None
        t = start + e.seconds
        e.timestamp = f"{t // 60:02}:{t % 60:02}"
    usage = result.get("usage") or {}
    return events, {
        a: usage[b]
        for a, b in [
            ("prompt_token_count", "prompt_tokens"),
            ("candidates_token_count", "completion_tokens"),
            ("total_token_count", "total_tokens"),
        ]
        if b in usage
    }
