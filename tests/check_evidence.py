"""Run both CLIs on real exports and compare their output with saved reports."""

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SLOTS = ROOT / "evidence/kicad-10.0.4-odb-missing-slots"
NETS = ROOT / "evidence/kicad-odb-netlist-aux-origin"


def verify(script, inputs, saved, expected_exit, **expected):
    proc = subprocess.run([sys.executable, ROOT / script, *inputs, "--json"],
                          check=False, text=True, capture_output=True)
    label = f"{script} {inputs[-1].name}"
    if proc.returncode != expected_exit:
        sys.exit(f"{label} expected exit {expected_exit}, got {proc.returncode}\n"
                 f"{proc.stdout}\n{proc.stderr}")
    result = json.loads(proc.stdout)
    for key, value in expected.items():
        if result[key] != value:
            sys.exit(f"{label} expected {key}={value}, got {result[key]}")
    if result != json.loads(saved.read_text(encoding="utf-8")):
        sys.exit(f"{label} differs from {saved.name}\n{proc.stdout}")
    print(f"{label} exit={proc.returncode} {expected} OK")


def main():
    for name in ("old", "fixed", "current"):
        xml, odb = SLOTS / f"{name}.xml", SLOTS / f"{name}.zip"
        old = name == "old"
        verify("slot_audit.py", [xml, odb], SLOTS / f"{name}-result.json",
               1 if old else 0, ipc_slots=4, odb_slots=0 if old else 4)
        verify("netlist_audit.py", [odb], NETS / f"control-{name}-result.json", 0,
               status="match", net_points=22, matched=22, unmatched=0, offset_mm=[0, 0])

    cases = [("kit-dev-coldfire-xilinx_5213-odb", "MM", True)]
    for suffix, unit in (("mm", "MM"), ("in", "INCH")):
        cases.append((f"coldfire-10.0.4-{suffix}", unit, True))
        cases.append((f"coldfire-10.0.5-{suffix}", unit, False))
    for name, unit, shifted in cases:
        verify("netlist_audit.py", [NETS / f"{name}.zip"], NETS / f"{name}-result.json",
               1 if shifted else 0, status="offset" if shifted else "match", units=unit,
               net_points=1078, matched=0 if shifted else 1078, unmatched=1078 if shifted else 0,
               offset_mm=[65.151, -148.4122] if shifted else [0, 0], matched_after_offset=1078)


if __name__ == "__main__":
    main()
