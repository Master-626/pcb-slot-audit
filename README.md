# pcb-slot-audit

**Catch missing plated slots between IPC-2581C and ODB++ before sending PCB fab files out.**

[![CI](https://github.com/Master-626/pcb-slot-audit/actions/workflows/ci.yml/badge.svg)](https://github.com/Master-626/pcb-slot-audit/actions/workflows/ci.yml)

`slot_audit.py` cross-checks the through-board drill **slots** in a KiCad ODB++ ZIP against a separate IPC-2581C XML export of the same board. It reads both files offline, never extracts or rewrites the ZIP, and needs only Python 3.10+ (standard library, no packages, no network).

A copper or mask opening is not a drill feature. In [KiCad #24677](https://gitlab.com/kicad/code/kicad/-/work_items/24677), the ODB++ export could keep the copper and mask of a plated slot but drop the slot itself. [KiCad 10.0.5 fixed that exporter bug](https://www.kicad.org/blog/2026/07/KiCad-10.0.5-Release/). This tool is a second check on the archive you are about to hand off; it does not replace updating KiCad or your fabricator's review.

## Demo

![pcb-slot-audit demo](docs/demo.gif)

*30-second visual reconstruction from the saved evidence in this repository, not a live screen recording.*

## Real reproduction: KiCad #24677

The folder [`evidence/kicad-10.0.4-odb-missing-slots/`](evidence/kicad-10.0.4-odb-missing-slots/) holds unmodified exports of one USB-C test board (KiCad library footprint `USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal`, 4 plated slots) made with three real KiCad CLI releases on Linux. Files are named `old` = 10.0.4, `fixed` = 10.0.5, `current` = 10.0.8.

| KiCad CLI | IPC-2581C slots | ODB++ slots | Result | Exit |
| --- | ---: | ---: | --- | ---: |
| 10.0.4 | 4 | 0 | 4 plated slots missing from ODB++ | 1 |
| 10.0.5 | 4 | 4 | match | 0 |
| 10.0.8 | 4 | 4 | match | 0 |

Reproduce it from the repository root:

```sh
cd evidence/kicad-10.0.4-odb-missing-slots
sha256sum -c SHA256SUMS          # all 16 files verify
cd ../..

python slot_audit.py evidence/kicad-10.0.4-odb-missing-slots/old.xml     evidence/kicad-10.0.4-odb-missing-slots/old.zip     --json; echo "exit $?"   # 4 missing, exit 1
python slot_audit.py evidence/kicad-10.0.4-odb-missing-slots/fixed.xml   evidence/kicad-10.0.4-odb-missing-slots/fixed.zip   --json; echo "exit $?"   # match, exit 0
python slot_audit.py evidence/kicad-10.0.4-odb-missing-slots/current.xml evidence/kicad-10.0.4-odb-missing-slots/current.zip --json; echo "exit $?"   # match, exit 0
```

The evidence README (in Chinese) explains how the board was exported, lists the Debian snapshot packages used for the older CLIs, and records their hashes. These results cover one board exported on Linux; they are not a statement about every board, platform or manufacturer format.

## Quickstart

```sh
python slot_audit.py examples/slot-demo-ipc.xml examples/slot-demo-odb.zip
# MATCH: 3 IPC slots, 3 ODB slots, 3 unambiguous matches (tolerance 0.005 mm).
```

For your own board, export both formats independently from the **same saved board and variant**, and audit the exact ZIP you intend to send. The working board's origin and datum must be zero in the exports. Use six decimal places to reduce rounding, especially for inch exports.

```sh
kicad-cli pcb export ipc2581 --version C --units mm --precision 6 -o witness.xml board.kicad_pcb
kicad-cli pcb export odb --units mm --precision 6 --compression zip -o shipping.zip board.kicad_pcb
python slot_audit.py witness.xml shipping.zip --json
```

KiCad is only needed to produce fresh exports, not to run the checker. GUI exports with the same format, units and precision also work if they contain the supported records.

## Exit codes

| Exit | Meaning |
| --- | --- |
| 0 | Every observed slot has one unique matching counterpart. |
| 1 | Missing, unexpected, or ambiguous slot geometry. |
| 2 | Invalid, unsupported or unreadable input, or neither file contains slots. |

## JSON output

Add `--json` for machine-readable output. On the KiCad 10.0.4 evidence pair it reports (abridged; long decimals trimmed):

```json
{
  "status": "difference",
  "tolerance_mm": 0.005,
  "ipc_slots": 4,
  "odb_slots": 0,
  "sha256": {
    "ipc": "d1bbd037ac794c167af0c1d532c04506d12ecafda2cc201eacee92300b47f2cd",
    "odb": "6f28f72e0fdc2ce8b057c49e39882aaadb5c57f54857bd7053ccdcc3936b3140"
  },
  "matched": [],
  "missing": [
    { "plating": "PLATED", "a_mm": [35.68, -37.445], "b_mm": [35.68, -36.345], "width_mm": 0.6, "source": "IPC SLOT1" },
    "... 3 more plated slots ..."
  ],
  "ambiguous": [],
  "unexpected": []
}
```

- The comparison uses both ends of each slot centerline, its width, and its plated/non-plated class. Endpoints may arrive in either order. The tolerance is in mm per coordinate and width (default 0.005 mm, change with `--tolerance-mm`). No translation or mirroring is inferred.
- A missing item names the IPC slot; an unexpected item names the ODB layer file and line. A near-overlap with more than one possible counterpart fails as ambiguous instead of guessing.
- On valid comparisons, `--json` includes the input SHA-256 hashes, normalized geometry and matching evidence.

## How it compares

- Slots are matched by geometry and plating, so equal totals do not hide a plated and a non-plated slot being swapped.
- An extra, unrecognized drill layer spanning both outer copper layers invalidates the audit, even if its span is written in reverse order or different case. (Earlier versions could miss such a layer; this is covered by regression tests.)
- A damaged ZIP is invalid input (exit 2), not a slot difference.

## Scope

Designed for KiCad's single-board **F.Cu to B.Cu** through-drill layers in an ODB++ 8 ZIP, referenced by the job matrix, and plain IPC-2581C XML with KiCad exporter metadata and explicit oval slot cavities. Accepts mm or inches in either file. On the ODB side it recognizes positive pads with standard round/oval tools and straight positive slot lines with a round tool. Layer classification is checked; tool tables and layer attributes are not independently certified.

Not a general IPC-2581 or ODB++ importer. No round-hole audit, panels, blind or buried slots, routed board cutouts, slots encoded as arbitrary custom shapes, drill depth, plating process, finished tolerance, copper clearance, stackup or DFM check. Both exports can share an upstream mistake or come from the wrong board. A pass only shows that the supported slot evidence agrees within the chosen tolerance.

## Tests and CI

```sh
python -m unittest discover -s tests -v
```

The 26 unit tests use the original [example board and exports](examples/README.md) made with KiCad 10.0.8 and mutate copies of the real ZIP (removing slots, swapping plating with the count held constant, extra drill layers, damaged archives).

GitHub Actions ([.github/workflows/ci.yml](.github/workflows/ci.yml)) runs on `ubuntu-latest` and `windows-latest` with Python 3.10, 3.12 and 3.13. Each of the 6 jobs runs the unit tests and then checks the evidence files, requiring exit codes 1, 0 and 0. Evidence files are marked `-text` in `.gitattributes` so checkouts keep their exact bytes and hashes on every platform.

Format references: [KiCad PCB Editor documentation](https://docs.kicad.org/master/en/pcbnew/pcbnew.html), [ODB++ line records](https://odbplusplus.com/wp-content/uploads/sites/2/2021/02/odb_spec_user.pdf#page=178), [ODB++ pad records](https://odbplusplus.com/wp-content/uploads/sites/2/2021/02/odb_spec_user.pdf#page=179).

## License

[MIT](LICENSE). The evidence board uses a KiCad library footprint; see [KiCad library license](https://www.kicad.org/libraries/license/).

## 简体中文

**送板前检查镀通槽有没有漏。** 把同一块板另存的 IPC-2581C XML 和准备交付的 ODB++ ZIP 一起交给工具，逐个核对槽的中心线两端、宽度及镀通属性；总数相同也能抓出镀通与非镀通互换。工具不会修改原文件。`evidence/` 目录附带真实 KiCad 10.0.4 / 10.0.5 / 10.0.8 导出的 USB-C 测试板文件，可直接复现 #24677。仅支持指定的贯穿槽记录，不替代圆孔、板框或工厂 DFM 检查。
