import io
import json
import os
import subprocess
import time
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from uuid import uuid4
from zipfile import ZipFile

from test_worker import event

from src import gpu, spot
from src.config import Config
from src.main import Shutdown, Stopped, process


class Spot(unittest.TestCase):
    def setUp(self):
        self.cfg = Config(
            job_id=str(uuid4()),
            media_request_id=str(uuid4()),
            s3_bucket="private",
            analysis_engine="qwen",
            video_duration_seconds=40,
            start_from_seconds=38,
            chunk_seconds=20,
            overlap_seconds=2,
            home_jersey_color="white",
            away_jersey_color="green",
        )
        self.store = Mock(prefix="jobs/demo/", bucket="private")
        self.files = {}
        self.store.read.side_effect = lambda k, optional=False: (
            json.loads(self.files[k]) if k in self.files else None
        )
        self.store.put.side_effect = lambda k, data, *args: self.files.update(
            {"jobs/demo/" + k: data}
        )
        self.store.checkpoint.side_effect = lambda k, data: self.store.put(
            "checkpoints/" + k, json.dumps(data).encode()
        )
        self.meta = {"source_sha256": "fake"}
        self.fp = self.cfg.checkpoint_fingerprint(self.meta)
        self.root = f"checkpoints/qwen/{self.fp}/"
        self.text = json.dumps({"events": [event(1).model_dump()]})

    def test_candidate(self):
        chunk = gpu.parse(self.text, 38, 40, self.fp)
        self.assertEqual(chunk.events[0].timestamp, "00:39")
        self.store.put(self.root + "results/0.json", chunk.model_dump_json().encode())
        self.assertIsNone(
            spot.candidate(self.store, self.root, 0, 38, 40, self.fp, True)
        )
        self.assertEqual(
            spot.candidate(self.store, self.root, 0, 38, 40, self.fp, False), chunk
        )
        with self.assertRaises(ValueError):
            spot.candidate(self.store, self.root, 0, 38, 40, "wrong", True)
        with self.assertRaises(ValueError):
            gpu.parse(self.text, 38, 39, self.fp)

    @patch.dict(os.environ, GPU_QUEUE="q", GPU_DEFINITION="def", GPU_STACK="stack")
    def test_cancel(self):
        batch = Mock()
        batch.submit_job.return_value = {"jobId": "test"}
        stop = Shutdown()
        stop.requested = True
        with self.assertRaises(Stopped):
            spot.dispatch(batch, "key", self.store, stop, self.root, 1)
        batch.terminate_job.assert_called_once()
        self.assertEqual(batch.terminate_job.call_args.kwargs["jobId"], "test")

    @patch("src.analyzer.client")
    @patch("src.spot.boto3.client")
    @patch("src.spot.urllib3.request")
    @patch("src.spot.dispatch")
    def test_stage_export_resume(self, dispatch, request, aws, gemini):
        request.return_value.status = 200
        request.return_value.json.return_value = {"sha": "a" * 40}

        def run_gpu(batch, key, store, stop, root, count):
            self.assertEqual(store.read(key)["windows"], [[0, 38, 40]])
            with ZipFile(io.BytesIO(self.files[store.prefix + root + "0.zip"])) as z:
                self.assertEqual(len(z.namelist()), 4)
            chunk = gpu.parse(self.text, 38, 40, self.fp)
            store.put(root + "results/0.json", chunk.model_dump_json().encode())
            return "gpu-job"

        dispatch.side_effect = run_gpu
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "game.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "color=size=160x90:rate=4:duration=40",
                    "-c:v",
                    "libx264",
                    str(path),
                ],
                check=True,
            )
            for _ in range(2):
                process(
                    self.cfg, self.store, Shutdown(), time.monotonic(), path, self.meta
                )
        dispatch.assert_called_once()
        gemini.assert_not_called()
        self.assertEqual(
            self.store.read("jobs/demo/output/job_manifest.json")["chunks_resumed"], 1
        )
        self.assertEqual(
            self.store.read("jobs/demo/output/events.json")[0]["timestamp"], "00:39"
        )

    @patch("src.media.gemini_clip")
    @patch("src.analyzer.analyze")
    @patch("src.analyzer.client")
    def test_opt_in_fallback(self, client, analyze, clip):
        cfg = Config(
            **(
                self.cfg.model_dump()
                | {"gemini_fallback": True, "gemini_api_key": "test"}
            )
        )
        fp = cfg.checkpoint_fingerprint(self.meta)
        self.assertNotEqual(fp, self.fp)
        self.store.put(
            f"checkpoints/qwen/{fp}/results/0.json",
            gpu.parse(self.text, 38, 40, fp).model_dump_json().encode(),
        )
        analyze.return_value = ([event(39, "14")], {"total_token_count": 3})
        for _ in range(2):
            process(
                cfg,
                self.store,
                Shutdown(),
                time.monotonic(),
                Path("test.mp4"),
                self.meta,
            )
        analyze.assert_called_once()
        self.assertEqual(
            self.store.read("jobs/demo/output/job_manifest.json")["fallback_chunks"],
            [0],
        )
        self.assertEqual(
            self.store.read("jobs/demo/output/events.json")[0]["jersey_number"], "14"
        )

    @patch("src.gpu.load")
    def test_gpu_retry(self, load):
        try:
            from PIL import Image
        except ImportError:
            self.skipTest("Pillow is installed in the GPU image")
        key = "jobs/demo/" + self.root + "plan.json"
        self.files[key + ".lease"] = json.dumps(time.time())
        self.files[key] = json.dumps({"windows": [[0, 38, 40]], "fallback": False})
        data = io.BytesIO()
        with ZipFile(data, "w") as z, z.open("001.jpg", "w") as f:
            Image.new("RGB", (64, 64)).save(f, "JPEG")
        self.store.client.get_object.return_value = {
            "Body": io.BytesIO(data.getvalue())
        }
        self.store.client.list_objects_v2.side_effect = [
            {"KeyCount": 0},
            {"KeyCount": 1},
        ]
        load.return_value.side_effect = ["invalid", self.text]
        for _ in range(2):
            gpu.run(self.store, key, self.fp, "batch")
        load.assert_called_once()
        self.assertEqual(load.return_value.call_count, 2)
        self.assertEqual(
            spot.candidate(self.store, self.root, 0, 38, 40, self.fp, False)
            .events[0]
            .seconds,
            39,
        )
