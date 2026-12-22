import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock

from src.report import STATS
from src.site import build, publish


class SiteTest(unittest.TestCase):
    def test_jersey_color(self):
        import numpy as np

        from src.contrast import backdrop, luminance, rgb
        from src.jersey import Patch, measure

        frames = [
            np.full((32, 32, 3), c, dtype=np.uint8)
            for c in [(4, 141, 70), (4, 139, 70), (245, 235, 210)]
        ]
        patches = [Patch(frame=i, team="AWAY", x=500, y=500) for i in range(3)]
        self.assertEqual(measure(frames, patches), {"AWAY": "#048c46"})
        self.assertEqual(measure(frames, patches[1:]), {})
        for value in ["#ffffff", "#ff0000", "#ffff00", "#088c46", "#000000"]:
            self.assertGreater(1.05 / (luminance(rgb(backdrop(value))) + 0.05), 6)

    def test_routes_and_publication(self):
        with TemporaryDirectory() as tmp:
            source = Path(tmp)
            colors = {"AWAY": "Green", "HOME": "White"}
            fields = "team,team_name,jersey_number," + ",".join(STATS) + "\n"
            zeros = ",0" * (len(STATS) - 1) + "\n"
            (source / "player_box_score.csv").write_text(
                fields
                + "HOME,ABC,7,5"
                + zeros
                + "AWAY,XYZ,7,4"
                + zeros
                + "HOME,ABC,UNKNOWN,3"
                + zeros
            )
            event = {
                "team": "HOME",
                "jersey_number": "7",
                "event_type": "2PT_MAKE",
                "timestamp": "81:58",
                "period": 5,
                "description": "<bad>",
                "youtube_link": "https://youtu.be/abcdefghijk?t=4918s",
            }
            (source / "events.json").write_text(
                json.dumps([dict(event, timestamp="83:21", period=4), event])
            )
            root = source / "site"
            (source / "job_manifest.json").write_text(
                json.dumps({"start_from_seconds": 38})
            )
            build(source, root, colors)
            page = (root / "index.html").read_text()
            self.assertLess(page.index("81:58"), page.index("83:21"))
            self.assertIn("Unattributed / Team</th><td>3", page)
            self.assertIn(
                'class="watch" href="https://youtu.be/abcdefghijk?t=38s"', page
            )
            self.assertIn("https://youtu.be/abcdefghijk?t=4918s", page)
            self.assertNotIn("<bad>", page)
            for side in colors:
                self.assertIn(f"player/7/index.html#{side}", page)
                self.assertIn(
                    f'id="{side}"', (root / "player/7/index.html").read_text()
                )
            client = Mock()
            url = publish(
                client,
                "site",
                "https://example.org",
                "test",
                source,
                colors,
                None,
                True,
                lambda: None,
            )
            self.assertEqual(url, "https://example.org/games/test/")
            calls = [c.kwargs for c in client.put_object.call_args_list]
            self.assertEqual(calls[-1]["Key"], "index.html")
            self.assertEqual(len(calls), 5)
            self.assertIn("games/test/team/white/index.html", [c["Key"] for c in calls])
            for call in calls:
                self.assertNotIn(b"youtu.be", call["Body"])
                self.assertEqual(call["Bucket"], "site")
