"""Real archives stay byte-for-byte intact. All generated jobs are synthetic."""

import hashlib
import json
import stat
import struct
import tempfile
import unittest
import zipfile
import zlib
from contextlib import redirect_stderr, redirect_stdout
from io import BytesIO, StringIO
from pathlib import Path
from unittest.mock import patch

import netlist_audit as audit
from slot_audit import InputError

ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "evidence/kicad-odb-netlist-aux-origin"
SLOTS = ROOT / "evidence/kicad-10.0.4-odb-missing-slots"
ATTACHMENT = EVIDENCE / "kit-dev-coldfire-xilinx_5213-odb.zip"
CADNET = "steps/card/netlists/cadnet/netlist"
TOP = "steps/card/layers/top_layer/features"
BOTTOM = "steps/card/layers/b.cu/features"
DRILL = "steps/card/layers/holes/features"
HEADER = "H optimize n staggered n\n$0 $NONE$\n"
SITES = [(1, -2), (4, 3), (7, -9), (12, -7)]
TOL = audit.MM // 200


def surface(x, y, side="T"):
    return f"0 0 {x} {y} {side} 0.2 0.3 e s\n"


def drilled(x, y, via=False):
    return f"0 0.5 {x} {y} B e c staggered 0 0 0" + (" v" if via else "") + "\n"


def synthetic_job(sites=SITES, *, top=None, bottom=(), drill=(), unit="MM", rows=None):
    """Minimal synthetic KiCad-style text members, solely for unit tests."""
    def features(xys):
        return (f"UNITS={unit}\nF {len(xys)}\n$0 r500.0\n"
                + "".join(f"P {x} {y} 0 P 0 8 0.0 ;0=0\n" for x, y in xys))

    def layer(pos, name, kind, span=""):
        return (f"LAYER {{\nROW={pos}\nNAME={name}\nTYPE={kind}\nCONTEXT=BOARD\n"
                f"POLARITY=POSITIVE\n{span}}}\n")

    return {
        "misc/info": f"ODB_SOURCE=KiCad EDA\nODB_VERSION_MAJOR=8\nUNITS={unit}\n",
        "matrix/matrix": ("STEP {\nNAME=CARD\n}\n" + layer(2, "B.CU", "SIGNAL")
                          + layer(1, "TOP_LAYER", "SIGNAL")
                          + layer(3, "HOLES", "DRILL", "START_NAME=TOP_LAYER\nEND_NAME=B.CU\n")
                          + layer(4, "F.MASK", "SOLDER_MASK")),
        "steps/card/stephdr": f"UNITS={unit}\nX_ORIGIN=0\nY_ORIGIN=0\nX_DATUM=0\nY_DATUM=0\n",
        CADNET: HEADER + ("".join(surface(x, y) for x, y in sites) if rows is None else rows),
        TOP: features(sites if top is None else top),
        BOTTOM: features(bottom),
        DRILL: features(drill),
        "steps/card/layers/f.mask/features": features(sites),
    }


def archive(job, prefix="", compression=zipfile.ZIP_STORED):
    out = BytesIO()
    with zipfile.ZipFile(out, "w", compression=compression) as z:
        for name, payload in job.items():
            z.writestr(prefix + name, payload)
    return out.getvalue()


def headers(data, name=CADNET):
    """Offsets of the local and central headers in a synthetic archive."""
    with zipfile.ZipFile(BytesIO(data)) as z:
        return z.getinfo(name).header_offset, data.index(name.encode(), z.start_dir) - 46


def check(job, tolerance=TOL):
    return audit.audit(archive(job), tolerance)


def cli(data, *options):
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "job.zip"
        path.write_bytes(data)
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            code = audit.main([str(path), *options])
        assert path.read_bytes() == data
        assert list(Path(temp).iterdir()) == [path]
        return code, stdout.getvalue(), stderr.getvalue()


class EvidenceTests(unittest.TestCase):
    def test_upstream_pad_via_and_unnamed_net_counts(self):
        data = ATTACHMENT.read_bytes()
        out = audit.audit(data, 0)
        self.assertEqual(out["sha256"]["odb"], hashlib.sha256(data).hexdigest())
        self.assertEqual(out["status"], "offset")
        self.assertEqual(out["offset_mm"], [65.151, -148.4122])
        self.assertEqual((out["net_points"], out["via_points"], out["no_net_points"]), (1078, 253, 9))
        self.assertEqual((out["copper_centers"], out["drill_centers"]), (1078, 526))
        self.assertEqual((out["matched"], out["unmatched"]), (0, 1078))
        self.assertEqual(out["distinct_matches_after_offset"], 1078)
        self.assertEqual(out["unmatched_examples"][0]["xy_mm"], [94.25, 44.9732])

    def test_real_before_after_both_units_at_zero_tolerance(self):
        for suffix, unit in (("in", "INCH"), ("mm", "MM")):
            for version, n in (("10.0.4", 0), ("10.0.5", 1078)):
                with self.subTest(version=version, unit=unit):
                    data = (EVIDENCE / f"coldfire-{version}-{suffix}.zip").read_bytes()
                    out = audit.audit(data, 0)
                    self.assertEqual(out["units"], unit)
                    self.assertEqual(out["matched"], n)
                    self.assertEqual(out["offset_mm"], [0, 0] if n else [65.151, -148.4122])
                    self.assertEqual(out["matched_after_offset"], 1078)

    def test_slot_controls_have_coincident_pins_and_drill_only_points(self):
        for name in ("old", "fixed", "current"):
            with self.subTest(name=name):
                out = audit.audit((SLOTS / (name + ".zip")).read_bytes(), TOL)
                self.assertEqual(out["status"], "match")
                self.assertEqual(out["matched"], 22)
                self.assertEqual(out["no_net_points"], 22)
                self.assertEqual(out["distinct_matches"], 18)
                self.assertEqual(out["matched_by_drill_only"], 2)


class SyntheticGeometryTests(unittest.TestCase):
    def test_negative_coordinates_and_inclusive_per_axis_tolerance(self):
        job = synthetic_job(top=[(x + 0.005, y - 0.005) for x, y in SITES])
        self.assertEqual(check(job)["status"], "match")
        out = check(job, TOL - 1)
        self.assertEqual(out["matched"], 0)
        self.assertEqual(out["offset_mm"], [0.005, -0.005])

    def test_inch_conversion_and_explicit_unit(self):
        job = synthetic_job(top=[(x - 1, y + 0.5) for x, y in SITES], unit="INCH")
        job[CADNET] = "UNITS=INCH\n" + job[CADNET]
        self.assertEqual(check(job, 0)["offset_mm"], [-25.4, 12.7])

    def test_noise_across_bin_boundaries_and_extra_copper(self):
        top = [(round(x + dx, 3), round(y + dy, 3)) for (x, y), (dx, dy) in zip(SITES, [
            (10.005, -19.995), (9.995, -20.005), (10.005, -20.005), (9.995, -19.995)])]
        out = check(synthetic_job(top=top[::-1] + [(1200, 300)]))
        self.assertEqual(out["offset_mm"], [10, -20])
        self.assertEqual(out["matched_after_offset"], 4)
        self.assertEqual(check(synthetic_job(top=top), 0)["status"], "difference")

    def test_one_outlier_is_counted_after_a_strong_translation(self):
        sites = [(x, x * x) for x in range(10)]
        top = [(x - 50, y + 44) for x, y in sites]
        top[2] = (500, 500)
        out = check(synthetic_job(sites, top=top))
        self.assertEqual(out["offset_mm"], [-50, 44])
        self.assertEqual(out["unmatched_after_offset"], 1)
        top[3] = (501, 500)
        out = check(synthetic_job(sites, top=top))
        self.assertEqual(out["status"], "difference")
        self.assertIsNone(out["offset_mm"])

    def test_overlapping_arrays_can_have_raw_matches(self):
        sites = [(x, 0) for x in range(5)]
        out = check(synthetic_job(sites, top=[(x + 1, 0) for x in range(5)]))
        self.assertEqual(out["matched"], 4)
        self.assertEqual(out["offset_mm"], [1, 0])
        self.assertEqual(out["matched_after_offset"], 5)

    def test_long_regular_array_requires_full_verification(self):
        sites = [(x, 0) for x in range(400)]
        top = [(x + 500, 0) for x, y in sites]
        out = check(synthetic_job(sites, top=top))
        self.assertEqual(out["offset_mm"], [500, 0])
        self.assertEqual(out["distinct_matches_after_offset"], 400)
        # Preserve the centroid while moving half the targets off the row.
        top[:200] = [(x, 1 if x % 2 else -1) for x, y in top[:200]]
        self.assertEqual(check(synthetic_job(sites, top=top))["status"], "difference")

    def test_two_equally_good_shifts_are_unresolved(self):
        top = [(x + sign * 40, y) for x, y in SITES for sign in (1, -1)]
        out = check(synthetic_job(top=top))
        self.assertEqual(out["status"], "difference")
        self.assertIsNone(out["matched_after_offset"])
        self.assertIsNone(out["offset_mm"])

    def test_nearby_pads_do_not_hide_an_exact_tie_in_a_bin(self):
        sites = [(0, 0), (10, 10), (20, 0)]
        top = [(x - 40, y) for x, y in sites] + [(x + 40, y + 0.009) for x, y in sites]
        top += [(39.999, 0.020), (39.999, -0.002)]
        for tolerance in (0, TOL):
            with self.subTest(tolerance=tolerance):
                out = check(synthetic_job(sites, top=top), tolerance)
                self.assertEqual(out["status"], "difference")
                self.assertIsNone(out["offset_mm"])
                self.assertIsNone(out["distinct_matches_after_offset"])

    def test_tied_exact_vectors_with_uneven_sample_support(self):
        sites = [(x, x * x) for x in range(50)]
        # Both shifts hit 45/50, but the 16-site sample includes all five
        # omissions for the second shift and none for the first.
        top = [(x + 100, y) for x, y in sites if x not in {1, 2, 4, 5, 7}]
        top += [(x - 100, y) for x, y in sites if x not in {0, 3, 6, 9, 13}]
        for tolerance in (0, TOL):
            self.assertEqual(check(synthetic_job(sites, top=top), tolerance)["status"], "difference")

    def test_candidate_limit_does_not_select_a_partial_winner(self):
        top = [(x + sign * 40, y) for x, y in SITES for sign in (1, -1)]
        with patch.object(audit, "MAX_CANDIDATES", 1):
            self.assertEqual(check(synthetic_job(top=top))["status"], "difference")

    def test_exhausted_comparisons_do_not_select_the_first_shift(self):
        top = [(x - 40, y) for x, y in SITES]
        top += [(x + 40, y + dy) for (x, y), dy in zip(SITES, [-0.001, 0.001] * 2)]
        with patch.object(audit, "MAX_CHECKS", 0):
            out = check(synthetic_job(top=top))
            self.assertEqual((out["status"], out["matched"]), ("difference", 0))
            self.assertIsNone(out["offset_mm"])
            # Without a complete raw comparison there is no reliable result.
            with self.assertRaises(audit.ComparisonLimit):
                check(synthetic_job(top=[(x + 0.001, y) for x, y in SITES]))

    def test_coincident_sides_share_one_vote_independent_of_row_order(self):
        for dx in (0, 10):
            results = []
            for sides in ("TD", "DT"):
                rows = "".join(surface(0, 0, side) for side in sides)
                rows += surface(0.004, 0) + surface(1, 1)
                job = synthetic_job(rows=rows, top=[(dx, 0), (dx + 1, 1)],
                                    bottom=[(dx - 0.004, 0)])
                out = check(job)
                self.assertEqual((out["net_points"], out["distinct_net_locations"]), (4, 3))
                self.assertEqual((out["matched"], out["distinct_matches"]),
                                 (0, 0) if dx else (4, 3))
                self.assertEqual(out["status"], "offset" if dx else "match")
                self.assertEqual((out["matched_after_offset"], out["distinct_matches_after_offset"]),
                                 (4, 3))
                results.append(out["offset_mm"])
            self.assertEqual(results[0], results[1])

    def test_coincident_hits_can_reassign_an_earlier_vote(self):
        # The three sites choose between {0, 1}, {0, 4}, {0, 4} micrometres.
        # Assigning the first site to 0 would otherwise waste the hit at 1.
        rows = "".join(surface(x, 0, side) for x in (0, 0.003, 0.004) for side in "TD")
        out = check(synthetic_job(rows=rows, top=[(0, 0)], bottom=[(0.001, 0), (0.004, 0)]))
        self.assertEqual((out["matched"], out["distinct_matches"]), (6, 3))

    def test_bin_midpoint_at_tolerance_can_explain_a_miss(self):
        sites = [(1, 1), (5, 1), (1, 5), (5, 5)]
        top = [(1.004, 1), (5.006, 1), (1.006, 5), (5.006, 5), (100, 100)]
        out = check(synthetic_job(sites, top=top))
        self.assertEqual((out["status"], out["matched"], out["matched_after_offset"]),
                         ("offset", 1, 4))
        top[2] = (1.004, 5)  # Neither exact vector alone clears the vote threshold.
        self.assertEqual(check(synthetic_job(sites, top=top))["offset_mm"], [0.005, 0])

    def test_duplicate_coordinates_cannot_establish_a_translation(self):
        sites = SITES[:2] * 30
        out = check(synthetic_job(sites, top=[(x + 2, y) for x, y in sites]))
        self.assertEqual(out["distinct_net_locations"], 2)
        self.assertEqual(out["status"], "difference")

    def test_one_center_cannot_supply_three_votes(self):
        sites = [(0, 0), (0.001, 0), (0.002, 0)]
        out = check(synthetic_job(sites, top=[(10, 10)]))
        self.assertEqual(out["status"], "difference")

    def test_side_filter_ignores_mask_and_wrong_side_copper(self):
        job = synthetic_job(top=[], bottom=SITES, drill=SITES)
        self.assertEqual(check(job)["matched"], 0)
        job[CADNET] = job[CADNET].replace(" T ", " D ")
        self.assertEqual(check(job)["matched"], 4)

    def test_only_drilled_points_can_use_drill_centers(self):
        job = synthetic_job(top=[(33, 44)], drill=SITES,
                            rows=drilled(1, -2, via=True) + drilled(4, 3) + surface(7, -9))
        out = check(job)
        self.assertEqual(out["via_points"], 1)
        self.assertEqual(out["matched_by_drill_only"], 2)
        self.assertEqual(out["unmatched"], 1)
        self.assertEqual(out["status"], "difference")

    def test_surface_contours_tracks_and_negative_pads_do_not_supply_centers(self):
        job = synthetic_job()
        job[TOP] = job[TOP].replace("F 4", "F 6").replace("0 P 0 8", "0 N 0 8", 1)
        job[TOP] += "L 1 -2 4 3 0 P 0\nS P 0\nOB 1 -2 I\nOS 4 3\nOS 1 -2\nOE\nSE\n"
        out = check(job)
        self.assertEqual(out["matched"], 3)
        self.assertEqual(out["unmatched_examples"][0]["xy_mm"], [1, -2])

    def test_custom_pad_surface_enclosing_a_point_has_no_flash_center(self):
        job = synthetic_job(top=SITES[1:])
        job[TOP] = job[TOP].replace("F 3", "F 4")
        job[TOP] += "S P 0\nOB 0 -3 I\nOS 0 -1\nOS 2 -1\nOS 2 -3\nOS 0 -3\nOE\nSE\n"
        out = check(job)
        self.assertEqual((out["status"], out["matched"]), ("difference", 3))
        self.assertEqual(out["unmatched_examples"][0]["xy_mm"], [1, -2])

    def test_job_path_and_case(self):
        data = archive({k.upper(): v for k, v in synthetic_job().items()}, "My-Job/")
        self.assertEqual(audit.audit(data, 0)["status"], "match")


class SyntheticInputTests(unittest.TestCase):
    def assert_invalid(self, data, *options):
        code, stdout, stderr = cli(data, "--json", *options)
        self.assertEqual(code, 2)
        self.assertEqual(stderr, "")
        self.assertEqual(json.loads(stdout)["status"], "invalid")
        self.assertTrue(json.loads(stdout)["error"])

    def test_missing_empty_or_unusable_netlist_never_passes(self):
        job = synthetic_job()
        del job[CADNET]
        self.assert_invalid(archive(job))
        for text in ("", HEADER, HEADER + "P 1 -2 0 P 0 0\n", HEADER + "0 0 1 2 T\n",
                     HEADER + "0 1 1 2 B e\n", "UNITS=INCH\n" + HEADER + surface(1, -2),
                     HEADER + "$0 bad\n" + surface(1, -2),
                     HEADER + "$1 unused\n" + surface(1, -2),
                     HEADER + "9 0 1 -2 T 1 2 e s\n", HEADER + surface(1, -2, "X"),
                     HEADER + surface(1, -2) + "bad line\n", b"\xff\xfe"):
            with self.subTest(text=text):
                job[CADNET] = text
                self.assert_invalid(archive(job))

    def test_corrupt_numbers_are_invalid(self):
        for token in ["-Inf", "NaN", "1e5", "1_1", "14356", "0.0000000001", "0" * 50]:
            with self.subTest(token=token):
                self.assert_invalid(archive(synthetic_job(rows=surface(token, 0))))
                self.assert_invalid(archive(synthetic_job(top=[(1, token)])))

    def test_bad_tolerance_is_invalid(self):
        data = archive(synthetic_job())
        for value in ("nan", "-0.1", "0.050001", "no", "1e9"):
            with self.subTest(value=value):
                self.assert_invalid(data, "--tolerance-mm", value)

    def test_argument_syntax_errors_precede_json_output(self):
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr), self.assertRaises(SystemExit) as exc:
            audit.main(["input.zip", "--json", "--tolerance-mm"])
        self.assertEqual((exc.exception.code, stdout.getvalue()), (2, ""))
        self.assertIn("--tolerance-mm", stderr.getvalue())

    def test_unit_disagreement_and_unsupported_jobs(self):
        for path, a, b in [
            ("misc/info", "UNITS=MM", "UNITS=MILS"),
            ("misc/info", "KiCad EDA", "Unknown"),
            ("steps/card/stephdr", "X_DATUM=0", "X_DATUM=1"),
            ("steps/card/stephdr", "UNITS=MM", "UNITS=INCH"),
            ("matrix/matrix", "ROW=1", "ROW=2"),
            ("matrix/matrix", "NAME=TOP_LAYER", "NAME=b.cu"),
            ("matrix/matrix", "START_NAME=TOP_LAYER", "START_NAME=inner1"),
            ("matrix/matrix", "POLARITY=POSITIVE", "POLARITY=NEGATIVE"),
            ("matrix/matrix", "STEP {", "STEP {\nNAME=OTHER\n}\nSTEP {"),
            (DRILL, "UNITS=MM", "UNITS=INCH"),
            (TOP, "UNITS=MM", "UNITS=MM\nUNITS=MM"),
        ]:
            with self.subTest(path=path, replacement=b):
                job = synthetic_job()
                job[path] = job[path].replace(a, b, 1)
                self.assert_invalid(archive(job))

    def test_mixed_copper_cannot_promote_an_inner_layer(self):
        for kind in ("MIXED", "mixed"):
            job = synthetic_job()
            job["matrix/matrix"] += (f"LAYER {{\nROW=5\nNAME=OUTER\nTYPE={kind}\n"
                                     "CONTEXT=BOARD\nPOLARITY=POSITIVE\n}\n")
            self.assert_invalid(archive(job))

    def test_layer_case_does_not_bypass_drill_span_or_copper_checks(self):
        job = synthetic_job(drill=SITES)
        matrix = job["matrix/matrix"].replace("SIGNAL", "signal").replace("DRILL", "drill")
        job["matrix/matrix"] = matrix
        self.assertEqual(check(job)["drill_centers"], 4)
        job["matrix/matrix"] = matrix.replace("START_NAME=TOP_LAYER", "START_NAME=INNER")
        self.assert_invalid(archive(job))

    def test_broken_features_and_counts(self):
        for a, b in [("F 4", "F 1"), ("P 1 -2", "P 1"), ("P 1 -2", "Z 1 -2"),
                     ("$0 r500.0", "$1 r500.0"), ("8 0.0", "2 0.0"), ("8 0.0", "8 nan"),
                     ("0 P 0", "0 X 0"), ("P 1 -2 0 P 0 8 0.0", "S P 0")]:
            with self.subTest(replacement=b):
                job = synthetic_job()
                job[TOP] = job[TOP].replace(a, b, 1)
                self.assert_invalid(archive(job))

    def test_missing_matrix_or_referenced_layers(self):
        for member in ("matrix/matrix", "misc/info", TOP, BOTTOM, DRILL):
            with self.subTest(member=member):
                job = synthetic_job()
                del job[member]
                self.assert_invalid(archive(job))
        self.assert_invalid(archive(synthetic_job(top=[], drill=SITES)))

    def test_unsafe_duplicate_and_ambiguous_zip_members(self):
        for key in ("../other", "/absolute", "A:/file", "invalid//file",
                    TOP.upper(), "another/matrix/matrix"):
            with self.subTest(key=key):
                self.assert_invalid(archive({**synthetic_job(), key: "unused"}))
        # Windows ZipInfo normalizes backslashes when writing. Inject the
        # synthetic bad name directly into both headers on every platform.
        data = archive({**synthetic_job(), "a!file": "unused"})
        self.assert_invalid(data.replace(b"a!file", b"a\\file"))

    def test_bad_zip_truncation_crc_and_unsupported_compression(self):
        data = archive(synthetic_job())
        self.assert_invalid(b"not a ZIP")
        self.assert_invalid(data[:-50])
        self.assert_invalid(data.replace(b"optimize n", b"optimize y"))
        if zipfile.bz2:
            self.assert_invalid(archive(synthetic_job(), compression=zipfile.ZIP_BZIP2))

    def test_short_size_and_prefix_crc_cannot_hide_last_point(self):
        rows = "".join(surface(x, y) for x, y in SITES[:-1])
        prefix = (HEADER + rows).encode()
        job = synthetic_job(rows=rows + surface(47, -20))
        for method in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            data = archive(job, compression=method)
            code, stdout, stderr = cli(data, "--json")
            self.assertEqual((code, json.loads(stdout)["matched"], stderr), (1, 3, ""))
            local, central = headers(data)
            damaged = bytearray(data)
            for pos in (central + 16, local + 14):
                # First change the directory alone, then make both headers agree.
                struct.pack_into("<I", damaged, pos, zlib.crc32(prefix))
                struct.pack_into("<I", damaged, pos + 8, len(prefix))
                with self.subTest(method=method, pos=pos):
                    self.assert_invalid(damaged)
            if method == zipfile.ZIP_STORED:
                # Changing the compressed length too leaves a gap before the next header.
                for pos in (central + 20, local + 18):
                    struct.pack_into("<I", damaged, pos, len(prefix))
                self.assert_invalid(damaged)

    def test_deflate_requires_one_complete_stream_and_matching_crc(self):
        job = synthetic_job()
        raw = job[CADNET].encode()
        compressor = zlib.compressobj(wbits=-15)
        packed = compressor.compress(raw) + compressor.flush()
        for payload, crc in ((packed[:-1], zlib.crc32(raw)), (packed + b"x", zlib.crc32(raw)),
                             (packed, zlib.crc32(raw) ^ 1)):
            data = bytearray(archive({**job, CADNET: payload}))
            local, central = headers(data)
            for pos in (local + 8, central + 10):
                struct.pack_into("<H", data, pos, zipfile.ZIP_DEFLATED)
                struct.pack_into("<III", data, pos + 6, crc, len(payload), len(raw))
            self.assert_invalid(data)

    def test_mismatched_local_header_fields_are_invalid(self):
        data = archive(synthetic_job())
        local, _ = headers(data)
        for field in (6, 8, 14, 18, 22, 30):
            damaged = bytearray(data)
            damaged[local + field] ^= 1
            self.assert_invalid(damaged)

    def test_zip64_header_offset_outside_archive_is_invalid(self):
        out = BytesIO()
        with zipfile.ZipFile(out, "w") as z:
            for name, payload in synthetic_job().items():
                info = zipfile.ZipInfo(name)
                if name == "matrix/matrix":
                    info.extra = struct.pack("<HHQ", 1, 8, 1 << 63)
                z.writestr(info, payload)
        data = bytearray(out.getvalue())
        _, central = headers(data, "matrix/matrix")
        struct.pack_into("<I", data, central + 42, 0xffffffff)
        with patch.object(audit, "read_member", side_effect=AssertionError("read too soon")):
            self.assert_invalid(data)

    def test_unused_entry_must_point_to_a_real_member_boundary(self):
        data = bytearray(archive({**synthetic_job(), "extra": "unused"}))
        local, _ = headers(data, "extra")
        data[local] ^= 1
        self.assert_invalid(data)

    def test_zip64_local_sizes_and_streamed_data_descriptors(self):
        class StreamingBuffer(BytesIO):
            def seek(self, *args):
                raise OSError("non-seekable writer")

        for buffer in (BytesIO, StreamingBuffer):
            for force in (False, True):
                with self.subTest(buffer=buffer, force=force):
                    out = buffer()
                    with zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as z:
                        for name, payload in synthetic_job().items():
                            with z.open(name, "w", force_zip64=force) as f:
                                f.write(payload.encode())
                    data = bytearray(out.getvalue())
                    self.assertEqual(audit.audit(data, TOL)["status"], "match")
                    if buffer is StreamingBuffer:
                        data[data.index(b"PK\x07\x08") + 4] ^= 1
                        self.assert_invalid(data)

    def test_required_members_marked_as_symlinks_are_invalid(self):
        for name in ("matrix/matrix", "misc/info", CADNET, TOP, BOTTOM, DRILL, "steps/card/stephdr"):
            with self.subTest(name=name):
                data = bytearray(archive(synthetic_job()))
                _, central = headers(data, name)
                struct.pack_into("<I", data, central + 38, (stat.S_IFLNK | 0o777) << 16)
                self.assert_invalid(data)

    def test_reject_limits_before_reading_payloads(self):
        data = archive(synthetic_job())
        packed = archive({**synthetic_job(), "extra": b"0" * 500_000},
                         compression=zipfile.ZIP_DEFLATED)
        with patch.object(audit, "read_member", side_effect=AssertionError("read too soon")):
            self.assert_invalid(packed)
            with patch.object(audit, "MAX_FILES", 2):
                self.assert_invalid(data)
            with patch.object(audit, "MEMBER_MAX", 100):
                self.assert_invalid(data)
            with patch.object(audit, "ZIP_MAX", 100):
                self.assert_invalid(data)

    def test_directory_signature_preflight_runs_before_zipinfo_allocation(self):
        data = archive({**synthetic_job(), "extra": b"PK\x01\x02" * audit.MAX_FILES})
        with patch.object(zipfile, "ZipFile", side_effect=AssertionError("opened too soon")):
            self.assert_invalid(data)

    def test_total_expansion_limit(self):
        # Many compressible members below both individual limits.
        job = synthetic_job()
        for i in range(8):
            job[f"other/{i}"] = bytes(range(256)) * 100
        data = archive(job, compression=zipfile.ZIP_DEFLATED)
        self.assertLess(len(data), 50_000)
        with (patch.object(audit, "ZIP_MAX", 50_000),
              self.assertRaisesRegex(InputError, "expanded size")):
            audit.audit(data, TOL)

    def test_work_limits(self):
        for name in ("MAX_POINTS", "MAX_CENTERS"):
            with self.subTest(name=name), patch.object(audit, name, 3):
                self.assert_invalid(archive(synthetic_job()))

    def test_cli_read_only_text_and_json(self):
        aligned = archive(synthetic_job())
        shifted = archive(synthetic_job(top=[(x + 9, y - 3) for x, y in SITES]))
        partial = archive(synthetic_job(top=SITES[1:]))
        with patch.object(zipfile.ZipFile, "extract", side_effect=AssertionError), \
                patch.object(zipfile.ZipFile, "extractall", side_effect=AssertionError):
            for data, code, status in [(aligned, 0, "match"), (shifted, 1, "offset"),
                                       (partial, 1, "difference")]:
                actual, stdout, stderr = cli(data, "--json")
                self.assertEqual((actual, json.loads(stdout)["status"], stderr), (code, status, ""))
                actual, stdout, stderr = cli(data)
                self.assertEqual((actual, stderr), (code, ""))
                self.assertIn(status.upper(), stdout)
            self.assertIn("(+9, -3) mm", cli(shifted)[1])
            code, stdout, stderr = cli(b"")
            self.assertEqual((code, stdout), (2, ""))
            self.assertIn("Cannot check", stderr)


if __name__ == "__main__":
    unittest.main()
