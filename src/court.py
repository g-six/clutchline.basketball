"""Map reviewed image points onto a normalized half court without estimating from zones."""

import csv
import math

SHOTS = {"2PT_MAKE", "2PT_MISS", "3PT_MAKE", "3PT_MISS", "FT_MAKE", "FT_MISS"}
LOCATION = ["court_x", "court_y", "location_method"]


def project(anchors, foot):
    import cv2
    import numpy as np

    points = np.asarray(anchors, dtype=np.float32)
    point = np.asarray(foot, dtype=np.float32)
    if (
        points.ndim != 2
        or points.shape[1] != 4
        or len(points) < 6
        or point.shape != (2,)
    ):
        return None
    if not all(np.all((a >= 0) & (a <= 1)) for a in (points, point)):
        return None
    image = np.ascontiguousarray(points[:, :2])
    court = np.ascontiguousarray(points[:, 2:])
    if len(np.unique(image, axis=0)) < 6 or len(np.unique(court, axis=0)) < 6:
        return None
    hull = cv2.convexHull(image)
    if (
        cv2.contourArea(hull) < 0.01
        or cv2.pointPolygonTest(hull, tuple(map(float, point)), False) < 0
    ):
        return None
    if cv2.contourArea(cv2.convexHull(court)) < 0.05:
        return None
    matrix, _ = cv2.findHomography(image, court, 0)
    if matrix is None or np.linalg.cond(matrix) > 1e5:
        return None
    mapped = cv2.perspectiveTransform(image[:, None, :], matrix)[:, 0, :]
    if not np.max(np.linalg.norm(mapped - court, axis=1)) <= 0.025:
        return None
    x, y, z = matrix @ [*point, 1]
    if abs(z) < 1e-8 or not all(
        math.isfinite(v) and 0 <= v <= 1 for v in (x / z, y / z)
    ):
        return None
    return round(float(x / z), 5), round(float(y / z), 5)


def shot_files(folder, rows, calibration, manifest):
    fields = [
        "event_index",
        "timestamp",
        "team",
        "jersey_number",
        "event_type",
        "shot_zone",
        *LOCATION,
        "youtube_link",
        "description",
    ]
    shots = []
    for i, row in enumerate(rows, 1):
        row.update(court_x=None, court_y=None, location_method=None)
        if row["event_type"] not in SHOTS:
            continue
        row["location_method"] = "UNRESOLVED"
        if (
            calibration
            and calibration.get("source_sha256") == manifest["source_sha256"]
        ):
            observation = calibration["shots"].get(str(i))
            if observation and all(
                observation.get(k) == row[k]
                for k in ("timestamp", "team", "event_type")
            ):
                xy = project(
                    calibration["views"][observation["view"]], observation["foot"]
                )
                if xy:
                    row.update(
                        court_x=xy[0], court_y=xy[1], location_method="HOMOGRAPHY"
                    )
        shots.append(dict(row, event_index=i))
    unresolved = [s for s in shots if s["court_x"] is None]
    manifest.update(shot_count=len(shots), unresolved_shot_count=len(unresolved))
    for file, data in [
        ("shot_chart", shots),
        ("unresolved_shot_locations", unresolved),
    ]:
        with (folder / (file + ".csv")).open("w", encoding="utf8", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(data)
