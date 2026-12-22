import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.schemas import Event

from .benchmark import compare
from .run import clips, run
from .scan import digest, inspect_frame, windows


def play(time, number="14"):
    return Event(
        timestamp=time,
        jersey_number=number,
        team="HOME",
        period=1,
        event_type="AST",
        jersey_color_observed="white",
        player_name=None,
        shot_zone="N/A",
        number_visibility_confidence=0.9,
        description="Assist",
    )


class Pilot(unittest.TestCase):
    def test_windows(self):
        self.assertEqual(windows([39, 40, 75], 38, 80), [[38, 46], [67, 80]])
        self.assertEqual(
            list(clips({"start": 38, "end": 70, "windows": [[38, 70]]}, 72)),
            [(38, 58), (56, 70)],
        )
        with self.assertRaises(ValueError):
            list(clips({"start": 38, "end": 70, "windows": [[38, 50], [48, 55]]}, 72))

    def test_agreement(self):
        left = [play("00:40"), play("00:45")]
        right = [play("00:41", "UNKNOWN")]
        self.assertEqual(compare(left, right, 2)["recall"], 0.5)
        result = compare(left, right, 2, True)
        self.assertEqual(result["matched_events"], 1)
        self.assertEqual(len(result["jersey_disagreements"]), 1)
        self.assertEqual(len(result["only_in_first"]), 1)
        self.assertNotIn("recall", result)

    def test_track_and_ocr(self):
        import numpy as np

        data = Mock()
        data.names = {0: "person", 1: "sports ball"}
        data.orig_img = np.zeros((400, 400, 3), dtype=np.uint8)
        data.orig_shape = (400, 400)
        data.boxes = [
            SimpleNamespace(
                cls=np.array(n),
                id=np.array(n + 1),
                xywhn=np.array([[0.45, 0.45, 0.25, 0.5]]),
            )
            for n in (0, 1)
        ]
        reader = Mock()
        reader.predict.return_value = [{"rec_text": "00", "rec_score": 0.99}]
        players, balls, near = inspect_frame(data, reader, [(0.4, 0.4, 0.1, 0.1)])
        self.assertTrue(near)
        self.assertEqual(players[0]["jersey_hint"], "00")
        self.assertEqual(len(balls), 1)

    @patch("hybrid.providers.httpx.Client")
    def test_mp4_with_local_endpoint(self, client):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            video = root / "game.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc2=size=160x96:rate=10",
                    "-t",
                    "5",
                    "-c:v",
                    "libx264",
                    str(video),
                ],
                check=True,
            )
            plan = root / "plan.json"
            plan.write_text(
                json.dumps(
                    {
                        "start": 1,
                        "end": 5,
                        "windows": [[1, 5]],
                        "source_sha256": digest(video),
                    }
                )
            )
            args = SimpleNamespace(
                video=video,
                plan=plan,
                out=root / "run",
                provider="qwen",
                model="test",
                fps=2,
                input_rate=None,
                output_rate=None,
                budget=None,
                home_color="white",
                away_color="green",
            )
            post = client.return_value.__enter__.return_value.post
            post.return_value.raise_for_status.return_value.json.return_value = {
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {
                            "content": json.dumps(
                                {"events": [play("00:02").model_dump()]}
                            )
                        },
                    }
                ]
            }
            run(args)
            run(args)
            post.assert_called_once()
            events = json.loads((args.out / "events.json").read_text())
            self.assertEqual(events[0]["timestamp"], "00:03")
            frames = [
                p
                for p in post.call_args.kwargs["json"]["messages"][1]["content"]
                if p["type"] == "image_url"
            ]
            self.assertEqual(len(frames), 8)
