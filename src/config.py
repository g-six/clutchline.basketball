import hashlib
import json
import os
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator


class Config(BaseModel):
    model_config = ConfigDict(
        str_strip_whitespace=True, str_min_length=1, allow_inf_nan=False
    )
    youtube_url: str | None = None
    media_request_id: str | None = Field(None, pattern=r"^[a-f0-9-]{36}$")
    video_duration_seconds: int | None = Field(None, gt=0)
    start_from_seconds: int = Field(0, ge=0)
    job_id: str = Field(pattern=r"^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}$")
    s3_bucket: str
    home_jersey_color: str
    away_jersey_color: str
    home_team_name: str = "Home"
    away_team_name: str = "Away"
    roster_s3_key: str | None = None
    analysis_engine: Literal["gemini", "qwen"] = "gemini"
    gemini_fallback: bool = False
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-3.8-flash"
    chunk_seconds: int = Field(300, gt=0)
    overlap_seconds: int = Field(15, ge=0)
    video_fps: float = Field(2.0, gt=0, le=24)

    gemini_media_resolution: Literal["LOW", "MEDIUM", "HIGH"] = "HIGH"
    gemini_thinking_level: Literal["DEFAULT", "MINIMAL", "LOW", "MEDIUM", "HIGH"] = (
        "DEFAULT"
    )
    input_usd_per_million: float | None = Field(None, gt=0)
    output_usd_per_million: float | None = Field(None, gt=0)
    job_budget_usd: float | None = Field(None, gt=0)

    @classmethod
    def load(cls):
        return cls(
            **{
                k: os.environ[k.upper()]
                for k in cls.model_fields
                if k.upper() in os.environ
                and (
                    k not in {"roster_s3_key", "gemini_model"}
                    or os.environ[k.upper()].strip()
                )
            }
        )

    @model_validator(mode="after")
    def check(self):
        if bool(self.input_usd_per_million) != bool(self.output_usd_per_million) or (
            self.job_budget_usd and not self.input_usd_per_million
        ):
            raise ValueError("Set both model rates for cost reporting and budgets")
        if bool(self.youtube_url) == bool(self.media_request_id):
            raise ValueError("Supply exactly one video source")
        if self.youtube_url and not self.video_duration_seconds:
            raise ValueError("A YouTube source requires duration")
        if self.media_request_id and self.chunk_seconds > 900:
            raise ValueError("MP4 chunks cannot exceed 900 seconds")
        url = urlsplit(self.youtube_url or "")
        if self.youtube_url and (
            url.scheme != "https"
            or url.hostname
            not in {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}
            or url.username is not None
        ):
            raise ValueError("Expected a public HTTPS YouTube URL")
        if (
            self.video_duration_seconds
            and self.start_from_seconds >= self.video_duration_seconds
        ):
            raise ValueError("Start must be earlier than the end of the video")
        if self.overlap_seconds >= self.chunk_seconds:
            raise ValueError("Overlap must be shorter than chunk")
        if self.analysis_engine == "qwen":
            if not self.media_request_id or (
                self.chunk_seconds,
                self.overlap_seconds,
                self.video_fps,
            ) != (20, 2, 2):
                raise ValueError("Qwen requires MP4 and 20s/2s/2fps settings")
        elif self.gemini_fallback:
            raise ValueError("Fallback requires Qwen")
        if (self.analysis_engine == "gemini" or self.gemini_fallback) and (
            not self.gemini_api_key
            or not self.gemini_api_key.get_secret_value().strip()
        ):
            raise ValueError("Missing API key")
        return self

    def windows(self):
        start = self.start_from_seconds
        while True:
            end = min(start + self.chunk_seconds, self.video_duration_seconds)
            yield start, end
            if end == self.video_duration_seconds:
                return
            start = end - self.overlap_seconds

    def checkpoint_fingerprint(self, meta):
        inputs = self.model_dump(
            exclude={
                "gemini_api_key",
                "input_usd_per_million",
                "output_usd_per_million",
                "job_budget_usd",
                "roster_s3_key",
                "home_team_name",
                "away_team_name",
            }
        )
        inputs.pop("media_request_id")
        if self.analysis_engine == "gemini":
            inputs.pop("analysis_engine")
            inputs.pop("gemini_fallback")
        else:
            inputs["gpu_pipeline"] = "Qwen2.5-VL-7B-v1"
        if self.gemini_media_resolution == "HIGH":
            inputs.pop("gemini_media_resolution")
        if self.gemini_thinking_level == "DEFAULT":
            inputs.pop("gemini_thinking_level")
        if meta:
            inputs["source_sha256"] = meta["source_sha256"]
        # Keep existing full-video checkpoints compatible.
        if self.start_from_seconds == 0:
            inputs.pop("start_from_seconds")
        return hashlib.sha256(
            json.dumps([1, inputs], sort_keys=True).encode()
        ).hexdigest()
