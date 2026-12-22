"""Score predictions against all reviewed events in a fixed interval, including skipped time."""

import argparse
import json
from collections import defaultdict
from pathlib import Path

from src.schemas import Event


def compare(reference, predictions, tolerance, unreviewed=False):
    def group(items):
        result = defaultdict(list)
        for item in items:
            result[item.team, item.event_type].append(item)
        return result

    truth = group(reference)
    model = group(predictions)
    matched = correct = known = 0
    pairs = []
    for key, rows in truth.items():
        guesses = iter(sorted(model[key], key=lambda e: e.seconds))
        guess = next(guesses, None)
        for actual in sorted(rows, key=lambda e: e.seconds):
            while guess and guess.seconds < actual.seconds - tolerance:
                guess = next(guesses, None)
            if guess and abs(guess.seconds - actual.seconds) <= tolerance:
                matched += 1
                pairs.append((actual, guess))
                if actual.jersey_number != "UNKNOWN":
                    known += 1
                    correct += int(actual.jersey_number == guess.jersey_number)
                guess = next(guesses, None)
    if unreviewed:
        paired = {id(e) for pair in pairs for e in pair}

        def summary(e):
            return f"{e.timestamp} {e.team} {e.event_type} #{e.jersey_number}"

        return {
            "matched_events": matched,
            "only_in_first": [summary(e) for e in reference if id(e) not in paired],
            "only_in_this_run": [
                summary(e) for e in predictions if id(e) not in paired
            ],
            "jersey_disagreements": [
                [summary(a), summary(b)]
                for a, b in pairs
                if a.jersey_number != b.jersey_number
            ],
        }
    return {
        "reference": len(reference),
        "predicted": len(predictions),
        "matched": matched,
        "precision": matched / len(predictions) if predictions else None,
        "recall": matched / len(reference) if reference else None,
        "matched_known_jersey_accuracy": correct / known if known else None,
        "unassigned": sum(e.jersey_number == "UNKNOWN" for e in predictions),
    }


def load(file):
    return [
        Event.model_validate({k: e[k] for k in Event.model_fields})
        for e in json.loads(file.read_text())
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    labels = parser.add_mutually_exclusive_group()
    labels.add_argument(
        "--baseline-events",
        type=Path,
        help="Previous machine-generated events for agreement only",
    )
    labels.add_argument(
        "--reference", type=Path, help="Optional human-reviewed events.json"
    )
    parser.add_argument("runs", type=Path, nargs="+")
    parser.add_argument("--tolerance", type=int, default=2)
    args = parser.parse_args()
    if args.tolerance < 0:
        parser.error("Tolerance must be nonnegative")
    supplied = args.reference or args.baseline_events
    reference = load(supplied) if supplied else None
    interval = None
    for run in args.runs:
        stats = json.loads((run / "usage.json").read_text())
        plan = stats["plan"]
        key = plan["source_sha256"], plan["start"], plan["end"]
        if interval and interval != key:
            parser.error("Compare the same recording and evaluation interval")
        interval = key
        if stats["completed"] != stats["clip_count"]:
            parser.error("Incomplete run")
        predictions = load(run / "events.json")
        stats.pop("plan")
        stats["selected_seconds"] = sum(b - a for a, b in plan["windows"])
        stats["interval_seconds"] = plan["end"] - plan["start"]
        stats["predictions"] = len(predictions)
        stats["unknown_jerseys"] = sum(
            e.jersey_number == "UNKNOWN" for e in predictions
        )
        if supplied:
            rows = [e for e in reference if plan["start"] <= e.seconds < plan["end"]]
            if not rows:
                parser.error("No supplied events in the evaluation interval")
            if args.reference:
                stats.update(compare(rows, predictions, args.tolerance))
            else:
                stats["agreement_only"] = compare(
                    rows, predictions, args.tolerance, True
                )
        elif reference is None:
            reference = predictions
        else:
            stats["agreement_only"] = compare(
                reference, predictions, args.tolerance, True
            )
        print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    main()
