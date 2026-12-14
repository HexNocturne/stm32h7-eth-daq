"""Measure missing ground under routed traces, retaining every launch exclusion."""

import argparse
import hashlib
import json
import runpy
from pathlib import Path

from shapely.geometry import LineString, Point
from shapely.ops import unary_union

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--skill", type=Path, required=True)
parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
args = parser.parse_args()
root = args.root
cam = root / "fabrication"
report = root / "verification"
dfm = runpy.run_path(str(args.skill / "scripts/production-dfm.py"))
layers = {}
holes = []


def capture(ext, islands):
    layers[ext] = islands


def barrel(poly, data, exts, labels):
    if len(labels) == 1:
        holes.append((labels[0], poly.centroid))


result = dfm["run"](
    cam / "gerber.zip",
    cam / "board.356",
    expected_layers=6,
    inspect_copper=capture,
    inspect_barrel=barrel,
)
assert result["status"] == "passed"
routes = json.loads((report / "groups.json").read_text())
stack = json.loads((report / "export.json").read_text())
assert routes["pcbUuid"] == stack["uuid"] and routes["status"] == "passed"
assert (
    hashlib.sha256((cam / "gerber.zip").read_bytes()).hexdigest()
    == stack["sha256"]["gerber.zip"]
)
ground = {}
for key in (".g1", ".g4"):
    # A single contiguous island, not the union of ground fragments.
    ground[key] = max(
        (g for g, names in layers[key] if names == ("GND",)), key=lambda g: g.area
    )
issues = []
launches = []
checked = 0
for net, row in routes["nets"].items():
    for layer, ref, signal in [(1, ".g1", ".gtl"), (2, ".g4", ".gbl")]:
        segments = [x for x in row["segments"] if x["layer"] == layer]
        if not segments:
            continue
        copper = unary_union([g for g, names in layers[signal] if names == (net,)])
        assert not copper.is_empty
        for seg in segments:
            checked += 1
            center = LineString([seg["a"], seg["b"]])
            corridor = center.buffer(0.125 + seg["widthMm"] / 2, cap_style="flat")
            # Test the entire projected width plus one substrate height.
            missing = corridor.difference(ground[ref])
            absent = center.difference(copper.buffer(0.002))
            for name, p in holes:
                if name != net:
                    continue
                radius = (
                    0.565
                    if any(p.distance(Point(v)) < 0.004 for v in row["vias"])
                    else 1.02
                )
                launch = p.buffer(radius, quad_segs=64)
                if not missing.intersects(launch) and not absent.intersects(launch):
                    continue
                launches.append(
                    {
                        "net": net,
                        "id": seg["id"],
                        "center": [p.x, p.y],
                        "radiusMm": radius,
                        "affectedMm2": round(missing.intersection(launch).area, 6),
                    }
                )
                missing = missing.difference(launch)
                absent = absent.difference(launch)
            if not missing.is_empty or not absent.is_empty:
                p = (missing if not missing.is_empty else absent).representative_point()

                def nearest(same, point=p, net=net):
                    matches = [
                        (point.distance(q), name, q)
                        for name, q in holes
                        if (name == net) == same
                    ]
                    if matches:
                        distance, name, q = min(
                            matches, key=lambda candidate: candidate[0]
                        )
                        return {
                            "net": name,
                            "centerMm": [q.x, q.y],
                            "distanceMm": distance,
                        }

                issues.append(
                    {
                        "net": net,
                        "id": seg["id"],
                        "positionMm": [p.x, p.y],
                        "layer": layer,
                        "nearestSameNetDrill": nearest(True),
                        "nearestOtherDrill": nearest(False),
                        "missingGroundMm2": missing.area,
                        "missingTraceMm": absent.length,
                    }
                )
out = {
    "status": "review" if issues else "passed-outside-launches",
    "issues": issues,
    "checkedSegments": checked,
    "groundIslandMm2": {n: g.area for n, g in ground.items()},
    "exclusions": launches,
    "gerberSha256": stack["sha256"]["gerber.zip"],
    "limits": "Individual straight traces only. Same-net drilled launches excluded. No impedance or timing signoff.",
}
(report / "reference.json").write_text(json.dumps(out, indent=2) + "\n")
print(out["status"], checked, len(launches), len(issues), issues[:3])
