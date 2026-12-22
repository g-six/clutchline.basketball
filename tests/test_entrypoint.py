import json
import os
import signal
import unittest
from unittest.mock import patch

from botocore.exceptions import ClientError
from google.genai import errors

from src.main import gemini_failure, main


class Entrypoint(unittest.TestCase):
    @patch.dict(os.environ, {"GEMINI_API_KEY": "private-value"})
    def test_gemini_failure(self):
        exc = errors.ClientError(
            400,
            {
                "error": {
                    "message": "Unknown field in responseSchema. private-value https://example.org/?key=hidden",
                    "status": "INVALID_ARGUMENT",
                }
            },
        )
        details = gemini_failure(exc)
        self.assertEqual(details["http_status"], 400)
        self.assertEqual(details["gemini_status"], "INVALID_ARGUMENT")
        self.assertIn("responseSchema", details["gemini_message"])
        self.assertNotIn("private-value", str(details))
        self.assertNotIn("hidden", str(details))

    @patch("src.analyzer.client")
    @patch("src.analyzer.analyze", return_value=([], {}))
    @patch("src.s3_io.boto3.client")
    def test_empty_game(self, client, analyze, api):
        s3 = client.return_value
        s3.get_object.side_effect = ClientError(
            {"Error": {"Code": "NoSuchKey"}}, "GetObject"
        )
        env = {
            "YOUTUBE_URL": "https://youtu.be/abcdefghijk",
            "VIDEO_DURATION_SECONDS": "5",
            "JOB_ID": "test-empty",
            "S3_BUCKET": "bucket",
            "HOME_JERSEY_COLOR": "white",
            "AWAY_JERSEY_COLOR": "green",
            "GEMINI_API_KEY": "dummy",
        }
        self.addCleanup(signal.signal, signal.SIGTERM, signal.getsignal(signal.SIGTERM))
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(main(), 0)
            uploads = [call.kwargs for call in s3.put_object.call_args_list]
            self.assertEqual(len(uploads), 9)
            for upload in uploads:
                self.assertEqual(upload["Tagging"], "clutchline=job-artifact")
            self.assertEqual(
                uploads[0]["Key"], "jobs/test-empty/checkpoints/chunk_0.json"
            )
            self.assertEqual(
                uploads[-1]["Key"], "jobs/test-empty/output/job_manifest.json"
            )
            self.assertEqual(json.loads(uploads[-1]["Body"])["status"], "success")
            s3.get_object.side_effect = ClientError(
                {"Error": {"Code": "AccessDenied"}}, "GetObject"
            )
            self.assertEqual(main(), 1)
            analyze.assert_called_once()
