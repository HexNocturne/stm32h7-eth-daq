"""Board-specific RMII, MDI, return and ADC screening based on native routes and IPC."""

import argparse
import hashlib
import heapq
import json
import math
import runpy
from collections import defaultdict
from pathlib import Path

import numpy as np
from gerbonara.ipc356 import Netlist
from gerbonara.utils import MM
from scipy.linalg import expm
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import unary_union

root = Path(__file__).resolve().parents[1]


def read(p):
    return json.loads(p.read_text())


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def flight(row, pads, ends, spec):
    # This design routes from pad centers to pad centers. Explicit layer changes only.
    graph = defaultdict(list)

    def key(p, l):
        return (round(p[0], 4), round(p[1], 4), l)

    def edge(i, j, mm, via):
        graph[i].append((j, mm, via))
        graph[j].append((i, mm, via))

    for s in row["segments"]:
        a, b = s["a"], s["b"]
        edge(key(a, s["layer"]), key(b, s["layer"]), math.dist(a, b), 0)
    for p in row["vias"]:
        edge(key(p, 1), key(p, 2), 0, 1)

    def endpoint(label):
        assert label in row["pins"]
        p = pads[label]
        node = min((k for k in graph if k[2] == 1), key=lambda k: math.dist(k[:2], p))
        assert math.dist(node[:2], p) < 0.004, (label, node, p)
        return node

    src, dst = map(endpoint, ends)
    q = [(0, src, 0)]
    done = set()
    while q:
        length, node, via = heapq.heappop(q)
        if node == dst:
            return {
                "xyMm": length,
                "viaCount": via,
                "ns": [
                    (length * s + via * t) / 1000
                    for s, t in zip(spec["psPerMm"], spec["viaPs"])
                ],
            }
        if node in done:
            continue
        done.add(node)
        for nxt, d, v in graph[node]:
            heapq.heappush(q, (length + d, nxt, via + v))
    raise ValueError(ends)


def timing(nets, pads, spec):
    paths = {n: flight(nets[n], pads, p, spec) for n, p in spec["paths"].items()}
    clocks = {}
    for name, r, pin in [("REF_M", "R13", "U1.35"), ("REF_P", "R14", "U2.5")]:
        xo = flight(nets["XO"], pads, ["Y1.3", r + ".1"], spec)
        branch = flight(nets[name], pads, [r + ".2", pin], spec)
        clocks[name] = {
            "xo": xo,
            "branch": branch,
            "ns": [a + b for a, b in zip(xo["ns"], branch["ns"])],
        }
    period = 20 / (1 + spec["oscillatorPpm"] * 1e-6)
    reports = {}
    for rev in ("V", "Y"):
        result = {}
        m = spec[rev]
        phy = spec["phy"]
        for n, path in paths.items():
            tx = n.startswith("TX")
            launch, capture = (
                (m["enable" if n == "TXEN" else "tx"], phy["capture"])
                if tx
                else (phy["launch"], m["crs" if n == "CRS_DV" else "rx"])
            )
            src, dst = clocks["REF_M"]["ns"], clocks["REF_P"]["ns"]
            if not tx:
                src, dst = dst, src
            setup = (
                period
                + dst[0]
                - src[1]
                - launch[1]
                - path["ns"][1]
                - capture[0]
                - spec["uncertaintyNs"]
            )
            hold = (
                src[0]
                - dst[1]
                + launch[0]
                + path["ns"][0]
                - capture[1]
                - spec["uncertaintyNs"]
            )
            result[n] = {
                "setupNs": setup,
                "holdNs": hold,
                "positive": min(hold, setup) > 0,
            }
        reports[rev] = result
    return {"paths": paths, "clocks": clocks, "periodMinNs": period, "margin": reports}


def via_response(nh, pf, mhz):
    # Lossless symmetric series-L / shunt-C / series-L transition in 50 ohms.
    w = 2j * math.pi * mhz * 1e6
    z, y = w * nh * 1e-9 / 2, w * pf * 1e-12
    a, b, c = 1 + z * y, 2 * z + z * z * y, y
    denom = 2 * a + b / 50 + c * 50
    s11, s21 = abs((b / 50 - c * 50) / denom), abs(2 / denom)
    assert abs(s11 * s11 + s21 * s21 - 1) < 1e-10
    return {
        "MHz": mhz,
        "pF": pf,
        "reflectionPercent": 100 * s11,
        "transmissionPercent": 100 * s21,
    }


def returns(nets, drills, span, cfg, planes):
    ground = [p for n, p, d in drills if n == "GND"]
    rows = []
    for n in ["TXD0", "TXD1", "TXEN", "RXD0", "RXD1", "CRS_DV", "REF_P", "REF_M"]:
        for p in nets[n]["vias"]:
            dist, q = min((math.dist(p, q), q) for q in ground)
            holes = [
                d for name, q0, d in drills if n == name and math.dist(p, q0) < 0.004
            ]
            assert len(holes) == 1 and dist > 0.76
            assert any(
                g == "GND" and pt == q and abs(dia - holes[0]) < 0.001
                for g, pt, dia in drills
            )
            # Parallel round conductors, equal finished hole diameters. External L only.
            L = 0.4 * span * math.acosh(dist / holes[0])
            # Direct radial return path beyond the signal antipad and before the GND bore.
            line = LineString([p, q])
            ray = LineString([line.interpolate(0.58), line.interpolate(dist - 0.18)])
            clear = {lid: ray.difference(plane).length for lid, plane in planes.items()}
            rows.append(
                {
                    "net": n,
                    "via": p,
                    "nearestGnd": q,
                    "spacingMm": dist,
                    "loopNH": L,
                    "frequencySweep": [
                        via_response(L, pf, f)
                        for pf in (0.3, 0.8)
                        for f in (50, 350, 1000)
                    ],
                    "gapOnReturnRayMm": clear,
                    "inductiveMv": L * cfg["currentMA"] / cfg["edgeNs"],
                    "withinBudget": dist <= cfg["maxDistanceMm"],
                }
            )
    assert len(rows) > 0
    return rows


def adc(c):
    rc = c["sampleCapPf"] * 1e-12
    ta = c["sampleCycles"] / c["clockMHz"] * 1e-6
    tc = c["conversionCycles"] / c["clockMHz"] * 1e-6
    ts = 1 / c["rate"]
    assert ts > ta + tc
    v = c["vref"]
    lsb = v / 65536
    kT = 1.380649e-23 * (273.15 + c["temperatureC"])
    white = v / (2 * math.sqrt(2)) * 10 ** (-c["snrDB"] / 20)
    tests = []
    tol = c["seriesTolerance"]
    for wiper in (0, 0.25, 0.5, 0.75, 1):
        for corner, pot, res, cap in [
            ("typ", 1, 1, 1),
            ("fast", 0.9, 1 - tol, c["effectiveCapFloor"]),
            ("slow", 1.1, 1 + tol, 1.1),
            ("weak", 1.1, 1 + tol, c["effectiveCapFloor"]),
        ]:
            R = c["seriesOhms"] * res + c["potOhms"] * pot * wiper * (1 - wiper)
            if corner in ("weak", "slow"):
                R += c["contactBudgetOhms"]
            C = c["capNF"] * cap * 1e-9
            sw = c["switchOhms"]
            # Error states relative to ideal source, two capacitors during track.
            A = np.array(
                [[-(1 / R + 1 / sw) / C, 1 / sw / C], [1 / sw / rc, -1 / sw / rc]]
            )
            B = expm(A * ta)
            decay = math.exp(-(ts - ta) / (R * C))
            # Stress: full-scale sampling capacitor mismatch on every conversion.
            dc = B[0, 1] * v * decay / (1 - B[0, 0] * decay)
            stress = B[1, 0] * dc + B[1, 1] * v
            tests.append(
                {
                    "wiper": wiper,
                    "corner": corner,
                    "Rohm": R,
                    "fcHz": 1 / (2 * math.pi * R * C),
                    "settleHalfLsbMs": math.log(131072) * R * C * 1e3,
                    "capThermalUv": math.sqrt(kT / C) * 1e6,
                    "leakMv": c["leakNA"] * 1e-6 * R,
                    "fullStepRecurringLsbs": stress / lsb,
                    "refScaleMv": wiper * v * c["refTolerance"] * 1e3,
                }
            )
    ripple = []
    # Small-signal ratio error from ripple shared by the divider and VREF+.
    tau = (c["seriesOhms"] + c["potOhms"] / 4) * c["capNF"] * 1e-9
    for freq in (0, 50, 100, 997, 1000, 1003):
        w = 2 * math.pi * freq
        single = 500 * abs(
            1 / (1 + 1j * w * tau) - 1
        )  # 1 mV peak supply disturbance at midpoint
        gain = abs(np.mean(np.exp(-1j * w * np.arange(c["samples"]) / c["rate"])))
        ripple.append({"hz": freq, "peakUv": single, "afterMeanPeakUv": single * gain})
    return {
        "midpointRefSweep": ripple,
        "maxSourceOhms": max(r["Rohm"] for r in tests),
        "withinSourceLimit": max(r["Rohm"] for r in tests) <= 170,
        "dividerMA": v * 1e3 / c["potOhms"],
        "maxDividerMW": (v * (1 + c["refTolerance"])) ** 2 * 1e3 / (0.9 * c["potOhms"]),
        "lsbUv": lsb * 1e6,
        "trackUs": ta * 1e6,
        "busyUs": (ta + tc) * 1e6,
        "quantizationUv": lsb * 1e6 / math.sqrt(12),
        "sampleThermalUv": math.sqrt(kT / rc) * 1e6,
        "whiteProxyUv": white * 1e6,
        "avgProxyUv": white * 1e6 / math.sqrt(c["samples"]),
        "typ20LsbMv": 20 * lsb * 1e3,
        "halfCodeMv": lsb * 500,
        "delayMs": 500 * (c["samples"] - 1) / c["rate"],
        "cases": tests,
    }


def mdi(nets, stack, skill, cfg):
    mod = runpy.run_path(str(skill / "scripts/integrity-impedance.py"))
    solve = mod["solve"]
    t, a, b = mod["stack_section"](stack, "1", ["15"])
    coat, _ = mod["surface"](stack, {}, a, b)
    h, dk = b[0]
    out = []
    for n in ("TX", "RX"):
        p, q = [nets[n + "_" + k]["segments"] for k in "PN"]
        widths = [s["widthMm"] for s in p + q]
        assert max(widths) - min(widths) < 0.00001 and all(
            s["layer"] == 1 for s in p + q
        )
        w = sum(widths) / len(widths)
        plus, minus = [[LineString([s["a"], s["b"]]) for s in segs] for segs in (p, q)]
        closest = min(
            (l.distance(r), i, j)
            for i, l in enumerate(plus)
            for j, r in enumerate(minus)
        )
        pitch, i, j = closest
        cases = []
        for label, dw, dh, de in cfg["corners"]:
            values = []
            for gap in (pitch - w - dw, None):
                vals = [
                    solve(w + dw, gap, t, (), ((h + dh, dk + de),), res, coat)
                    * (2 if gap is None else 1)
                    for res in (14, 26)
                ]
                z = vals[-1]
                margin = max(0.01 * z, 2 * abs(vals[0] - z))
                values.append(
                    {
                        "zOhm": z,
                        "marginOhm": margin,
                        "inside": z - margin >= 90 and z + margin <= 110,
                    }
                )
            cases.append(
                {"corner": label, "closestParallel": values[0], "uncoupled": values[1]}
            )
        out.append(
            {
                "pair": n,
                "widthMm": w,
                "closestPitchMm": pitch,
                "closestIds": [p[i]["id"], q[j]["id"]],
                "cases": cases,
            }
        )
    return out


def copper(skill, f, nets, pads):
    layers = {}

    def gather(ext, islands):
        layers[ext] = islands

    check = runpy.run_path(str(skill / "scripts/production-dfm.py"))["run"]
    result = check(
        f / "gerber.zip", f / "board.356", expected_layers=6, inspect_copper=gather
    )
    assert result["status"] == "passed"
    planes = {
        key: max(
            (poly for poly, names in layers[key] if names == ("GND",)),
            key=lambda p: p.area,
        )
        for key in (".g1", ".g4")
    }
    # Reconstruct the exact isolated antipad by connected boundary, with no radius
    # waiver. Reject any void enclosing a second drill in the release checks.
    foot = Point(pads["J1.1"])
    (aperture,) = [
        Polygon(ring)
        for ring in planes[".g1"].interiors
        if Polygon(ring).contains(foot)
    ]
    assert aperture.area < 5 and aperture.length < 9
    residual = []
    for s in nets["TX_P"]["segments"]:
        path = LineString([s["a"], s["b"]])
        cut = path.buffer(0.125 + s["widthMm"] / 2, cap_style="flat").difference(
            planes[".g1"]
        )
        residual.append(cut.difference(foot.buffer(1.02, quad_segs=64)))
    region = unary_union(residual)
    return (
        planes,
        aperture,
        {
            "j1VoidBounds": aperture.bounds,
            "residualUnionMm2": region.area,
            "outsideJ1VoidMm2": region.difference(aperture).area,
        },
    )


def main():
    if not __debug__:
        raise RuntimeError("Run without -O")
    ap = argparse.ArgumentParser()
    ap.add_argument("--skill", required=True, type=Path)
    ap.add_argument("--root", type=Path, default=root)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    d = a.root
    v = d / "verification"
    f = d / "fabrication"
    spec = read(d / "acceptance/engineering.json")
    groups = read(v / "groups.json")
    export = read(v / "export.json")
    assert groups["pcbUuid"] == export["uuid"] and groups["status"] == "passed"
    assert read(v / "dfm.json")["status"] == "passed"
    for name in ("gerber.zip", "board.356"):
        assert (
            sha(f / name)
            == export["sha256"][name]
            == read(v / "dfm.json")["inputsSha256"][name]
        )
    c = spec["adc"]
    for file in ("schematic-netlist.json", "pcb-netlist.json"):
        assert sha(v / file) == export["sha256"][file]
        parts = {
            x["props"]["Designator"]: x for x in read(v / file)["components"].values()
        }
        for ref, (name, value, pins) in {
            "R1": ("seriesOhms", {"1k": 1000, "22R": 22}, ["WIPER", "ADC_IN"]),
            "RV1": (
                "potOhms",
                {"10k 3296W": 10000, "200R 3296W": 200},
                ["GND", "WIPER", "VDDA"],
            ),
            "C23": ("capNF", {"100n": 100, "4u7": 4700}, ["ADC_IN", "GND"]),
        }.items():
            part = parts[ref]
            assert value[part["props"]["Value"]] == c[name], ref
            assert [
                part["pinInfoMap"][str(i + 1)]["net"] for i in range(len(pins))
            ] == pins, ref
        for ref in ("R13", "R14"):
            assert parts[ref]["props"]["Value"] == "22R"
    nets = groups["nets"]
    pads = {}
    drills = []
    for t in Netlist.open(f / "board.356").test_records:
        if t.x is None or t.y is None:
            continue
        p = (MM(t.x, t.unit), MM(t.y, t.unit))
        if t.is_via and t.is_plated:
            drills.append((t.net_name, p, MM(t.hole_dia, t.unit)))
        elif t.ref_des and t.pin:
            pads[t.ref_des + "." + str(t.pin)] = p
    ep = pads["U2.25"]
    via_in_ep = [
        (pt, diam)
        for net, pt, diam in drills
        if net == "GND" and max(abs(x - y) for x, y in zip(pt, ep)) < 1.25
    ]
    assert len(drills) == read(v / "dfm.json")["coverage"]["viaDrills"]["verifiedVias"]
    stack = export["stack"]
    assert stack["unit"] == "mil"
    layers = [x for x in stack["layers"] if x["kind"] in ("copper", "dielectric")]
    span = (
        sum(x["thickness"] for x in layers[2:-2])
        - (layers[2]["thickness"] + layers[-3]["thickness"]) / 2
    ) * 0.0254
    assert 1.2 < span < 1.3
    planes, aperture, j1 = copper(a.skill, f, nets, pads)
    assert not any(aperture.covers(Point(p)) for n, p, d in drills)
    assert not any(aperture.covers(Point(p)) for n, p in pads.items() if n != "J1.1")
    res = {
        "j1": j1,
        "exposedPadVias": via_in_ep,
        "inputs": {
            str(p.relative_to(d)): sha(p)
            for p in [
                f / "board.356",
                f / "gerber.zip",
                v / "groups.json",
                v / "export.json",
                d / "acceptance/engineering.json",
            ]
        },
        "timing": timing(nets, pads, spec["rmii"]),
        "groundSpanMm": span,
        "transitions": returns(nets, drills, span, spec["return"], planes),
        "adc": adc(spec["adc"]),
        "mdi": mdi(nets, stack, a.skill, spec["mdi"]),
    }
    a.out.write_text(json.dumps(res, indent=2) + "\n")
    for rev, rows in res["timing"]["margin"].items():
        print(
            rev,
            [
                (n, round(x["setupNs"], 3), round(x["holdNs"], 3))
                for n, x in rows.items()
            ],
        )
    print("max ground spacing", max(r["spacingMm"] for r in res["transitions"]))
    for r in res["mdi"]:
        print(
            r["pair"],
            [
                (
                    x["corner"],
                    round(x["closestParallel"]["zOhm"], 2),
                    round(x["uncoupled"]["zOhm"], 2),
                )
                for x in r["cases"]
            ],
        )


if __name__ == "__main__":
    main()
