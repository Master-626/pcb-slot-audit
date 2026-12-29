#!/usr/bin/env python3
"""Check KiCad ODB++ cadnet coordinates against pad centers in the same ZIP."""

import argparse
import hashlib
import json
import re
import stat
import struct
import sys
import zipfile
import zlib
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
from io import BytesIO, StringIO
from pathlib import Path

from slot_audit import (
    KEY,
    MEMBER_MAX,
    SYMBOL,
    ZIP_MAX,
    InputError,
    exactly_one,
    finite_input,
    number,
    records,
    require,
)

# Use integer picometres so zero tolerance, boundary hits and inch conversions
# don't depend on floating point subtraction.
MM = 1_000_000_000
SCALE = {"MM": Decimal("1e9"), "INCH": Decimal("2.54e10")}
TOP, BOTTOM, DRILL = 1, 2, 4
SIDES = {"T": TOP, "D": BOTTOM, "B": TOP | BOTTOM}
MAX_FILES = 4096
MAX_POINTS = 50_000
MAX_CENTERS = 50_000
MAX_SAMPLES = 16
MAX_PAIRS = 200_000
MAX_CANDIDATES = 64
MAX_CHECKS = 5_000_000
LOCAL_HEADER = struct.Struct("<6xHH4xIIIHH")
DATA_DESCRIPTOR = 1 << 3
ENCRYPTED_OR_PATCHED = (1 << 0) | (1 << 5) | (1 << 6)
ZIP64_SENTINEL = 0xffffffff
Point = tuple[int, int]


@dataclass(frozen=True)
class NetPoint:
    xy: Point
    side: str
    drilled: bool
    via: bool
    no_net: bool
    line: int

    @property
    def allowed(self):
        return SIDES[self.side] | (DRILL if self.drilled else 0)


def distance(token, source, unit="MM"):
    number(token, source)  # bounded, plain decimal syntax
    require(len(token) <= 24, f"{source}: too many digits")
    value = Decimal(token) * SCALE[unit]
    require(abs(value) <= 10_000 * MM and value == int(value),
            f"{source}: distance outside supported range or precision")
    return int(value)


def lines(text, source):
    for n, line in enumerate(StringIO(text, newline=None), 1):
        require(len(line) <= 8192, f"{source}:{n}: record too long")
        s = line.strip()
        if s and not s.startswith("#"):
            yield n, s


def read_cadnet(text, unit):
    """KiCad writes net-indexed endpoints, with a trailing v for vias."""
    header = False
    declared_unit = False
    nets = {}
    used = set()
    points = []
    for n, s in lines(text, "cadnet"):
        at = f"cadnet:{n}"
        row = s.split()
        if s.startswith("UNITS="):
            require(not declared_unit and not header and s == "UNITS=" + unit,
                    f"{at}: inconsistent or repeated units")
            declared_unit = True
        elif row[0] == "H":
            require(not header and row == ["H", "optimize", "n", "staggered", "n"],
                    f"{at}: unsupported header")
            header = True
        elif s.startswith("$"):
            key = row[0][1:]
            require(header and not points and len(row) == 2 and re.fullmatch(r"[0-9]{1,10}", key)
                    and key not in nets, f"{at}: invalid or duplicate net declaration")
            nets[key] = row[1]
            require(len(nets) <= MAX_POINTS, "cadnet: too many nets")
        else:
            require(len(row) >= 5 and row[0] in nets and row[4] in SIDES,
                    f"{at}: expected a declared net index, hole, X, Y and side T/D/B")
            hole, x, y = (distance(t, at, unit) for t in row[1:4])
            via = row[-1] == "v"
            if hole == 0:
                require(len(row) == 9 and distance(row[5], at, unit) > 0
                        and distance(row[6], at, unit) >= 0,
                        f"{at}: invalid surface point")
                flags = row[7:9]
            else:
                require(hole > 0 and row[7:] == ["staggered", "0", "0", "0"] + (["v"] if via else []),
                        f"{at}: invalid drilled point")
                flags = row[5:7]
            require(flags[0] == "e" and flags[1] in {"e", "c", "p", "s"},
                    f"{at}: unsupported endpoint or exposure")
            used.add(row[0])
            points.append(NetPoint((x, y), row[4], bool(hole), via, nets[row[0]] == "$NONE$", n))
            require(len(points) <= MAX_POINTS, "cadnet: too many net points")
    require(points, "cadnet: no net points to check")
    require(used == nets.keys(), "cadnet: net declaration without points")
    return points


def pad_centers(text, path, unit):
    """Only positive P records supply centers. Surface outlines are subrecords."""
    symbols = set()
    declared = None
    count = 0
    units = False
    surface = False
    for n, s in lines(text, path):
        at = f"{path}:{n}"
        if s.startswith("UNITS="):
            require(not units and s == "UNITS=" + unit, f"{at}: inconsistent or repeated units")
            units = True
            continue
        if s.startswith(("@", "&")):
            continue
        if s.startswith("$"):
            entry = SYMBOL.fullmatch(s)
            require(entry and entry[1] not in symbols, f"{at}: invalid or duplicate symbol")
            symbols.add(entry[1])
            require(len(symbols) <= MAX_CENTERS, f"{at}: too many symbols")
            continue
        row = s.partition(";")[0].split()
        require(row, f"{at}: empty feature")
        kind = row[0]
        if kind == "F":
            require(declared is None and len(row) == 2 and re.fullmatch("[0-9]{1,7}", row[1]),
                    f"{at}: invalid feature count")
            declared = int(row[1])
        elif surface:
            require(kind in {"OB", "OS", "OC", "OE", "SE"}, f"{at}: invalid surface record")
            surface = kind != "SE"
        else:
            require(declared is not None and kind in {"P", "L", "A", "S"},
                    f"{at}: unsupported feature")
            count += 1
            surface = kind == "S"
            if kind != "P":
                require(len(row) >= {"L": 8, "A": 11, "S": 3}[kind],
                        f"{at}: incomplete feature")
                continue
            require(len(row) in (7, 8) and row[3] in symbols and row[4] in {"P", "N"}
                    and row[5].isascii() and row[5].isdigit(), f"{at}: invalid pad record")
            if len(row) == 8:
                require(row[6] in {"8", "9"}, f"{at}: invalid pad orientation")
                number(row[7], at)
            else:
                require(re.fullmatch("[0-7]", row[6]), f"{at}: invalid pad orientation")
            x, y = (distance(t, at, unit) for t in row[1:3])
            if row[4] == "P":
                yield x, y
    require(units and not surface and declared == count,
            f"{path}: missing units, incomplete surface or wrong feature count")


def read_job(member):
    meta = records(member("misc/info"), "misc/info", set())
    require(meta.get("ODB_SOURCE") == "KiCad EDA" and meta.get("ODB_VERSION_MAJOR") == "8",
            "expected a KiCad ODB++ 8 job")
    unit = meta.get("UNITS")
    require(unit in SCALE, "expected MM or INCH job units")
    matrix = records(member("matrix/matrix"), "matrix", {"STEP", "LAYER"})
    step = exactly_one([r for kind, r in matrix if kind == "STEP"], "matrix step")
    name = step.get("NAME", "").lower()
    require(KEY.fullmatch(name) and name not in {".", ".."}, "matrix: invalid step name")
    base = f"steps/{name}/"
    hdr = records(member(base + "stephdr"), "stephdr", set())
    require(hdr.get("UNITS") == unit and all(number(hdr.get(k), "stephdr") == 0 for k in
            ("X_DATUM", "Y_DATUM", "X_ORIGIN", "Y_ORIGIN")),
            "inconsistent step units or nonzero step datum/origin")
    points = read_cadnet(member(base + "netlists/cadnet/netlist"), unit)

    copper, drills = {}, {}
    names, rows = set(), set()
    for kind, row in matrix:
        if kind != "LAYER":
            continue
        layer = row.get("NAME", "").lower()
        pos = row.get("ROW", "")
        require(layer and layer not in names and re.fullmatch("[1-9][0-9]{0,5}", pos)
                and pos not in rows, "matrix: invalid or duplicate layer name/row")
        names.add(layer)
        rows.add(pos)
        layer_type = row.get("TYPE", "").upper()
        require(layer_type != "MIXED", f"matrix: unsupported MIXED copper layer {layer}")
        if layer_type not in {"SIGNAL", "POWER_GROUND", "DRILL"}:
            continue
        require(KEY.fullmatch(layer) and layer not in {".", ".."} and row.get("CONTEXT") == "BOARD"
                and row.get("POLARITY") == "POSITIVE", f"matrix: unsupported layer {layer}")
        if layer_type == "DRILL":
            drills[layer] = {row.get(k, "").lower() for k in ("START_NAME", "END_NAME")}
        else:
            copper[int(pos)] = layer
    require(len(copper) >= 2, "matrix: missing outer copper layer pair")
    top, bottom = copper[min(copper)], copper[max(copper)]
    require(all(span == {top, bottom} for span in drills.values()),
            "matrix: only through-board drill layers are supported")
    layers = {top: TOP, bottom: BOTTOM, **dict.fromkeys(drills, DRILL)}
    centers = {}
    for layer, flag in layers.items():
        path = f"{base}layers/{layer}/features"
        for xy in pad_centers(member(path), path, unit):
            centers[xy] = centers.get(xy, 0) | flag
            require(len(centers) <= MAX_CENTERS, "too many distinct pad centers")
    require(any(mask & (TOP | BOTTOM) for mask in centers.values()), "no positive outer copper pads")
    return unit, points, centers


def zip64_sizes(extra):
    """Read the uncompressed and compressed sizes from a ZIP64 local header."""
    pos = 0
    while pos + 4 <= len(extra):
        tag, length = struct.unpack_from("<HH", extra, pos)
        pos += 4
        require(pos + length <= len(extra), "ZIP: truncated extra field")
        if tag == 1:
            require(length >= 16, "ZIP: truncated ZIP64 sizes")
            return struct.unpack_from("<QQ", extra, pos)
        pos += length
    return None


def read_member(data, info, boundary):
    """Validate a required member up to the next local header or directory."""
    start = info.header_offset
    flags, method, crc, packed, size, name_len, extra_len = LOCAL_HEADER.unpack_from(data, start)
    name_start = start + LOCAL_HEADER.size
    name_end = name_start + name_len
    payload = name_end + extra_len
    end = payload + info.compress_size
    encoding = "utf-8" if flags & 0x800 else "cp437"
    require(flags == info.flag_bits and method == info.compress_type and end <= boundary
            and data[name_start:name_end].decode(encoding) == info.orig_filename,
            f"ZIP: inconsistent local header for {info.filename}")

    sizes = zip64_sizes(data[name_end:payload])
    if sizes is not None:
        # Python 3.10 writes the sizes (zeros when streaming) in both fields.
        require(size == packed == ZIP64_SENTINEL or (size, packed) == sizes,
                f"ZIP: inconsistent ZIP64 header for {info.filename}")
        size, packed = sizes
    expected = (info.CRC, info.compress_size, info.file_size)
    if flags & DATA_DESCRIPTOR:
        # Streaming writers may leave placeholders in the local header.
        descriptor = struct.pack("<IQQ" if sizes is not None else "<III", *expected)
        if boundary - end == len(descriptor) + 4:
            descriptor = b"PK\x07\x08" + descriptor
        require(boundary - end == len(descriptor) and data[end:boundary] == descriptor
                and all(v in (0, actual) for v, actual in zip((crc, packed, size), expected)),
                f"ZIP: invalid data descriptor for {info.filename}")
    else:
        require(end == boundary and (crc, packed, size) == expected,
                f"ZIP: inconsistent size or CRC for {info.filename}")

    # ZipExtFile clips output at file_size, so even a valid CRC for that
    # prefix cannot tell us whether a complete cadnet row was hidden.
    if method == zipfile.ZIP_STORED:
        raw = data[payload:end]
    else:
        stream = zlib.decompressobj(-zlib.MAX_WBITS)
        raw = stream.decompress(memoryview(data)[payload:end], info.file_size + 1)
        require(stream.eof and not stream.unconsumed_tail and not stream.unused_data,
                f"ZIP: invalid DEFLATE stream for {info.filename}")
    require(len(raw) == info.file_size and zlib.crc32(raw) == info.CRC,
            f"ZIP: wrong size or CRC for {info.filename}")
    return raw


def read_odb(data):
    # Bound allocation even before ZipFile builds a ZipInfo per directory entry.
    require(len(data) <= ZIP_MAX and data.count(b"PK\x01\x02") <= MAX_FILES,
            "ZIP exceeds size or member count limit")
    with zipfile.ZipFile(BytesIO(data)) as archive:
        index = {}
        total = 0
        require(len(archive.infolist()) <= MAX_FILES, "ZIP: too many members")
        # Walk backwards in physical order. Even an unused entry can mark
        # the end of a required member, so check every local header offset.
        boundary = archive.start_dir
        for info in sorted(archive.infolist(), key=lambda i: i.header_offset, reverse=True):
            require(0 <= info.header_offset <= boundary - LOCAL_HEADER.size - info.compress_size
                    and boundary <= len(data) and data.startswith(b"PK\x03\x04", info.header_offset),
                    "ZIP: invalid local header offset or size")
            name = info.orig_filename
            require(name == info.filename and "\\" not in name and ":" not in name
                    and all(ord(c) >= 32 for c in name)
                    and all(part not in {"", ".", ".."} for part in name.rstrip("/").split("/")),
                    "ZIP: unsafe member name")
            require(info.compress_type in {zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED}
                    and not info.flag_bits & ENCRYPTED_OR_PATCHED,
                    "ZIP: unsupported compression or encryption")
            if info.compress_type == zipfile.ZIP_STORED:
                require(info.compress_size == info.file_size, "ZIP: unequal stored sizes")
            total += info.file_size
            require(total <= ZIP_MAX and info.file_size <= MEMBER_MAX
                    and info.file_size <= 250 * max(1, info.compress_size),
                    "ZIP: expanded size or compression ratio exceeds limit")
            if not info.is_dir():
                key = name.casefold()
                require(key not in index, "ZIP: duplicate file name")
                index[key] = info, boundary
            boundary = info.header_offset

        matrix = exactly_one([k for k in index if k == "matrix/matrix"
                              or k.endswith("/matrix/matrix")], "ZIP job matrix")
        root = matrix.removesuffix("matrix/matrix")

        def member(path):
            require(root + path in index, f"ZIP: missing {path}")
            info, boundary = index[root + path]
            require(not stat.S_ISLNK(info.external_attr >> 16), f"ZIP: symlink at {path}")
            limit = MEMBER_MAX if path.endswith(("/features", "/netlist")) else 256 * 1024
            require(info.file_size <= limit, f"ZIP: oversized {path}")
            raw = read_member(data, info, boundary)
            require(b"\x00" not in raw, f"ZIP: invalid {path}")
            return raw.decode("utf-8-sig")

        return read_job(member)


class ComparisonLimit(InputError):
    """The bounded search cannot finish checking nearby targets."""


class CenterIndex:
    """Check XY presence, allowing coincident pins and overlapping layer flashes."""

    def __init__(self, centers, tolerance):
        self.centers = centers
        self.tolerance = tolerance
        self.cells = defaultdict(list)
        self.checks = 0
        if tolerance:
            for x, y in sorted(centers):
                self.cells[x // tolerance, y // tolerance].append((x, y))

    def count_checks(self, count):
        self.checks += count
        if self.checks > MAX_CHECKS:
            raise ComparisonLimit("too many nearby pad candidates")

    def find(self, x, y, allowed):
        if self.centers.get((x, y), 0) & allowed:
            return x, y
        t = self.tolerance
        if not t:
            return None
        i, j = x // t, y // t
        best = None
        for a in (i - 1, i, i + 1):
            for b in (j - 1, j, j + 1):
                bucket = self.cells.get((a, b), ())
                self.count_checks(len(bucket))
                for px, py in bucket:
                    d = max(abs(x - px), abs(y - py))
                    if d <= t and self.centers[px, py] & allowed:
                        candidate = (d, (px, py))
                        if best is None or candidate < best:
                            best = candidate
        return best[1] if best else None

    def assign(self, start, choices, owners):
        """Find an augmenting path without recursion, reassigning earlier hits as needed."""
        queue = [start]
        previous = {start: None}
        for site in queue:
            self.count_checks(len(choices[site]))
            for target in choices[site]:
                other = owners.get(target)
                if other is None:
                    while True:
                        owners[target] = site
                        if site == start:
                            return
                        site, target = previous[site]
                if other not in previous:
                    previous[other] = (site, target)
                    queue.append(other)

    def distinct_hits(self, hits):
        # Most sites have one hit. Reserve those targets first. Coincident
        # rows on different sides may have several choices for their one vote.
        fixed = {next(iter(group)) for group in hits.values() if len(group) == 1}
        choices = {site: sorted(group - fixed) for site, group in hits.items() if len(group) > 1}
        owners = {}
        for site in sorted(choices):
            self.assign(site, choices, owners)
        return len(fixed) + len(owners)

    def compare(self, points, offset):
        dx, dy = offset
        missing = []
        hits = defaultdict(set)
        drill_only = 0
        for p in points:
            x, y = p.xy
            xy = self.find(x + dx, y + dy, p.allowed)
            if xy is None:
                missing.append(p)
            else:
                hits[p.xy].add(xy)
                if not self.centers[xy] & SIDES[p.side]:
                    drill_only += 1
        return len(points) - len(missing), self.distinct_hits(hits), drill_only, missing


def candidate_offsets(sites, centers, t):
    """Propose exact and binned translations within a bounded pair budget per pass."""
    count = min(len(sites), MAX_SAMPLES, MAX_PAIRS // len(centers))
    if count < 3:
        return
    ordered = sorted(sites)
    targets = sorted(centers.items())
    sample = [ordered[i * (len(ordered) - 1) // (count - 1)] for i in range(count)]
    # Count exact vectors independently. A nearby pad in the same bin can
    # otherwise displace an exact vote. Use all sites when the budget permits.
    sources = ordered if len(sites) * len(centers) <= MAX_PAIRS else sample
    exact = Counter((px - x, py - y) for x, y in sources for (px, py), mask in targets
                    if mask & sites[x, y])
    for delta, support in exact.items():
        if any(delta) and support * 4 >= len(sources) * 3:
            yield delta
    if not t:
        return
    del exact

    # Two bin origins per axis keep a +/- t cluster together in at least one
    # pass, even at a boundary. Each sampled site votes once per bin.
    width = 4 * t + 1
    phases = (0, 2 * t)
    for sx in phases:
        for sy in phases:
            votes = defaultdict(list)
            for x, y in sample:
                local = {}
                for (px, py), mask in targets:
                    if mask & sites[x, y]:
                        dx, dy = px - x, py - y
                        key = ((dx + sx) // width, (dy + sy) // width)
                        local.setdefault(key, (dx, dy))
                for key, delta in local.items():
                    votes[key].append(delta)
            for group in votes.values():
                if len(group) * 4 >= count * 3:
                    xs, ys = zip(*group)
                    dx, dy = (min(xs) + max(xs)) // 2, (min(ys) + max(ys)) // 2
                    if dx or dy:
                        yield dx, dy


def infer_offset(points, sites, index, raw_matches, raw_sites):
    """Only name a shift after checking all points and distinct locations."""
    if len(sites) < 3:
        return None
    # For a complete one-to-one translation the centroid shift is forced.
    # Verify it directly so large regular arrays need no candidate search.
    if len(sites) == len(index.centers):
        shift = tuple((sum(p[i] for p in index.centers) - sum(p[i] for p in sites))
                      // len(sites) for i in (0, 1))
        if any(shift):
            matched, support, _, _ = index.compare(points, shift)
            if matched == len(points) and support == len(sites):
                return matched, support, shift

    candidates = set()
    for xy in candidate_offsets(sites, index.centers, index.tolerance):
        candidates.add(xy)
        if len(candidates) > MAX_CANDIDATES:
            return None
    winners = []
    best = 0
    for offset in sorted(candidates):
        matched, support, _, _ = index.compare(points, offset)
        if (support < 3 or support * 10 < 9 * len(sites) or matched * 10 < 9 * len(points)
                or support <= raw_sites or matched <= raw_matches):
            continue
        if support > best:
            best = support
            winners.clear()
        if support == best:
            winners.append((matched, offset))
    if not winners:
        return None
    # Different vectors with equal site support may indicate a repeated pattern.
    for axis in (0, 1):
        coords = [xy[axis] for _, xy in winners]
        if max(coords) - min(coords) > 2 * index.tolerance:
            return None
    matched, offset = max(winners)
    return matched, best, offset


def millimeters(xy):
    return [v / MM for v in xy]


def audit(data, tolerance):
    unit, points, centers = read_odb(data)
    sites = {}
    for point in points:
        sites[point.xy] = sites.get(point.xy, 0) | point.allowed
    index = CenterIndex(centers, tolerance)
    matched, support, drill_only, missing = index.compare(points, (0, 0))
    if not missing:
        status, after, after_support, offset = "match", matched, support, (0, 0)
    else:
        try:
            shift = infer_offset(points, sites, index, matched, support)
        except ComparisonLimit:
            # The raw comparison is complete, but a competing shift may remain.
            shift = None
        if shift is None:
            status, after, after_support, offset = "difference", None, None, None
        else:
            status = "offset"
            after, after_support, offset = shift
    return {
        "status": status,
        "sha256": {"odb": hashlib.sha256(data).hexdigest()},
        "units": unit,
        "tolerance_mm": tolerance / MM,
        "net_points": len(points),
        "distinct_net_locations": len(sites),
        "via_points": sum(p.via for p in points),
        "no_net_points": sum(p.no_net for p in points),
        "copper_centers": sum(bool(mask & (TOP | BOTTOM)) for mask in centers.values()),
        "drill_centers": sum(bool(mask & DRILL) for mask in centers.values()),
        "matched": matched,
        "distinct_matches": support,
        "matched_by_drill_only": drill_only,
        "unmatched": len(missing),
        "offset_mm": millimeters(offset) if offset is not None else None,
        "matched_after_offset": after,
        "distinct_matches_after_offset": after_support,
        "unmatched_after_offset": len(points) - after if after is not None else None,
        "unmatched_examples": [{"cadnet_line": p.line, "xy_mm": millimeters(p.xy), "side": p.side}
                               for p in missing[:3]],
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("odb_zip", type=Path, help="single-board KiCad ODB++ ZIP")
    parser.add_argument("--tolerance-mm", default="0.005",
                        help="maximum difference per axis in mm (0 to 0.05, default 0.005)")
    parser.add_argument("--json", action="store_true", help="write structured results to stdout")
    args = parser.parse_args(argv)
    try:
        tolerance = distance(args.tolerance_mm, "tolerance")
        require(0 <= tolerance <= MM // 20, "tolerance must be between 0 and 0.05 mm")
        result = audit(finite_input(args.odb_zip, ZIP_MAX), tolerance)
    except (ValueError, OSError, OverflowError, zipfile.BadZipFile, NotImplementedError, RuntimeError,
            EOFError, zlib.error) as exc:
        if args.json:
            print(json.dumps({"status": "invalid", "error": str(exc)}))
        else:
            print(f"Cannot check: {exc}", file=sys.stderr)
        return 2

    status = result["status"]
    if args.json:
        print(json.dumps(result, indent=2, allow_nan=False))
    else:
        print(f"{status.upper()}  {result['matched']}/{result['net_points']} net points matched, "
              f"{result['unmatched']} unmatched (tolerance {result['tolerance_mm']:g} mm).")
        if status == "offset":
            x, y = (f"{v:+.9f}".rstrip("0").rstrip(".") for v in result["offset_mm"])
            print(f"  Pad minus net point is ({x}, {y}) mm. "
                  f"After translation {result['matched_after_offset']} matched, "
                  f"{result['unmatched_after_offset']} unmatched.")
        elif status == "difference":
            print("  No single global translation established.")
        for p in result["unmatched_examples"]:
            print(f"  Unmatched cadnet line {p['cadnet_line']} at {p['xy_mm']} mm, side {p['side']}")
    return 0 if status == "match" else 1


if __name__ == "__main__":
    raise SystemExit(main())
