#!/usr/bin/env python3
"""Compare through-board slot evidence in two KiCad fabrication exports."""

import argparse
from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import asdict, dataclass
import hashlib
from io import BytesIO
import json
import math
from pathlib import Path
import re
import sys
from xml.etree import ElementTree as ET
import zipfile
import zlib

try:
    import lzma
except ImportError:  # Some minimal Python builds omit this optional codec.
    LZMA_ERRORS = ()
else:
    LZMA_ERRORS = (lzma.LZMAError,)

NS = "{http://webstds.ipc.org/2581}"
NUM = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)"
KEY = re.compile(r"[a-z0-9_.+-]+", re.ASCII)
SYMBOL = re.compile(r"\$([0-9]+)\s+(\S+)")
SPAN = ("F.CU", "B.CU")
IPC_MAX = 32 * 1024 * 1024
ZIP_MAX = 64 * 1024 * 1024
MEMBER_MAX = 8 * 1024 * 1024
SLOT_MAX = 10_000
Point = tuple[float, float]


class InputError(ValueError):
    """Unsupported, malformed, or ambiguous input."""


@dataclass(frozen=True)
class Slot:
    plating: str
    a_mm: Point
    b_mm: Point
    width_mm: float
    source: str

    @property
    def center_x(self) -> float:
        return (self.a_mm[0] + self.b_mm[0]) / 2


def require(condition, message):
    if not condition:
        raise InputError(message)


def number(token, source, *, scale=1.0):
    require(token is not None and len(token) <= 32 and re.fullmatch(NUM, token),
            f"{source}: expected a finite decimal number, got {token!r}")
    result = float(token) * scale
    require(abs(result) <= 10_000, f"{source}: number outside supported range")
    return result


def oblong(plating, center, horizontal, vertical, degrees, source):
    require(min(horizontal, vertical) > 0, f"{source}: nonpositive oval size")
    require(horizontal != vertical, f"{source}: equal oval axes are not a slot")
    width = min(horizontal, vertical)
    radius = abs(horizontal - vertical) / 2
    angle = math.radians(degrees % 180 + (90 if vertical > horizontal else 0))
    dx, dy = radius * math.cos(angle), radius * math.sin(angle)
    x, y = center
    return Slot(plating, (x - dx, y - dy), (x + dx, y + dy), width, source)


def exactly_one(nodes, source):
    require(len(nodes) == 1, f"{source}: expected exactly one record")
    return nodes[0]


def finite_input(path, maximum):
    with path.open("rb") as handle:
        data = handle.read(maximum + 1)
    require(len(data) <= maximum, f"{path.name}: input exceeds size limit")
    return data


def read_ipc(data):
    xml = data.decode("utf-8-sig")
    require(not re.search(r"<!\s*(?:DOCTYPE|ENTITY)\b", xml, re.IGNORECASE),
            "IPC: DTD and entity declarations are not supported")
    root = ET.fromstring(xml)
    require(root.tag == NS + "IPC-2581" and root.get("revision") == "C",
            "IPC: expected a KiCad IPC-2581 revision C XML")
    require(any(s.get("name") == "KiCad" for s in root.findall(
        f"{NS}HistoryRecord/{NS}FileRevision/{NS}SoftwarePackage")),
        "IPC: missing KiCad exporter metadata")
    ecad = exactly_one(root.findall(NS + "Ecad"), "IPC Ecad")
    header = exactly_one(ecad.findall(NS + "CadHeader"), "IPC CadHeader")
    unit = header.get("units")
    require(unit in {"MILLIMETER", "INCH"}, f"IPC: unsupported units {unit!r}")
    scale = 1.0 if unit == "MILLIMETER" else 25.4
    cad = exactly_one(ecad.findall(NS + "CadData"), "IPC CadData")
    step = exactly_one(cad.findall(NS + "Step"), "IPC board step")
    require(step.get("type") == "BOARD" and not step.findall(f".//{NS}StepRepeat"),
            "IPC: panel/step-repeat is not supported")
    datum = exactly_one(step.findall(NS + "Datum"), "IPC board datum")
    require(all(number(datum.get(axis), "IPC datum") == 0 for axis in ("x", "y")),
            "IPC: nonzero datum is not supported")

    layers = {}
    for layer in cad.findall(NS + "Layer"):
        key = layer.get("name")
        require(key and key not in layers, "IPC: missing or duplicate layer name")
        layers[key] = layer
    slots = []
    seen_names = set()
    handled = 0
    for layer_feature in step.findall(NS + "LayerFeature"):
        for group in layer_feature.findall(NS + "Set"):
            for cavity in group.findall(NS + "SlotCavity"):
                require(not group.attrib and all(c.tag == NS + "SlotCavity" for c in group)
                        and not layer_feature.findall(NS + "Xform"),
                        "IPC: unsupported enclosing slot transform or group")
                handled += 1
                require(handled <= SLOT_MAX, "IPC: too many slots")
                name = cavity.get("name")
                source = f"IPC {name or '(unnamed slot)'}"
                require(name and name not in seen_names, f"{source}: missing/duplicate name")
                seen_names.add(name)
                layer = layers.get(layer_feature.get("layerRef"))
                require(layer is not None and layer.get("layerFunction") == "ROUT"
                        and layer.get("polarity") == "POSITIVE",
                        f"{source}: expected positive ROUT layer")
                span = exactly_one(layer.findall(NS + "Span"), f"{source} span")
                require(tuple(span.get(a, "").upper() for a in ("fromLayer", "toLayer"))
                        == SPAN, f"{source}: not an F.Cu-to-B.Cu slot")
                flag = cavity.get("platingStatus")
                require(flag in {"PLATED", "NONPLATED"}, f"{source}: unknown plating")
                require(all(child.tag in {NS + n for n in ("Oval", "Xform", "Location")}
                            and not len(child) for child in cavity),
                        f"{source}: unsupported slot geometry")
                loc = exactly_one(cavity.findall(NS + "Location"), f"{source} Location")
                oval = exactly_one(cavity.findall(NS + "Oval"), f"{source} Oval")
                xforms = cavity.findall(NS + "Xform")
                require(len(xforms) <= 1, f"{source}: duplicate transform")
                angle = 0.0
                if xforms:
                    attributes = xforms[0].attrib
                    require(set(attributes) <= {"rotation"}, f"{source}: unsupported transform")
                    angle = number(attributes.get("rotation", "0"), source)
                center = tuple(number(loc.get(axis), source, scale=scale) for axis in "xy")
                axes = [number(oval.get(axis), source, scale=scale)
                        for axis in ("width", "height")]
                slots.append(oblong(str(flag), center, *axes, angle, source))
    require(handled == sum(1 for _ in root.iter(NS + "SlotCavity")),
            "IPC: unrecognized SlotCavity placement")
    return slots


def records(text, source, kinds):
    """Read simple key=value blocks used by KiCad's matrix and step metadata."""
    blocks = []
    mode = None
    fields = {}
    for ln, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        at = f"{source}:{ln}"
        if line.endswith("{"):
            tag = line[:-1].strip()
            require(kinds and tag in kinds and mode is None, f"{at}: unsupported block")
            mode, fields = tag, {}
        elif line == "}":
            require(mode is not None, f"{at}: unmatched block end")
            blocks.append((mode, fields))
            mode, fields = None, {}
        else:
            name, sep, value = line.partition("=")
            require(sep and re.fullmatch(r"[A-Z][A-Z0-9_]*", name) and name not in fields
                    and (mode is not None or not kinds), f"{at}: unsupported field")
            fields[name] = value.strip()
    require(mode is None, f"{source}: unclosed block")
    return blocks if kinds else fields


def read_features(text, source, unit, plating):
    scale = {"MM": 1.0, "INCH": 25.4}[unit]
    symbols = {}
    lines = []
    count = None
    feature_unit = None
    for ln, record in enumerate(text.splitlines(), 1):
        s = record.strip()
        if not s or s.startswith(("#", "@", "&")):
            continue
        at = f"{source}:{ln}"
        if s.startswith("UNITS="):
            require(feature_unit is None, f"{at}: repeated unit")
            feature_unit = s.removeprefix("UNITS=")
        elif s.startswith("$"):
            entry = SYMBOL.fullmatch(s)
            require(entry and entry[1] not in symbols, f"{at}: invalid/duplicate symbol")
            symbols[entry[1]] = entry[2]
        else:
            row = s.split(";", 1)[0].split()
            require(row, f"{at}: empty record")
            if row[0] == "F":
                require(len(row) == 2 and count is None and re.fullmatch(r"[0-9]{1,7}", row[1]),
                        f"{at}: invalid feature count")
                count = int(row[1])
            else:
                lines.append((at, row))
    require(feature_unit == unit, f"{source}: feature and job units disagree")
    require(count == len(lines), f"{source}: feature count disagrees with records")
    slots = []
    for at, row in lines:
        if row[0] == "P":
            require(len(row) in (7, 8) and row[4] == "P" and row[5].isdigit(),
                    f"{at}: unsupported pad record")
            symbol = symbols.get(row[3], "")
            round_shape = re.fullmatch(f"r({NUM})", symbol)
            oval_shape = re.fullmatch(f"oval({NUM})x({NUM})", symbol)
            require(round_shape or oval_shape, f"{at}: unsupported pad symbol {symbol!r}")
            center = tuple(number(v, at, scale=scale) for v in row[1:3])
            if len(row) == 8 and row[6] == "8":
                angle = -number(row[7], at)  # ODB explicit rotation is clockwise.
            else:
                require(len(row) == 7 and row[6] == "0", f"{at}: unsupported orientation")
                angle = 0.0
            if round_shape:
                require(number(round_shape[1], at, scale=scale / 1000) > 0,
                        f"{at}: nonpositive drill size")
                continue
            axes = [number(d, at, scale=scale / 1000) for d in oval_shape.groups()]
            slots.append(oblong(plating, center, *axes, angle, at))
        elif row[0] == "L":
            require(len(row) == 8 and row[6] == "P" and row[7].isdigit(),
                    f"{at}: unsupported routed line")
            symbol = re.fullmatch(f"r({NUM})", symbols.get(row[5], ""))
            require(symbol, f"{at}: routed line requires a round tool")
            x0, y0, x1, y1 = [number(v, at, scale=scale) for v in row[1:5]]
            width = number(symbol[1], at, scale=scale / 1000)
            require(width > 0 and (x0, y0) != (x1, y1), f"{at}: degenerate slot")
            slots.append(Slot(plating, (x0, y0), (x1, y1), width, at))
        else:
            raise InputError(f"{at}: unsupported drill feature {row[0]!r}")
        require(len(slots) <= SLOT_MAX, f"{source}: too many slots")
    return slots


def read_odb(data):
    with zipfile.ZipFile(BytesIO(data)) as archive:
        index = {}
        infos = archive.infolist()
        require(len(infos) <= 30_000, "ODB ZIP: too many members")
        for info in infos:
            # A ZIP64 offset can exceed the range of BytesIO.seek().
            require(0 <= info.header_offset <= archive.start_dir - zipfile.sizeFileHeader,
                    "ODB ZIP: invalid local header offset")
            name = info.filename
            pieces = name.rstrip("/").split("/")
            require(all(p and p not in {".", ".."} and ":" not in p and "\\"
                        not in p and "\x00" not in p for p in pieces),
                    "ODB ZIP: unsafe member name")
            if info.is_dir():
                continue
            key = name.casefold()
            require(key not in index, "ODB ZIP: duplicate file name")
            index[key] = info

        matrices = [key for key in index if key == "matrix/matrix"
                    or key.endswith("/matrix/matrix")]
        require(len(matrices) == 1, "ODB ZIP: expected exactly one job matrix")
        root = matrices[0].removesuffix("matrix/matrix")

        def member(relative):
            info = index.get(root + relative)
            require(info is not None, f"ODB ZIP: missing {relative}")
            require(info.file_size <= MEMBER_MAX, f"ODB ZIP: too large: {relative}")
            with archive.open(info) as handle:
                raw = handle.read(MEMBER_MAX + 1)
            require(len(raw) <= MEMBER_MAX, f"ODB ZIP: too large: {relative}")
            return raw.decode("utf-8-sig")

        meta = records(member("misc/info"), "ODB misc/info", set())
        require(meta.get("ODB_SOURCE") == "KiCad EDA" and meta.get("ODB_VERSION_MAJOR")
                == "8", "ODB ZIP: expected a KiCad ODB++ 8 job")
        unit = meta.get("UNITS")
        require(unit in {"MM", "INCH"}, "ODB ZIP: unsupported units")
        matrix = records(member("matrix/matrix"), "ODB matrix", {"STEP", "LAYER"})
        step = exactly_one([row for kind, row in matrix if kind == "STEP"], "ODB step")
        stepname = step.get("NAME", "").lower()
        require(KEY.fullmatch(stepname), "ODB matrix: unsupported step name")
        base = f"steps/{stepname}/"
        hdr = records(member(base + "stephdr"), "ODB stephdr", set())
        require(hdr.get("UNITS") == unit and all(number(hdr.get(k), "ODB stephdr") == 0
                for k in ("X_ORIGIN", "Y_ORIGIN", "X_DATUM", "Y_DATUM")),
                "ODB: inconsistent units or nonzero datum/origin")

        wanted = {"DRILL_PLATED_F.CU-B.CU": "PLATED",
                  "DRILL_NON-PLATED_F.CU-B.CU": "NONPLATED"}
        layers = {}
        slots = []
        for kind, row in matrix:
            if kind != "LAYER":
                continue
            name = row.get("NAME", "").upper()
            require(name and name not in layers, "ODB matrix: missing/duplicate layer name")
            layers[name] = row
            if name not in wanted:
                span = (row.get("START_NAME", "").upper(), row.get("END_NAME", "").upper())
                require(not (row.get("TYPE", "").upper() == "DRILL"
                             and span in (SPAN, SPAN[::-1])),
                        f"ODB matrix: unrecognized through-drill layer {name}")
                continue
            require(row.get("TYPE") == "DRILL" and row.get("CONTEXT") == "BOARD"
                    and row.get("POLARITY") == "POSITIVE"
                    and (row.get("START_NAME"), row.get("END_NAME")) == SPAN,
                    f"ODB matrix: invalid through-drill row {name}")
            path = base + f"layers/{name.lower()}/features"
            slots.extend(read_features(member(path), path, unit, wanted[name]))
        require(len(slots) <= SLOT_MAX, "ODB: too many slots in the board")
        require({"F.CU", "B.CU"} <= set(layers), "ODB matrix: no outer copper layer pair")
        for name in wanted.keys() - layers.keys():
            layer_root = base + f"layers/{name.lower()}/"
            require(not any(key.startswith(root + layer_root) for key in index),
                    f"ODB matrix: unlisted through-drill layer {name}")
        return slots


def match(expected, delivered, tolerance):
    """Conservative comparison: near-coincident candidates remain ambiguous."""
    order = sorted(range(len(delivered)), key=lambda j: delivered[j].center_x)
    centers = [delivered[j].center_x for j in order]
    eps = tolerance + 1e-12

    def near(p, q):
        return max(abs(x - y) for x, y in zip(p, q)) <= eps

    paths = {}
    reverse = Counter()
    checks = 0
    for i, s in enumerate(expected):
        low = bisect_left(centers, s.center_x - eps)
        high = bisect_right(centers, s.center_x + eps)
        checks += high - low
        require(checks <= 2_000_000, "too many adjacent slot candidates; cannot audit reliably")
        usable = order[low:high]
        hits = [j for j in usable if delivered[j].plating == s.plating
                and abs(s.width_mm - delivered[j].width_mm) <= eps
                and ((near(s.a_mm, delivered[j].a_mm) and near(s.b_mm, delivered[j].b_mm))
                     or (near(s.a_mm, delivered[j].b_mm) and near(s.b_mm, delivered[j].a_mm)))]
        paths[i] = (len(hits), hits[:10])
        reverse.update(hits)
    missing, matched, ambiguous = [], [], []
    for i, (count, hits) in paths.items():
        source = asdict(expected[i])
        if not hits:
            missing.append(source)
        elif count == 1 and reverse[hits[0]] == 1:
            matched.append({"expected": source, "odb": asdict(delivered[hits[0]])})
        else:
            ambiguous.append({"expected": source, "candidate_count": count,
                              "candidate_sources": [delivered[j].source for j in hits]})
    return {"matched": matched, "missing": missing, "ambiguous": ambiguous,
            "unexpected": [asdict(s) for j, s in enumerate(delivered) if not reverse[j]]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ipc_xml", type=Path, help="independently generated KiCad IPC-2581C XML")
    parser.add_argument("odb_zip", type=Path, help="KiCad ODB++ ZIP to check")
    parser.add_argument("--tolerance-mm", default="0.005",
                        help="max absolute difference per endpoint coordinate and width (default: 0.005)")
    parser.add_argument("--json", action="store_true", help="emit structured evidence on stdout")
    args = parser.parse_args(argv)
    try:
        tolerance = number(args.tolerance_mm, "tolerance")
        require(0 <= tolerance <= 0.05, "tolerance must be between 0 and 0.05 mm")
        ipc = finite_input(args.ipc_xml, IPC_MAX)
        odb = finite_input(args.odb_zip, ZIP_MAX)
        expected, delivered = read_ipc(ipc), read_odb(odb)
        require(expected or delivered, "no supported slots in either input; nothing checked")
        result = match(expected, delivered, tolerance)
        ok = not any(result[key] for key in ("missing", "unexpected", "ambiguous"))
        report = {"status": "match" if ok else "difference", "tolerance_mm": tolerance,
                  "ipc_slots": len(expected), "odb_slots": len(delivered),
                  "sha256": {"ipc": hashlib.sha256(ipc).hexdigest(),
                             "odb": hashlib.sha256(odb).hexdigest()}, **result}
    except ((InputError, OSError, OverflowError, UnicodeError, ET.ParseError, zipfile.BadZipFile,
             NotImplementedError, RuntimeError, EOFError, zlib.error) + LZMA_ERRORS) as exc:
        if args.json:
            print(json.dumps({"status": "invalid", "error": str(exc)}, ensure_ascii=True))
        else:
            print(f"Cannot check: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(report, ensure_ascii=True, indent=2, allow_nan=False))
    else:
        print(f"{report['status'].upper()}: {len(expected)} IPC slots, {len(delivered)} "
              f"ODB slots, {len(result['matched'])} unambiguous matches "
              f"(tolerance {tolerance:g} mm).")
        for state in ("missing", "unexpected", "ambiguous"):
            for row in result[state]:
                slot = row.get("expected", row)
                a, b = slot["a_mm"], slot["b_mm"]
                print(f"  {state}: {slot['source']} ({slot['plating']}), "
                      f"({a[0]:.6f}, {a[1]:.6f}) to ({b[0]:.6f}, {b[1]:.6f}), "
                      f"width {slot['width_mm']:g} mm")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
