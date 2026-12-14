"""Compare the released artwork against the full-aperture Rev B baseline."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import sys
import zipfile

from shapely.geometry import box
from shapely.ops import unary_union


def read_zip(path):
    with zipfile.ZipFile(path) as z:
        return {name: z.read(name).decode("utf-8-sig") for name in z.namelist() if not name.endswith("/")}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def audit(old, new, skill):
    sys.path.insert(0, str(skill / "scripts"))
    cam = runpy.run_path(str(skill / "scripts/production-dfm.py"))
    silk = runpy.run_path(str(skill / "scripts/check-silkscreen.py"))
    a, b = (read_zip(d / "gerber.zip") for d in (old, new))
    assert set(a) == set(b)
    mask = "Gerber_TopPasteMaskLayer.GTP"
    ep = box(32.75, 28.75, 35.25, 31.25)
    windows = unary_union([box(x - .5, y - .5, x + .5, y + .5)
                           for x in (33.4, 34.6) for y in (29.4, 30.6)])
    before, after = (cam["composed"](data[mask]) for data in (a, b))
    actual = after.intersection(ep)
    assert abs(before.intersection(ep).area - ep.area) < 1e-6
    assert len(list(cam["parts"](actual))) == 4
    assert actual.symmetric_difference(windows).area < 1e-6
    outside = before.symmetric_difference(after).difference(ep).area
    assert outside < 1e-6, outside
    verified = []
    for name in sorted(set(a) - {mask}):
        ext = Path(name).suffix.lower()
        if ext.startswith(".g"):
            parse = cam["outline"] if ext == ".gko" else cam["composed"]
            assert silk["contours_equal"](a[name], b[name], parse), name
        else:
            def records(text):
                return [line for line in text.splitlines() if not line.startswith(";")]
            assert records(a[name]) == records(b[name]), name
        verified.append(name)
    def ipc(path):
        lines = (path / "board.356").read_text(encoding="utf-8-sig").splitlines()
        return sorted(line.rstrip() for line in lines if line and not line.startswith("C"))
    assert ipc(old) and ipc(old) == ipc(new)
    return dict(status="passed", unit="mm", baselineSha256=digest(old / "gerber.zip"),
                gerberSha256=digest(new / "gerber.zip"), ipcRecords=len(ipc(new)),
                unchangedLayers=verified, unchangedAreaToleranceMm2=silk["TOL"]**2,
                changedLayer=mask, changedOutsidePadMm2=outside, pad="U2.25",
                beforeMm2=ep.area, afterMm2=actual.area, coverage=actual.area / ep.area,
                windows=[list(p.bounds) for p in cam["parts"](actual)])


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O")
    parser = argparse.ArgumentParser()
    for param in ("skill", "baseline", "current", "out"):
        parser.add_argument("--" + param, type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.baseline, args.current, args.skill)
    args.out.write_text(json.dumps(result, indent=2) + "\n")
    print(result["status"], result["coverage"], "coverage")
