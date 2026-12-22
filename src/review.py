"""Generate a review queue from worker output, including older games."""

import argparse
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory

FIELDS = [
    "timestamp",
    "youtube_link",
    "team_name",
    "event_type",
    "reviewed_jersey_number",
    "review_notes",
    "description",
    "period",
    "jersey_color_observed",
    "shot_zone",
    "number_visibility_confidence",
    "team",
    "jersey_number",
    "event_index",
]


def write_review(path, events, names):
    review = []
    for index, event in enumerate(events, 1):
        if event["jersey_number"] != "UNKNOWN":
            continue
        row = {field: event.get(field) for field in FIELDS}
        row.update(team_name=names.get(event["team"], event["team"]), event_index=index)
        review.append(row)
    review.sort(key=lambda row: tuple(map(int, row["timestamp"].split(":"))))
    with path.open("w", newline="", encoding="utf8") as out:
        writer = csv.DictWriter(out, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerows(review)
    return len(review)


def split_box(source, destination):
    names = {}
    with (
        source.open(encoding="utf-8-sig", newline="") as src,
        destination.open("w", newline="", encoding="utf8") as out,
    ):
        reader = csv.DictReader(src)
        writer = csv.DictWriter(out, fieldnames=reader.fieldnames)
        writer.writeheader()
        for row in reader:
            names[row["team"]] = row["team_name"]
            if row["jersey_number"] != "UNKNOWN":
                writer.writerow(row)
    return names


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "folder",
        type=Path,
        help="Game folder with player_box_score.csv and events.json or events.csv",
    )
    folder = parser.parse_args().folder
    if (folder / "events.json").is_file():
        events = json.loads((folder / "events.json").read_text(encoding="utf-8-sig"))
    elif (folder / "events.csv").is_file():
        with (folder / "events.csv").open(encoding="utf-8-sig", newline="") as src:
            events = list(csv.DictReader(src))
    else:
        parser.error("Provide events.json or events.csv from the same game.")
    output = folder / "review"
    if output.exists():
        parser.error(
            f"{output} already exists. Move it first to preserve any review notes."
        )
    with TemporaryDirectory(dir=folder) as tmp:
        staging = Path(tmp) / "review"
        staging.mkdir()
        names = split_box(
            folder / "player_box_score.csv", staging / "player_box_score.csv"
        )
        count = write_review(staging / "unknown_events.csv", events, names)
        staging.rename(output)
    print(f"{count} events to review in {output}")


if __name__ == "__main__":
    main()
