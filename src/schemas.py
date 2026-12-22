from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Team = Literal["HOME", "AWAY"]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Event(StrictModel):
    timestamp: str = Field(pattern=r"^[0-9]{2,}:[0-5][0-9]$")
    period: int | None = Field(ge=1)
    team: Team
    jersey_color_observed: str = Field(min_length=1)
    jersey_number: str = Field(pattern=r"^([0-9]+|UNKNOWN)$")
    player_name: str | None
    event_type: Literal[
        "2PT_MAKE",
        "2PT_MISS",
        "3PT_MAKE",
        "3PT_MISS",
        "FT_MAKE",
        "FT_MISS",
        "OREB",
        "DREB",
        "AST",
        "STL",
        "BLK",
        "TOV",
        "FOUL",
        "SUB",
    ]
    shot_zone: Literal[
        "Paint", "Mid-Range", "Corner 3", "Above-the-Break 3", "Free Throw", "N/A"
    ]
    number_visibility_confidence: float = Field(ge=0, le=1)
    description: str = Field(min_length=1)

    @property
    def seconds(self):
        minutes, seconds = self.timestamp.split(":")
        return int(minutes) * 60 + int(seconds)


class Plays(StrictModel):
    events: list[Event]


class Chunk(Plays):
    fingerprint: str
    start: int
    end: int
    usage: dict


class Roster(StrictModel):
    HOME: dict[str, str] = Field(default_factory=dict)
    AWAY: dict[str, str] = Field(default_factory=dict)
