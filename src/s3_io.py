import json

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError


class Store:
    def __init__(self, cfg):
        self.client = boto3.client(
            "s3",
            config=Config(
                connect_timeout=3, read_timeout=10, retries={"total_max_attempts": 3}
            ),
        )
        self.bucket = cfg.s3_bucket
        self.prefix = f"jobs/{cfg.job_id}/"

    def read(self, key, optional=False):
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=key)
        except ClientError as exc:
            if optional and exc.response["Error"]["Code"] == "NoSuchKey":
                return None
            raise
        with response["Body"] as body:
            return json.load(body)

    def put(self, key, data, mime="application/json"):
        self.client.put_object(
            Bucket=self.bucket,
            Key=self.prefix + key,
            Body=data,
            ContentType=mime,
            Tagging="clutchline=job-artifact",
        )

    def checkpoint(self, name, state):
        self.put("checkpoints/" + name, json.dumps(state).encode())
