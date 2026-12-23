"""One Batch job loads Qwen once and checkpoints each window independently."""

import json
import os
import re
import time
from io import BytesIO
from types import SimpleNamespace
from zipfile import ZipFile

from pydantic import ValidationError

from .analyzer import instruction
from .progress import log
from .s3_io import Store
from .schemas import Chunk, Event, Plays
from .spot import MODEL


def parse(text, start, end, fingerprint):
    text = text.strip()
    fence = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, re.I | re.S)
    if fence:
        text = fence.group(1)
    events = Plays.model_validate_json(text).events
    for e in events:
        t = start + e.seconds
        if not start <= t < end:
            raise ValueError("Out-of-window Qwen timestamp")
        e.player_name = None
        e.timestamp = f"{t // 60:02}:{t % 60:02}"
    return Chunk(
        events=events,
        start=start,
        end=end,
        fingerprint=fingerprint,
        usage={"provider": "qwen"},
    )


def validation_feedback(error):
    if not isinstance(error, ValidationError):
        return "Timestamp outside the requested window"
    fields = set(Plays.model_fields) | set(Event.model_fields)
    issues = []
    for item in error.errors(
        include_input=False, include_context=False, include_url=False
    )[:8]:
        location = ".".join(
            str(part) if isinstance(part, int) or part in fields else "<unexpected field>"
            for part in item["loc"]
        )
        issues.append(f"{location or 'response'}: {item['type']}")
    return "; ".join(issues)


def window_schema(duration):
    schema = Plays.model_json_schema()
    event_schema = schema.pop("$defs")["Event"]
    schema["properties"]["events"]["items"] = event_schema
    event_schema["properties"]["timestamp"] = {
        "type": "string",
        "enum": [f"{second // 60:02}:{second % 60:02}" for second in range(duration)],
    }
    return schema


def load(plan):
    import torch
    from lmformatenforcer import JsonSchemaParser
    from lmformatenforcer.integrations.transformers import (
        build_token_enforcer_tokenizer_data,
        build_transformers_prefix_allowed_tokens_fn,
    )
    from transformers import AutoProcessor, Qwen2_5_VLForConditionalGeneration

    if not torch.cuda.is_available():
        raise RuntimeError("GPU unavailable")
    processor = AutoProcessor.from_pretrained(MODEL, revision=plan["revision"])
    tokenizer_data = build_token_enforcer_tokenizer_data(processor.tokenizer)
    model = Qwen2_5_VLForConditionalGeneration.from_pretrained(
        MODEL,
        revision=plan["revision"],
        dtype=torch.bfloat16,
        device_map={"": 0},
        use_safetensors=True,
        attn_implementation="sdpa",
    ).eval()
    cfg = SimpleNamespace(
        home_jersey_color=plan["home"], away_jersey_color=plan["away"]
    )
    system = instruction(cfg, True).replace("1080p frames", "sampled frames")

    @torch.inference_mode()
    def predict(images, duration, feedback):
        content = []
        for i in range(len(images)):
            content.extend(
                [
                    {"type": "text", "text": f"Clip seconds {i / 2:.1f}"},
                    {"type": "image"},
                ]
            )
        schema = window_schema(duration)
        prompt = (
            f"Return JSON only for [0,{duration}) seconds. Use this schema: "
            + json.dumps(schema, separators=(",", ":"))
            + " Use event_type codes exactly as listed. Record only the listed event types."
        )
        if feedback:
            prompt += (
                " The previous response failed validation: "
                + feedback
                + ". Correct these errors and return a complete JSON object, without Markdown."
            )
        content.append({"type": "text", "text": prompt})
        text = processor.apply_chat_template(
            [
                {"role": "system", "content": system},
                {"role": "user", "content": content},
            ],
            tokenize=False,
            add_generation_prompt=True,
        )
        inputs = processor(text=[text], images=images, return_tensors="pt").to("cuda")
        allowed_tokens = build_transformers_prefix_allowed_tokens_fn(
            tokenizer_data, JsonSchemaParser(schema)
        )
        output = model.generate(
            **inputs,
            max_new_tokens=3072,
            do_sample=False,
            prefix_allowed_tokens_fn=allowed_tokens,
        )
        return processor.decode(
            output[0, inputs.input_ids.shape[1] :], skip_special_tokens=True
        )

    return predict


def run(store, key, fingerprint, job):
    from PIL import Image

    root = key.rsplit("/", 1)[0] + "/"
    plan = store.read(key)
    predict = None
    checked = None
    for n, (i, start, end) in enumerate(plan["windows"], 1):
        if checked is None or time.monotonic() - checked > 60:
            if time.time() - store.read(key + ".lease") > 300:
                raise RuntimeError("Fargate coordinator heartbeat expired")
            checked = time.monotonic()
        result = root + f"results/{i}.json"
        # Retried Spot attempts can resume even if the coordinator never saw the result.
        if not store.client.list_objects_v2(
            Bucket=store.bucket, Prefix=result, MaxKeys=1
        )["KeyCount"]:
            if predict is None:
                predict = load(plan)
            response = store.client.get_object(
                Bucket=store.bucket, Key=root + f"{i}.zip"
            )
            with response["Body"] as body, ZipFile(BytesIO(body.read())) as z:
                images = [
                    Image.open(BytesIO(z.read(name))).convert("RGB")
                    for name in sorted(z.namelist())
                ]
            feedback = None
            for retry in (False, True):
                text = predict(images, end - start, feedback)
                try:
                    data = parse(text, start, end, fingerprint).model_dump()
                    break
                except ValueError as error:
                    feedback = validation_feedback(error)
                    log(
                        "gpu_invalid_response",
                        index=i,
                        attempt=2 if retry else 1,
                        errors=feedback,
                    )
                    if retry:
                        if not plan["fallback"]:
                            raise RuntimeError(
                                f"Invalid Qwen response for window {i}: {feedback}"
                            ) from None
                        data = {"invalid": True}
            store.put(result.removeprefix(store.prefix), json.dumps(data).encode())
        store.put(
            root.removeprefix(store.prefix) + f"results/{job}.json",
            json.dumps({"completed": n}).encode(),
        )
        log("gpu_window", index=i, completed=n, total=len(plan["windows"]))


if __name__ == "__main__":
    key = os.environ["PLAN_KEY"]
    match = re.fullmatch(
        r"jobs/([\w.-]+)/checkpoints/qwen/([a-f0-9]{64})/[a-f0-9]{32}\.json", key
    )
    if not match:
        raise ValueError("Invalid plan key")
    run(
        Store(SimpleNamespace(job_id=match[1], s3_bucket=os.environ["S3_BUCKET"])),
        key,
        match[2],
        os.environ["AWS_BATCH_JOB_ID"],
    )
