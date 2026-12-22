import os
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
    gemini_api_key: SecretStr
    gemini_model: str = "gemini-3.8-flash"
    chunk_seconds: int = Field(300, gt=0)
    overlap_seconds: int = Field(15, ge=0)
    video_fps: float = Field(2.0, gt=0, le=24)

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
        if not self.gemini_api_key.get_secret_value().strip():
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
