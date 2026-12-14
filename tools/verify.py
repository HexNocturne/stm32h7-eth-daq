"""Cross-check Rev B firmware pin order, saved EDA evidence and release artifacts."""

import csv
import hashlib
import json
import math
import re
import struct
from pathlib import Path

root = Path(__file__).resolve().parents[1]
evidence = root / "verification"


def read(name):
    return json.loads((evidence / (name + ".json")).read_text())


def digest(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


def components(name):
    return {
        item["props"]["Designator"]: item for item in read(name)["components"].values()
    }


if not __debug__:
    raise RuntimeError("Run without -O")
manifest = read("sha256")
for name, sha in manifest.items():
    assert digest(root / name) == sha, name
print("PASS SHA-256", len(manifest), "files")
sch, pcb = components("schematic-netlist"), components("pcb-netlist")
assert set(sch) == set(pcb) and len(pcb) == 60
intent = json.loads((root / "acceptance/intent.json").read_text())
for ref, rule in intent["components"].items():
    for data in (sch, pcb):
        actual = data[ref]
        for prop, value in rule["properties"].items():
            assert actual["props"][prop] == value, (ref, prop)
        for pin, net in rule["pins"].items():
            assert actual["pinInfoMap"][pin]["net"] == (net or ""), (ref, pin)
assert len(intent["components"]) == 60
assert sum(len(v["pins"]) for v in intent["components"].values()) == 302
for netlist in (sch, pcb):
    for ref, rule in intent["components"].items():
        pins_by_name = netlist[ref]["pinInfoMap"]
        # J1's unnumbered mechanical posts share an empty EDA entry.
        if "" in pins_by_name:
            assert netlist is pcb and ref == "J1" and not any(pins_by_name[""].values())
        assert set(pins_by_name) - {""} == set(rule["pins"]), ref
fw = root / "firmware"
source = (fw / "src/main.rs").read_text()
args = source.split("Ethernet::new(", 1)[1].split(");", 1)[0]
pins = re.findall(r"p\.(P[A-Z]\d+)\b", args)
# Embassy 0.6 RMII constructor argument order, management bus last.
order = ["REF_M", "CRS_DV", "RXD0", "RXD1", "TXD0", "TXD1", "TXEN", "MDIO", "MDC"]
assert len(pins) == len(order)
mapping = {net: pins[index] for index, net in enumerate(order)}
for signal, pattern in [
    ("PHY_RST", r"Output::new\(p\.(P[A-Z]\d+)"),
    ("ADC_IN", r"let mut input = p\.(P[A-Z]\d+)"),
]:
    mapping[signal] = re.search(pattern, source).group(1)
for net, gpio in mapping.items():
    matches = [p["name"] for p in sch["U1"]["pinInfoMap"].values() if p["net"] == net]
    assert matches == [gpio], (net, gpio, matches)
for name, sha in read("export")["sha256"].items():
    file = (evidence if name.endswith(".json") else root / "fabrication") / name
    assert digest(file) == sha, file
assert read("drc")["totalCount"] == 0 and read("dfm")["status"] == "passed"
assert read("export")["pinCheck"]["status"] == "passed"
assert read("groups")["status"] == "passed"
assert read("erc") == []
assert not read("si")["hasLimitViolations"]
stencil = read("stencil")
assert stencil["status"] == "passed" and stencil["coverage"] == 0.64
assert stencil["gerberSha256"] == read("export")["sha256"]["gerber.zip"]
assert stencil["changedOutsidePadMm2"] == 0
assert len(stencil["windows"]) == 4
sim = read("interface")
assert sim["status"] == "passed" and not sim["issues"]
assert sim["configSha256"] == digest(root / "acceptance/interface.json")
assert sim["inputs"] == read("cross-check")["simulation"]
assert read("cross-check")["release"] == read("export")["sha256"]
assert sim["ercCount"] == sim["drcCount"] == 0
assert len(sim["returns"]["transitions"]) == 10
assert len(sim["timing"]["margin"]["V"]) == 6
assert all(x["passed"] and x["required"] for x in sim["timing"]["margin"]["V"].values())
assert not sim["adc"]["violations"] and sim["adc"]["worst"]["maxSourceOhms"] <= 170
assert all(digest(root / name) == sha for name, sha in read("engineering")["inputs"].items())
assert read("assembly")["passed"] and read("smt-order")["status"] == "passed"
for name, sha in read("smt-order")["outputSha256"].items():
    assert digest(root / "assembly" / name) == sha
for name in ("silkscreen", "assembly-silkscreen"):
    assert (
        read(name)["status"] == "passed"
        and read(name)["gerberSha256"] == read("export")["sha256"]["gerber.zip"]
    )
models = json.loads((root / "previews/placement-models.json").read_text())
assert set(models["placements"]) == set(pcb)
for name, sha in models["inputsSha256"].items():
    assert (
        digest(root / ("assembly" if name.endswith(".csv") else "fabrication") / name)
        == sha
    )
with (root / "assembly/separate-process.csv").open(encoding="utf-8-sig") as f:
    assert {row["Designator"] for row in csv.DictReader(f)} == {"J1", "J2", "J3", "RV1"}
asm = root / "assembly"
for name in ("BOM.tsv", "CPL.tsv"):
    assert digest(asm / ("native-" + name)) == read("smt-order")["baselineSha256"][name]


def csv_rows(name):
    with (asm / name).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


catalog = json.loads((asm / "catalog.json").read_text())["items"]
assert len(catalog) == 20
parts = {}
for part in catalog:
    for ref in part["references"]:
        assert ref not in parts
        parts[ref] = (part["code"], part["mpn"])
        for source_list in (sch, pcb):
            fields = source_list[ref]["props"]
            assert parts[ref] == (
                fields["Supplier Part"],
                fields["Manufacturer Part"],
            ), ref
            assert part["deviceUuid"] == fields["Catalog Device Source"], ref
            assert fields["Manufacturer"] == part["manufacturer"]
            assert fields["Project Land Pattern"] == part["localLandPattern"]
            assert fields["FootprintName"] == part["footprint"]
            assert fields["Value"] == fields["Name"] == fields["DeviceName"]
            assert models["placements"][ref]["code"] == part["code"]
assert set(parts) == set(pcb)
assert parts["U1"] == ("C114408", "STM32H743ZIT6")
assert models["nativeIpcPadChecks"] == 303
hand = csv_rows("separate-process.csv")
through = csv_rows("through-hole.csv")
assert len(through) == len(hand) == 4
assert {r["位号"]: (r["C 编号"], r["型号"]) for r in through} == {
    r["Designator"]: parts[r["Designator"]] for r in hand
}
for line in hand:
    assert parts[line["Designator"]] == (line["嘉立创元件编号"], line["MPN"])
smt = set()
for line in csv_rows("BOM.csv"):
    refs = line["Designator"].split(",")
    assert len(refs) == int(line["Quantity"])
    for ref in refs:
        assert ref not in smt and parts[ref] == (
            line["嘉立创元件编号"],
            line["Comment"],
        )
        smt.add(ref)
cpl = csv_rows("CPL.csv")
assert len(cpl) == len(smt) == 56 and smt == {row["Designator"] for row in cpl} == set(
    parts
) - {x["Designator"] for x in hand}
for row in cpl:
    assert row["Comment"] == parts[row["Designator"]][1]
assert read("dfm")["inputsSha256"] == {
    n: read("export")["sha256"][n] for n in ["gerber.zip", "board.356"]
}
assert read("reference")["gerberSha256"] == read("export")["sha256"]["gerber.zip"]
assert not any(issue["missingTraceMm"] for issue in read("reference")["issues"])
assert read("prototype")["findingCount"] == 0
print("PASS catalog, assembly and CAM", len(parts), "references")
binary = (fw / "dist/etherdaq.bin").read_bytes()
sp, reset = struct.unpack_from("<II", binary)
assert (
    0x24000000 < sp <= 0x24080000
    and 0x08000000 < reset < 0x08000000 + len(binary)
    and reset & 1
)
assert (fw / "src/index.html").read_bytes() in binary
assert b"/api/sample" in binary
print("PASS release, vector table, firmware page and pin mapping", mapping)
# DC source resistance is largest at the travel midpoint. This is a nominal RC model.
assert (
    sch["R1"]["props"]["Value"] == "22Ω"
    and sch["RV1"]["props"]["Value"] == "200Ω"
)
assert sch["C23"]["props"]["Value"] == "4.7uF"
tau = (22 + 200 / 4) * 4.7e-6
print(
    f"Midpoint tau {tau * 1e6:.0f} us, fc {1 / (2 * math.pi * tau):.1f} Hz, ideal 0.5 LSB step settling {math.log(131072) * tau * 1e3:.2f} ms"
)
print(
    "Separate review required: SI",
    read("si")["status"],
    "reference",
    read("reference")["status"],
    "ERC groups",
    len(read("erc")),
)

for ref in ("C23", "RV1", "R1"):
    for listing in (pcb, sch):
        row = listing[ref]["props"]
        assert row["DeviceName"] == row["Name"] == row["Value"]
    assert models["placements"][ref]["code"] == parts[ref][0]
for file in ("sch/Control/Control.esch2", "pcb/EtherDAQ.epcb2"):
    raw = (root / "eda" / file).read_text()
    assert "REV B" in raw and not any(
        name in raw for name in ("10k 3296W", "C5892179", "C21190", "REV A")
    )
a = read("rev-a-engineering")
b = read("engineering")
assert (
    digest(root / "acceptance/rev-a-engineering.json")
    == a["inputs"]["acceptance/engineering.json"]
)
for file, sha in b["inputs"].items():
    assert digest(root / file) == sha, file
assert read("si")["hasLimitViolations"] is False
assert len(b["timing"]["margin"]["V"]) == 6
assert all(path["positive"] for path in b["timing"]["margin"]["V"].values())
assert b["timing"]["margin"]["Y"]["RXD0"]["holdNs"] < 0
assert len(b["transitions"]) == 10
assert all(
    row["withinBudget"] and not any(row["gapOnReturnRayMm"].values())
    for row in b["transitions"]
)
assert any(not row["withinBudget"] for row in a["transitions"])
assert len(b["exposedPadVias"]) == 2
assert all(issue["net"] == "TX_P" for issue in read("reference")["issues"])
assert b["j1"]["outsideJ1VoidMm2"] == 0 and b["j1"]["residualUnionMm2"] < 0.001
assert len(b["mdi"]) == 2
for pair in b["mdi"]:
    assert all(
        case[mode]["inside"]
        for case in pair["cases"][:3]
        for mode in ("closestParallel", "uncoupled")
    )
    assert (
        not pair["cases"][3]["closestParallel"]["inside"]
        and not pair["cases"][4]["uncoupled"]["inside"]
    )
assert b["adc"]["withinSourceLimit"] and not a["adc"]["withinSourceLimit"]
assert max(x["fullStepRecurringLsbs"] for x in b["adc"]["cases"]) < 0.5
assert "CYCLES810_5" in source and "BITS16" in source and "from_millis(1)" in source
assert "COUNT: u32 = 50;" in (fw / "src/batch.rs").read_text()
assert all(name.encode() in binary for name in ("pp", "std_uv", "gap_us", "rev_id"))
print("PASS Rev B modeled limits for silicon V. Rev Y and stress corners excluded.")
