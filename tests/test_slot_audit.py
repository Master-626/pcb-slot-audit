import hashlib
from contextlib import redirect_stdout
from io import BytesIO, StringIO
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from xml.etree import ElementTree as ET
import zipfile

from slot_audit import InputError, Slot, main, match, read_features, read_ipc, read_odb

ROOT = Path(__file__).resolve().parents[1]
IPC_PATH = ROOT / "examples/slot-demo-ipc.xml"
ODB_PATH = ROOT / "examples/slot-demo-odb.zip"
IPC, ODB = IPC_PATH.read_bytes(), ODB_PATH.read_bytes()
PTH = "steps/pcb/layers/drill_plated_f.cu-b.cu/features"
NPTH = "steps/pcb/layers/drill_non-plated_f.cu-b.cu/features"


def rezip(updates=None, *, prefix="", extra=None):
    updates = updates or {}
    buf = BytesIO()
    with zipfile.ZipFile(BytesIO(ODB)) as src, zipfile.ZipFile(buf, "w") as dst:
        for info in src.infolist():
            if info.is_dir():
                continue
            data = updates.get(info.filename, src.read(info))
            if data is not None:
                dst.writestr(prefix + info.filename, data)
        for name, data in (extra or {}).items():
            dst.writestr(name, data)
    return buf.getvalue()


def features(path):
    with zipfile.ZipFile(BytesIO(ODB)) as files:
        return files.read(path)


def change_slot(ipc_bytes, edit):
    root = ET.fromstring(ipc_bytes)
    cavity = root.find(".//{*}SlotCavity")
    edit(cavity)
    return ET.tostring(root, encoding="utf-8")


def result(odb, ipc=IPC, t=0.005):
    return match(read_ipc(ipc), read_odb(odb), t)


def cli(*args):
    return subprocess.run([sys.executable, str(ROOT / "slot_audit.py"), *map(str, args)],
                          check=False, capture_output=True, text=True)


class SlotAuditTests(unittest.TestCase):
    def test_real_exports_both_classes_and_angled_slot(self):
        out = result(ODB)
        self.assertEqual([m["expected"]["plating"] for m in out["matched"]],
                         ["PLATED", "PLATED", "NONPLATED"])
        sl = out["matched"][1]["odb"]
        self.assertAlmostEqual(sl["width_mm"], 0.7)
        self.assertAlmostEqual(abs(sl["b_mm"][1] - sl["a_mm"][1]), 0.6)
        self.assertFalse(out["missing"] or out["unexpected"] or out["ambiguous"])

    def test_dropped_plated_slot_does_not_hide_behind_round_holes(self):
        data = features(PTH).replace(b"F 3", b"F 2").replace(
            b"P 21.0 -17.0 1 P 0 8 330.0 ;0=0\n", b"")
        out = result(rezip({PTH: data}))
        self.assertEqual(len(out["matched"]), 2)
        self.assertEqual([m["source"] for m in out["missing"]], ["IPC SLOT2"])
        self.assertEqual(out["unexpected"], [])

    def test_old_behavior_drops_both_plated_leaves_round_and_npth(self):
        data = features(PTH).replace(b"F 3", b"F 1")
        data = b"".join(l for l in data.splitlines(keepends=True)
                        if not l.startswith((b"P 14.0", b"P 21.0 -17.0")))
        out = result(rezip({PTH: data}))
        self.assertEqual(len(out["matched"]), 1)
        self.assertEqual(len(out["missing"]), 2)
        self.assertEqual(out["unexpected"], [])

    def test_same_slot_count_wrong_plating(self):
        p, n = features(PTH), features(NPTH)
        p = p.replace(b"oval1700.0x600.0", b"oval2200.0x800.0").replace(
            b"P 14.0 -14.0 0 P 0 8 0.0 ;0=0", b"P 27.0 -20.0 0 P 0 8 270.0 ;0=0")
        n = n.replace(b"oval2200.0x800.0", b"oval1700.0x600.0").replace(
            b"P 27.0 -20.0 0 P 0 8 270.0 ;0=1", b"P 14.0 -14.0 0 P 0 8 0.0 ;0=1")
        out = result(rezip({PTH: p, NPTH: n}))
        self.assertEqual(len(out["matched"]), 1)
        self.assertEqual(len(out["missing"]), 2)
        self.assertEqual(len(out["unexpected"]), 2)

    def test_wrong_orientation_same_center_size_count(self):
        out = result(rezip({PTH: features(PTH).replace(b"330.0", b"30.0")}))
        self.assertEqual(len(out["missing"]), 1)
        self.assertEqual(len(out["unexpected"]), 1)

    def test_duplicate_is_ambiguous_not_silently_consumed(self):
        p = features(PTH).replace(b"F 3", b"F 4") + b"P 14.0 -14.0 0 P 0 8 0.0 ;0=0\n"
        out = result(rezip({PTH: p}))
        self.assertEqual(out["ambiguous"][0]["candidate_count"], 2)
        self.assertEqual(len(out["matched"]), 2)

    def test_line_alternative_and_reversed_endpoints(self):
        p = features(PTH).replace(b"$0 oval1700.0x600.0", b"$0 r600.0").replace(
            b"P 14.0 -14.0 0 P 0 8 0.0", b"L 14.55 -14.0 13.45 -14.0 0 P 0")
        self.assertEqual(len(result(rezip({PTH: p}))["matched"]), 3)

    def test_inches_thousandths_for_line_tool(self):
        text = "UNITS=INCH\nF 1\n$0 r20.0\nL 1 2 1.1 2 0 P 0\n"
        only = read_features(text, "inches", "INCH", "PLATED")[0]
        self.assertAlmostEqual(only.width_mm, 0.508)
        self.assertAlmostEqual(only.a_mm[0], 25.4)
        self.assertAlmostEqual(only.b_mm[0], 27.94)

    def test_odb_job_prefix_and_case_insensitive_members(self):
        self.assertEqual(len(result(rezip(prefix="Fab-Job/"))["matched"]), 3)

    def test_odb_mixed_units_rejected(self):
        with self.assertRaisesRegex(InputError, "units disagree"):
            result(rezip({PTH: features(PTH).replace(b"UNITS=MM", b"UNITS=INCH")}))

    def test_stale_feature_count_rejected(self):
        with self.assertRaisesRegex(InputError, "feature count"):
            result(rezip({PTH: features(PTH).replace(b"F 3", b"F 10")}))

    def test_declared_drill_layer_missing_file_is_invalid(self):
        with self.assertRaisesRegex(InputError, "missing"):
            result(rezip({PTH: None}))

    def test_undeclared_drill_layer_with_payload_is_invalid(self):
        with zipfile.ZipFile(BytesIO(ODB)) as arc:
            matrix = arc.read("matrix/matrix")
        before, _, _ = matrix.rpartition(b"\nLAYER {\n")
        self.assertIn(b"DRILL_NON-PLATED", before)
        with self.assertRaisesRegex(InputError, "unlisted"):
            result(rezip({"matrix/matrix": before}))

    def test_extra_through_drill_row_is_never_silently_ignored(self):
        matrix = features("matrix/matrix").rstrip()
        for drill, start, end in (("DRILL", "F.CU", "B.CU"),
                                   ("drill", "F.CU", "b.cu"),
                                   ("Drill", "b.cu", "f.cu")):
            with self.subTest(drill=drill, start=start, end=end):
                layer = (f"\nLAYER {{\n NAME=Extra-Drill\n TYPE={drill}\n"
                         f" START_NAME={start}\n END_NAME={end}\n}}\n").encode()
                with tempfile.TemporaryDirectory() as temp:
                    odb = Path(temp) / "extra.zip"
                    odb.write_bytes(rezip({"matrix/matrix": matrix + layer}))
                    run = cli(IPC_PATH, odb, "--json")
                self.assertEqual(run.returncode, 2, run.stderr)
                self.assertIn("unrecognized through-drill layer EXTRA-DRILL",
                              json.loads(run.stdout)["error"])

    def test_other_drill_spans_are_out_of_scope(self):
        matrix = features("matrix/matrix").rstrip()
        layer = b"\nLAYER {\n NAME=Blind\n TYPE=DRILL\n START_NAME=F.CU\n END_NAME=IN1.CU\n}\n"
        self.assertEqual(len(result(rezip({"matrix/matrix": matrix + layer}))["matched"]), 3)

    def test_incomplete_odb_zip_returns_invalid_json(self):
        with tempfile.TemporaryDirectory() as temp:
            odb = Path(temp) / "incomplete.zip"
            odb.write_bytes(ODB[:len(ODB) // 2])
            run = cli(IPC_PATH, odb, "--json")
        self.assertEqual(run.returncode, 2, run.stderr)
        self.assertEqual(json.loads(run.stdout)["status"], "invalid")
        self.assertNotIn("Traceback", run.stderr)

    def test_zip64_header_offset_outside_archive_is_invalid(self):
        name = "matrix/matrix"
        info = zipfile.ZipInfo(name)
        info.extra = struct.pack("<HHQ", 1, 8, 1 << 63)
        data = bytearray(rezip({name: None}, extra={info: features(name)}))
        # Set the offset just before the central directory name to the ZIP64 sentinel.
        struct.pack_into("<I", data, data.rindex(name.encode()) - 4, 0xffffffff)

        with tempfile.TemporaryDirectory() as temp:
            odb = Path(temp) / "bad-offset.zip"
            odb.write_bytes(data)
            run = cli(IPC_PATH, odb, "--json")
        self.assertEqual(run.returncode, 2, run.stderr)
        self.assertNotIn("Traceback", run.stderr)
        report = json.loads(run.stdout)
        self.assertEqual(report["status"], "invalid")
        self.assertTrue(report["error"])

    @unittest.skipIf(zipfile.lzma is None, "LZMA module is unavailable")
    def test_decompression_failure_keeps_input_error_contract(self):
        stdout = StringIO()
        with patch.object(zipfile.ZipExtFile, "read",
                          side_effect=zipfile.lzma.LZMAError("could not decode member")):
            with redirect_stdout(stdout):
                code = main([str(IPC_PATH), str(ODB_PATH), "--json"])
        self.assertEqual(code, 2)
        self.assertEqual(json.loads(stdout.getvalue())["status"], "invalid")

    def test_illegal_zip_path_not_extracted(self):
        with self.assertRaisesRegex(InputError, "unsafe"):
            result(rezip(extra={"../foreign": b"x"}))

    def test_case_duplicate_zip_member_invalid(self):
        with self.assertRaisesRegex(InputError, "duplicate"):
            result(rezip(extra={PTH.upper(): features(PTH)}))

    def test_unknown_features_not_silently_ignored(self):
        with self.assertRaisesRegex(InputError, "unsupported drill feature"):
            result(rezip({PTH: features(PTH).replace(b"P 21.0 -17.0", b"A 21.0 -17.0")}))

    def test_ipc_unsafe_xml(self):
        with self.assertRaisesRegex(InputError, "DTD"):
            read_ipc(b'<!DOCTYPE x [ <!ENTITY value "text"> ]><x/>')

    def test_ipc_unknown_plating_transform_or_number_rejected(self):
        for field, value, message in (("platingStatus", "VIA", "unknown plating"),
                                      ("transform", "reflect", "slot geometry"),
                                      ("x", "NaN", "finite decimal")):
            with self.subTest(field=field):
                def edit(cavity):
                    if field == "platingStatus":
                        cavity.set(field, value)
                    elif field == "transform":
                        ET.SubElement(cavity, "{http://webstds.ipc.org/2581}Mirror")
                    else:
                        cavity.find("{*}Location").set(field, value)
                with self.assertRaisesRegex(InputError, message):
                    read_ipc(change_slot(IPC, edit))

    def test_two_expected_hits_one_candidate_are_ambiguous(self):
        def slot(x, tag):
            return Slot("PLATED", (x, 1.0), (x + 1, 1.0), 0.5, tag)
        out = match([slot(0, "A"), slot(0.004, "B")], [slot(0.002, "C")], 0.005)
        self.assertEqual(len(out["ambiguous"]), 2)
        self.assertFalse(out["matched"])

    def test_json_cli_hashes_and_ok(self):
        run = cli(IPC_PATH, ODB_PATH, "--json")
        self.assertEqual(run.returncode, 0, run.stderr)
        out = json.loads(run.stdout)
        self.assertEqual(out["status"], "match")
        self.assertEqual(out["sha256"]["odb"], hashlib.sha256(ODB).hexdigest())

    def test_cli_exit_codes(self):
        p = features(PTH).replace(b"330.0", b"30.0")
        with tempfile.TemporaryDirectory() as temp:
            target = Path(temp) / "odb.zip"
            target.write_bytes(rezip({PTH: p}))
            run = cli(IPC_PATH, target)
            self.assertEqual(run.returncode, 1)
            self.assertIn("missing: IPC SLOT2", run.stdout)
            self.assertIn("unexpected:", run.stdout)
            invalid = cli(IPC_PATH, target, "--tolerance-mm", "nan", "--json")
            self.assertEqual(invalid.returncode, 2)
            self.assertEqual(json.loads(invalid.stdout)["status"], "invalid")

    def test_no_slots_is_not_a_pass(self):
        root = ET.fromstring(IPC)
        for node in root.iter():
            for item in list(node):
                if item.tag.endswith("}SlotCavity"):
                    node.remove(item)
        raw = ET.tostring(root, encoding="utf-8")
        self.assertEqual(read_ipc(raw), [])
        p = features(PTH).replace(b"F 3", b"F 1")
        p = b"".join(l for l in p.splitlines(keepends=True)
                     if not l.startswith((b"P 14.0", b"P 21.0 -17.0")))
        n = features(NPTH).replace(b"F 1", b"F 0")
        n = b"".join(l for l in n.splitlines(keepends=True) if not l.startswith(b"P "))
        with tempfile.TemporaryDirectory() as temp:
            ipc, odb = Path(temp) / "ipc.xml", Path(temp) / "odb.zip"
            ipc.write_bytes(raw)
            odb.write_bytes(rezip({PTH: p, NPTH: n}))
            run = cli(ipc, odb)
        self.assertEqual(run.returncode, 2)
        self.assertIn("nothing checked", run.stderr)


if __name__ == "__main__":
    unittest.main()
