import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import uuid4

from src import media
from src.config import Config
from src.court import project
from src.main import Shutdown, run


class MediaTests(unittest.TestCase):
    def test_projection_requires_evidence(self):
        anchors = [[x, y, x, y] for x in (0, 0.5, 1) for y in (0, 1)]
        self.assertEqual(project(anchors, [0.25, 0.8]), (0.25, 0.8))
        self.assertIsNone(project(anchors[:4], [0.25, 0.8]))
        anchors[1][2] = 0.9
        self.assertIsNone(project(anchors, [0.25, 0.8]))

    @patch("src.media.socket.gethostbyname", return_value="169.254.169.254")
    def test_block_link_local(self, resolve):
        with self.assertRaisesRegex(ValueError, "public address"):
            media.download("https://example.org/video", None, 100, Shutdown())

    @patch("src.media.socket.gethostbyname", return_value="8.8.8.8")
    @patch("src.media.urllib3.HTTPSConnectionPool")
    def test_limit_stream(self, pool, resolve):
        response = pool.return_value.__enter__.return_value.urlopen.return_value
        response.status = 200
        response.headers = {}
        response.stream.return_value = [b"123", b"45"]
        with (
            tempfile.TemporaryDirectory() as d,
            self.assertRaisesRegex(ValueError, "size limit"),
        ):
            media.download(
                "https://example.org/video", Path(d) / "video", 4, Shutdown()
            )

    @patch("src.media.build")
    def test_youtube_upload(self, build):
        api = build.return_value
        insert = api.videos.return_value.insert
        insert.return_value.next_chunk.side_effect = [
            (None, None),
            (None, {"id": "abcdefghijk", "status": {"privacyStatus": "private"}}),
        ]
        with tempfile.NamedTemporaryFile() as f:
            meta = media.youtube_upload(
                Path(f.name),
                {"token": "test", "title": "Game", "privacy": "unlisted"},
                Shutdown(),
            )
        self.assertEqual(
            insert.call_args.kwargs["body"]["status"]["privacyStatus"], "unlisted"
        )
        self.assertEqual(meta["youtube_privacy"], "private")
        self.assertTrue(meta["youtube_url"].endswith("abcdefghijk"))

    @patch("src.media.youtube_upload")
    @patch("src.analyzer.client")
    @patch("src.analyzer.generate")
    def test_mp4_lifecycle(self, generate, client, upload):
        with tempfile.TemporaryDirectory() as directory:
            original = Path(directory) / "original.mp4"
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
                    "4",
                    "-c:v",
                    "libx264",
                    str(original),
                ],
                check=True,
            )
            cfg = Config(
                job_id=str(uuid4()),
                s3_bucket="test",
                home_jersey_color="red",
                away_jersey_color="white",
                gemini_api_key="dummy",
                media_request_id=str(uuid4()),
                start_from_seconds=1,
            )
            store = Mock(prefix="jobs/" + cfg.job_id + "/")
            db = {}
            request = {
                "job": cfg.job_id,
                "limit": 1,
                "token": "test",
                "title": "Game",
                "privacy": "unlisted",
                "upload": True,
            }
            store.read.side_effect = lambda key, optional=False: (
                request if key.endswith("request.json") else db.get(key)
            )
            store.client.head_object.return_value = {
                "ContentLength": original.stat().st_size
            }
            store.client.download_file.side_effect = (
                lambda bucket, key, path, **kwargs: shutil.copyfile(original, path)
            )
            store.checkpoint.side_effect = lambda name, state: db.update(
                {store.prefix + "checkpoints/" + name: state}
            )
            store.put.side_effect = lambda key, data, mime: db.update({key: data})
            upload.return_value = {
                "youtube_url": "https://youtu.be/abcdefghijk",
                "youtube_privacy": "unlisted",
            }
            api = client.return_value
            from src.jersey import extract

            api.models.generate_content.return_value = Mock(
                text='{"samples":[]}', usage_metadata=None
            )
            extract(api, cfg, original, [Mock(seconds=1), Mock(seconds=2)], Shutdown())
            self.assertEqual(
                len(api.models.generate_content.call_args.kwargs["contents"]), 5
            )

            def receive(file, config):
                self.assertEqual(media.probe(file), 3)
                return Mock(uri="https://example.org/test", state="ACTIVE")

            api.files.upload.side_effect = receive
            generate.return_value = Mock(
                candidates=[Mock(finish_reason="STOP")],
                usage_metadata=None,
                text=json.dumps(
                    {
                        "events": [
                            {
                                "timestamp": "00:01",
                                "period": None,
                                "team": "HOME",
                                "jersey_color_observed": "red",
                                "jersey_number": "UNKNOWN",
                                "player_name": None,
                                "event_type": "2PT_MAKE",
                                "shot_zone": "Paint",
                                "number_visibility_confidence": 0,
                                "description": "shot",
                            }
                        ]
                    }
                ),
            )
            with patch(
                "src.media.shutil.disk_usage", return_value=Mock(free=50 * 1024**3)
            ):
                run(cfg, store, Shutdown())
                run(cfg, store, Shutdown())
            upload.assert_called_once()
            api.files.delete.assert_called_once()
            self.assertFalse(api.files.upload.call_args.kwargs["file"].exists())
            generate.assert_called_once()
            self.assertEqual(
                generate.call_args.kwargs["contents"][0].file_data.file_uri,
                "https://example.org/test",
            )
            row = json.loads(db["output/events.json"])[0]
            self.assertEqual(row["timestamp"], "00:02")
            self.assertTrue(row["youtube_link"].endswith("?t=2s"))
            self.assertIsNone(row["court_x"])
            self.assertIn(b"UNRESOLVED", db["output/unresolved_shot_locations.csv"])
            self.assertEqual(
                json.loads(db["output/job_manifest.json"])["chunks_resumed"], 1
            )
