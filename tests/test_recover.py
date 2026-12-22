import json
import unittest
from io import BytesIO
from unittest.mock import Mock

from src.config import Config
from src.recover import recover


class Recovery(unittest.TestCase):
    def setUp(self):
        self.cfg = Config(
            job_id="target",
            s3_bucket="results",
            gemini_api_key="offline",
            media_request_id="0" * 36,
            video_duration_seconds=410,
            start_from_seconds=38,
            home_jersey_color="White",
            away_jersey_color="Green",
            video_fps=4,
            chunk_seconds=180,
            overlap_seconds=15,
        )
        self.s3 = Mock()
        self.db = {}
        self.s3.get_object.side_effect = lambda Bucket, Key: {
            "Body": BytesIO(json.dumps(self.db[Key]).encode())
        }
        self.s3.get_paginator.return_value.paginate.side_effect = lambda **kw: [
            {"Contents": [{"Key": k} for k in self.db]}
        ]
        self.add("target", [0])
        self.add("a", [0, 1])
        self.add("b", [1, 2], fps=2)
        self.add("c", [2], sha="b" * 64)
        self.args = (self.s3, "results", "target", "White", "Green", 4, 180, 15)

    def add(self, job, indices, fps=4, sha="a" * 64):
        cfg = self.cfg.model_copy(update={"job_id": job, "video_fps": float(fps)})
        prefix = f"jobs/{job}/checkpoints/"
        meta = {"source_sha256": sha}
        digest = cfg.checkpoint_fingerprint(meta)
        self.db[prefix + "media.json"] = meta
        self.db[prefix + "last_interruption.json"] = {
            **meta,
            "job_id": job,
            "fingerprint": digest,
            "video_duration_seconds": 410,
            "start_from_seconds": 38,
            "model": cfg.gemini_model,
        }
        for i in indices:
            start, end = list(cfg.windows())[i]
            self.db[prefix + f"chunk_{i}.json"] = {
                "fingerprint": digest,
                "start": start,
                "end": end,
                "events": [],
                "usage": {"total_token_count": 250},
            }

    def test_reuse(self):
        recover(*self.args)
        self.s3.put_object.assert_not_called()
        recover(*self.args, apply=True)
        self.s3.put_object.assert_called_once()
        written = self.s3.put_object.call_args.kwargs
        self.assertEqual(written["IfNoneMatch"], "*")
        self.assertEqual(written["Key"], "jobs/target/checkpoints/chunk_1.json")
        data = json.loads(written["Body"])
        self.assertEqual(
            data["fingerprint"],
            self.db["jobs/target/checkpoints/chunk_0.json"]["fingerprint"],
        )
        self.assertEqual(data["usage"]["total_token_count"], 250)
        self.db[written["Key"]] = data
        recover(*self.args, apply=True)
        self.s3.put_object.assert_called_once()

    def test_wrong_range(self):
        self.db["jobs/a/checkpoints/chunk_1.json"]["start"] = 0
        recover(*self.args, apply=True)
        self.s3.put_object.assert_not_called()

    def test_wrong_target(self):
        self.db["jobs/target/checkpoints/last_interruption.json"]["fingerprint"] = (
            "wrong"
        )
        with self.assertRaisesRegex(ValueError, "settings mismatch"):
            recover(*self.args, apply=True)
        self.s3.put_object.assert_not_called()
