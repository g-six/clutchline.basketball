import csv
import json
import signal
import unittest
from unittest.mock import Mock, patch
from uuid import uuid4

import httpx2 as httpx
from pydantic import ValidationError
from tenacity import wait_none

from src import analyzer
from src.aggregator import scores
from src.config import Config
from src.main import Shutdown, Stopped, run
from src.schemas import Event, Roster


def event(seconds, number="UNKNOWN", kind="2PT_MAKE", team="HOME"):
    return Event(
        timestamp=f"{seconds // 60:02}:{seconds % 60:02}",
        period=None,
        team=team,
        jersey_number=number,
        player_name=None,
        jersey_color_observed="white",
        event_type=kind,
        shot_zone="Paint",
        number_visibility_confidence=0.0 if number == "UNKNOWN" else 0.9,
        description="Basket",
    )


class Worker(unittest.TestCase):
    def setUp(self):
        self.cfg = Config(
            youtube_url="https://www.youtube.com/watch?v=abcdefghijk",
            video_duration_seconds=585,
            job_id=str(uuid4()),
            s3_bucket="bucket",
            home_jersey_color="white",
            away_jersey_color="green",
            gemini_api_key="test",
        )
        self.store = Mock(prefix="jobs/test/")
        self.files = {}
        self.store.read.side_effect = lambda key, optional=False: self.files.get(key)
        self.store.checkpoint.side_effect = lambda name, state: self.files.update(
            {"jobs/test/checkpoints/" + name: state}
        )
        self.store.put.side_effect = lambda key, data, mime: self.files.update(
            {key: data}
        )

    def test_validation(self):
        self.assertEqual(list(self.cfg.windows()), [(0, 300), (285, 585)])
        for args in ({"job_id": "../"}, {"overlap_seconds": 300}, {"video_fps": 0}):
            with self.assertRaises(ValidationError):
                Config(**(self.cfg.model_dump() | args))
        with self.assertRaises(ValidationError):
            event(0, "7?")

    @patch("src.analyzer.client")
    @patch("src.analyzer.analyze", return_value=([event(355)], {}))
    def test_start_from(self, analyze, client):
        params = self.cfg.model_dump(exclude={"start_from_seconds"})
        for invalid in (-1, 585, 586):
            with self.assertRaises(ValidationError):
                Config(**params, start_from_seconds=invalid)
        cfg = Config(**params, start_from_seconds=75)
        self.assertEqual(list(cfg.windows()), [(75, 375), (360, 585)])
        cfg = Config(**params, start_from_seconds=350)
        run(cfg, self.store, Shutdown())
        self.assertEqual(analyze.call_args.args[-2:], (350, 585))
        play = json.loads(self.files["output/events.json"])[0]
        self.assertEqual(play["timestamp"], "05:55")
        self.assertTrue(play["youtube_link"].endswith("&t=355s"))

    def test_scores(self):
        players, (home, away) = scores(
            [
                event(1, "00", "3PT_MAKE"),
                event(2),
                event(3, "00", "FT_MISS"),
                event(4, "00", "OREB"),
                event(5, "00", "DREB", "AWAY"),
            ],
            self.cfg,
            Roster(HOME={"00": "A"}),
        )
        self.assertEqual(players[0]["player_name"], "A")
        self.assertEqual(
            (home["PTS"], home["eFG%"], home["OREB%"], away["REB"]), (5, 125, 50, 1)
        )
        self.assertEqual(len(players), 2)

    @patch("src.analyzer.client")
    @patch("src.analyzer.analyze")
    def test_stop_and_resume(self, analyze, client):
        stop = Shutdown()

        def simulate(api, cfg, start, end):
            if start:
                stop.handle(signal.SIGTERM, None)
            return [event(288), event(293)], {"total_token_count": 42}

        analyze.side_effect = simulate
        with self.assertRaises(Stopped):
            run(self.cfg, self.store, stop)
        self.assertEqual(
            self.files["jobs/test/checkpoints/last_interruption.json"][
                "chunks_processed"
            ],
            1,
        )
        analyze.side_effect = None
        analyze.return_value = ([event(289, "00"), event(301, "4")], {})
        run(self.cfg, self.store, Shutdown())
        self.assertEqual(analyze.call_count, 3)
        events = json.loads(self.files["output/events.json"])
        self.assertEqual([e["jersey_number"] for e in events], ["00", "UNKNOWN", "4"])
        self.assertTrue(events[0]["youtube_link"].endswith("&t=289s"))
        self.assertEqual(len([k for k in self.files if k.startswith("output/")]), 8)
        run(self.cfg, self.store, Shutdown())
        self.assertEqual(analyze.call_count, 3)

    @patch("src.analyzer.client")
    @patch("src.analyzer.analyze")
    def test_review_queue(self, analyze, client):
        self.cfg.video_duration_seconds = 180
        self.cfg.youtube_url = "https://www.youtube.com/watch?v=abcdefghijk&t=55s"
        analyze.return_value = (
            [
                event(15, "00"),
                event(77),
                event(77, kind="AST"),
                event(132, team="AWAY"),
            ],
            {},
        )
        run(self.cfg, self.store, Shutdown())

        def rows(name):
            return list(
                csv.DictReader(self.files[f"output/{name}.csv"].decode().splitlines())
            )

        self.assertEqual([p["jersey_number"] for p in rows("player_box_score")], ["00"])
        self.assertEqual([p["PTS"] for p in rows("team_box_score")], ["4", "2"])
        review = rows("unknown_events")
        self.assertEqual([p["event_index"] for p in review], ["2", "3", "4"])
        self.assertEqual([p["team_name"] for p in review], ["Home", "Home", "Away"])
        self.assertEqual(
            review[0]["youtube_link"],
            "https://www.youtube.com/watch?v=abcdefghijk&t=77s",
        )
        self.assertEqual(review[1]["event_type"], "AST")
        self.assertEqual(review[2]["timestamp"], "02:12")
        self.assertEqual(len(rows("events")), 4)
        self.assertEqual(
            json.loads(self.files["output/job_manifest.json"])["unknown_event_count"], 3
        )

    def test_sdk_request(self):
        requests = []

        def respond(req):
            self.assertTrue(
                req.url.path.endswith("/models/gemini-3.8-flash:generateContent")
            )
            requests.append(json.loads(req.content))
            if len(requests) < 3:
                code = 429 if len(requests) == 1 else 503
                return httpx.Response(
                    code, json={"error": {"code": code, "message": "retry"}}
                )
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "finishReason": "STOP",
                            "content": {
                                "role": "model",
                                "parts": [{"text": '{"events":[]}'}],
                            },
                        }
                    ],
                    "usageMetadata": {"totalTokenCount": 10},
                },
            )

        with (
            patch.object(analyzer.generate.retry, "wait", wait_none()),
            patch.object(httpx.HTTPTransport, "handle_request", side_effect=respond),
            analyzer.client(self.cfg) as api,
        ):
            events, usage = analyzer.analyze(api, self.cfg, 285, 585)
        self.assertEqual(events, [])
        self.assertEqual(usage["total_token_count"], 10)
        self.assertEqual(len(requests), 3)
        request = requests[-1]
        schema = request["generationConfig"]["responseSchema"]
        self.assertNotIn("additional_properties", json.dumps(schema))
        self.assertNotIn("min_length", json.dumps(schema))
        fields = schema["properties"]["events"]["items"]["properties"]
        self.assertEqual(fields["team"]["enum"], ["HOME", "AWAY"])
        self.assertEqual(set(fields), set(Event.model_fields))
        self.assertEqual(
            request["generationConfig"]["mediaResolution"], "MEDIA_RESOLUTION_HIGH"
        )
        self.assertEqual(
            request["contents"][0]["parts"][0]["videoMetadata"],
            {"start_offset": "285s", "end_offset": "585s", "fps": 2.0},
        )

    @patch("src.analyzer.client")
    @patch("src.analyzer.analyze")
    def test_cost_stop_resume(self, analyze, client):
        cfg = self.cfg.model_copy(
            update={
                "input_usd_per_million": 2.0,
                "output_usd_per_million": 4.0,
                "job_budget_usd": 0.001,
            }
        )
        self.assertEqual(
            cfg.checkpoint_fingerprint(None), self.cfg.checkpoint_fingerprint(None)
        )
        self.assertNotEqual(
            cfg.checkpoint_fingerprint(None),
            cfg.model_copy(
                update={"gemini_media_resolution": "MEDIUM"}
            ).checkpoint_fingerprint(None),
        )
        analyze.return_value = (
            [],
            {
                "prompt_token_count": 500,
                "candidates_token_count": 50,
                "thoughts_token_count": 50,
                "total_token_count": 600,
            },
        )
        with self.assertRaisesRegex(ValueError, "budget reached"):
            run(cfg, self.store, Shutdown())
        self.assertEqual(analyze.call_count, 1)
        self.assertIn("jobs/test/checkpoints/chunk_0.json", self.files)
        run(cfg.model_copy(update={"job_budget_usd": 1.0}), self.store, Shutdown())
        manifest = json.loads(self.files["output/job_manifest.json"])
        self.assertEqual(manifest["estimated_attempt_usd"], 0.0014)
        self.assertEqual(manifest["estimated_job_usd"], 0.0028)
        self.assertEqual(manifest["token_usage"]["total_token_count"], 1200)
        self.assertEqual(manifest["attempt_token_usage"]["total_token_count"], 600)
        self.assertEqual(analyze.call_count, 2)

    @patch("src.analyzer.generate")
    def test_economy_request(self, generate):
        generate.return_value = Mock(
            candidates=[Mock(finish_reason="STOP")],
            text='{"events":[]}',
            usage_metadata=None,
        )
        cfg = self.cfg.model_copy(
            update={"gemini_thinking_level": "LOW", "gemini_media_resolution": "MEDIUM"}
        )
        analyzer.analyze(Mock(), cfg, 0, 100, clip_uri="clip")
        settings = generate.call_args.kwargs["config"]
        self.assertEqual(settings.media_resolution, "MEDIA_RESOLUTION_MEDIUM")
        self.assertEqual(settings.thinking_config.thinking_level, "LOW")
