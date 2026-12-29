# pcb-slot-audit

**Check KiCad fabrication files for missing plated slots and displaced ODB++ net points.**

[![CI](https://github.com/Master-626/pcb-slot-audit/actions/workflows/ci.yml/badge.svg)](https://github.com/Master-626/pcb-slot-audit/actions/workflows/ci.yml)

Both commands run offline with Python 3.10+ and the standard library. They read files in memory and never extract or rewrite the ZIP. Keep the two scripts together. Use `python3` in place of `python` if needed.

| Check | Run from the repository root |
| --- | --- |
| [Through-board slots](#slot-quickstart) against a separate IPC-2581C export | `python slot_audit.py witness.xml shipping.zip --json` |
| [Net point placement](#odb-net-point-placement) against pad centers inside one ODB++ ZIP | `python netlist_audit.py shipping.zip --json` |

## ODB++ net point placement

In [KiCad #21427](https://gitlab.com/kicad/code/kicad/-/issues/21427) the reporter saw broken pin links in Siemens Process Preparation. The [#21426 attachment](https://gitlab.com/kicad/code/kicad/-/issues/21426#note_2668563306) lets us measure the displacement directly in the ZIP. Older KiCad code applied the auxiliary origin to the net points while leaving the pad features in board coordinates. [KiCad 10.0.5](https://www.kicad.org/blog/2026/07/KiCad-10.0.5-Release/) includes the [fix for pads and vias](https://gitlab.com/kicad/code/kicad/-/commit/35501622f33b6bd02b98a84dd44b03fdeadbdf28).

```sh
python netlist_audit.py evidence/kicad-odb-netlist-aux-origin/kit-dev-coldfire-xilinx_5213-odb.zip
# OFFSET  0/1078 net points matched, 1078 unmatched (tolerance 0.005 mm).
#   Pad minus net point is (+65.151, -148.4122) mm. After translation 1078 matched, 0 unmatched.
#   Unmatched cadnet line 284 at [94.25, 44.9732] mm, side T
#   Unmatched cadnet line 285 at [95.647, 51.8312] mm, side T
#   Unmatched cadnet line 286 at [94.361, 40.7162] mm, side T

python netlist_audit.py evidence/kicad-odb-netlist-aux-origin/coldfire-10.0.5-mm.zip --json
python netlist_audit.py examples/slot-demo-odb.zip --tolerance-mm 0
```

The [evidence and reproduction commands](evidence/kicad-odb-netlist-aux-origin/) cover the 9.0.3 attachment and four actual CLI exports of the same ColdFire demo design, which has an auxiliary origin of (65.151, 148.4122) mm. Both 10.0.4 exports (mm and inch) show the same shift as the attachment. Both 10.0.5 exports match all 1,078 points directly. On the zero-auxiliary-origin USB-C controls below, all 22 points line up in all three versions, even with the four missing 10.0.4 slots.

| Exit | JSON `status` | Interpretation |
| ---: | --- | --- |
| 0 | `match` | All net point records land on an eligible center within tolerance. |
| 1 | `offset` | A nonzero translation explains the displacement. The original archive still fails. |
| 1 | `difference` | Some points miss and the check cannot establish a single shift. |
| 2 | `invalid` | The reader detected a problem such as missing or empty cadnet, unsupported data, a size limit or a damaged ZIP member. |

Command-line syntax errors also exit 2. They print usage to stderr before `--json` takes effect.

**Read the direction carefully.** `offset_mm` is the vector **from a net point to a pad** in ODB axes. Add it to the net point for the diagnostic comparison. For example, (94.25, 44.9732) becomes (159.401, −103.439) mm. No additional Y flip is needed. `matched` and `unmatched` always describe the file as written. The `*_after_offset` fields show the hypothetical result. A match has vector [0, 0]. An unresolved difference has a null vector and null translated counts. JSON includes the ZIP hash and up to three unmatched cadnet line numbers and coordinates.

### What the netlist check compares

- One KiCad ODB++ 8 board step with zero step origin and datum. The board's **auxiliary** origin can be nonzero. The checker reads the numeric rows of `steps/<step>/netlists/cadnet/netlist`. X and Y are fields 3 and 4. A trailing `v` marks a via. Records on `$NONE$` count too. The endpoint flag alone does not identify a physical test pad.
- Matrix row numbers identify the outer positive `SIGNAL` or `POWER_GROUND` layers. Layer types are case-insensitive. `MIXED` copper and any `DRILL` span other than top to bottom are unsupported (exit 2).
- Only positive `P` features provide centers. At least one positive outer copper pad is required. T uses the top, D the bottom and B either side. Drilled records may also use a through-drill pad, including NPTH positions. `matched_by_drill_only` counts records whose selected center lacks eligible copper. Masks, inner-only pads, tracks, surfaces and routed lines supply no centers. **A correctly placed custom pad exported as a surface can therefore produce `difference`.** Inspect the copper outline at the reported coordinates.
- Job units are MM or INCH. Step and selected feature units must agree. The default tolerance is 0.005 mm per axis, inclusive. `--tolerance-mm` accepts 0 to 0.05. Coordinates are bounded to ±10,000 mm and must resolve to integer picometres. Coincident records count individually. For `distinct_matches`, the checker groups their nearest eligible hits by source location and finds the largest set of pairs that uses each location and target center at most once.

### How the checker diagnoses a shift

On a miss, the checker tries the centroid shift for equal-sized sets and accepts it only if all records and distinct locations align. Otherwise it counts repeated exact pad-minus-point vectors separately from groups of similar vectors. It checks every pair for exact votes when there are at most 200,000 pairs. Larger exact searches and the grouping step sample up to 16 distinct source locations.

Each candidate needs votes from at least 75% of the locations considered in that pass. The checker then tests it against every record. A shift must improve both match counts and align at least three distinct locations, 90% of locations and 90% of records. Even a small nonzero shift can qualify if the original file has misses. Among the candidates tested, incompatible shifts tied for the most distinct matches yield `difference`. So do more than 64 candidates or an exhausted comparison budget during diagnosis. **Sampling and grouping can miss a competing shift**, especially on repetitive or noisy boards.

This is a coordinate check. An unrelated pad at the right location can satisfy it. It cannot verify net names, connectivity, pin assignments, pad shapes, drill completeness, missing net points, a shared shift of both datasets, the cause of an offset or any importer's behavior. It does not infer rotation or mirroring. Panels, blind or buried drill layers and other cadnet dialects are outside scope. On a failure, inspect the reported lines and re-export the design before handoff.

The netlist reader accepts stored or deflated ZIPs. For required members it rejects symbolic links, inconsistent headers or boundaries, incomplete or trailing compressed data, and size or CRC mismatches. It checks only the relevant payloads. Errors in ignored track geometry or surface contours can go undetected.

Limits are 4,096 entries, 64 MiB each for archive size and total declared expansion, 8 MiB per member, 256 KiB per metadata file and a maximum 250:1 member compression ratio. Before opening the ZIP, the reader counts central directory signatures across the whole file to bound memory use. The same bytes inside payloads can cause a conservative rejection. Net points and distinct centers are limited to 50,000 each. Nearby candidate comparisons are also bounded.

## Slot demo

In [KiCad #24677](https://gitlab.com/kicad/code/kicad/-/work_items/24677), the ODB++ export could keep the copper and mask of a plated slot but drop the slot itself. [KiCad 10.0.5 fixed that exporter bug](https://www.kicad.org/blog/2026/07/KiCad-10.0.5-Release/). `slot_audit.py` cross-checks the through-board drill slots against a separate IPC-2581C XML export of the same board.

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

For fresh slot exports, start at the repository root with the desired KiCad CLI on your path. The script hash in the evidence notes matches revision `11b4016e737cf86f2b156306d6e0a5b242249b78`. The command below verifies the current [slot checker](slot_audit.py), which includes the ZIP64 offset fix.

```sh
repo="$PWD"
work=$(mktemp -d)
printf 'Export directory %s\n' "$work"
printf '%s  %s\n' 9f4be1c9fa08fee808edf0fe76d7890796731fa0d94e58877b0e9e4e2459eac0 "$repo/slot_audit.py" | sha256sum -c -
board="$work/test.kicad_pcb"
cp "$repo/evidence/kicad-10.0.4-odb-missing-slots/test.kicad_pcb" "$board"
mkdir "$work/drill"
kicad-cli version
kicad-cli pcb export ipc2581 --version C --precision 6 --units mm -o "$work/witness.xml" "$board"
kicad-cli pcb export odb --precision 6 --units mm --compression zip -o "$work/exported.zip" "$board"
kicad-cli pcb export drill --format excellon --excellon-oval-format alternate --excellon-separate-th --output "$work/drill/" "$board"
python "$repo/slot_audit.py" "$work/witness.xml" "$work/exported.zip" --json
```

## Slot quickstart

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

## Slot exit codes

| Exit | Meaning |
| --- | --- |
| 0 | Every observed slot has one unique matching counterpart. |
| 1 | Missing, unexpected, or ambiguous slot geometry. |
| 2 | Invalid, unsupported or unreadable input, or neither file contains slots. |

## Slot JSON output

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

## How the slot check compares

- Slots are matched by geometry and plating, so equal totals do not hide a plated and a non-plated slot being swapped.
- An extra, unrecognized drill layer spanning both outer copper layers invalidates the audit, even if its span is written in reverse order or different case. (Earlier versions could miss such a layer; this is covered by regression tests.)
- When `slot_audit.py` detects ZIP damage, including an out-of-range ZIP64 local header offset, it exits with code 2. With `--json`, it writes an `invalid` report to stdout and leaves stderr empty.

## Slot scope

Designed for KiCad's single-board **F.Cu to B.Cu** through-drill layers in an ODB++ 8 ZIP, referenced by the job matrix, and plain IPC-2581C XML with KiCad exporter metadata and explicit oval slot cavities. Accepts mm or inches in either file. On the ODB side it recognizes positive pads with standard round/oval tools and straight positive slot lines with a round tool. Layer classification is checked; tool tables and layer attributes are not independently certified.

Not a general IPC-2581 or ODB++ importer. No round-hole audit, panels, blind or buried slots, routed board cutouts, slots encoded as arbitrary custom shapes, drill depth, plating process, finished tolerance, copper clearance, stackup or DFM check. Both exports can share an upstream mistake or come from the wrong board. A pass only shows that the supported slot evidence agrees within the chosen tolerance.

## Tests and CI

```sh
python -m unittest discover -s tests -v
python tests/check_evidence.py
(cd evidence/kicad-10.0.4-odb-missing-slots && sha256sum -c SHA256SUMS)
(cd evidence/kicad-odb-netlist-aux-origin && sha256sum -c SHA256SUMS)
```

Unit tests use the [example exports](examples/README.md), real evidence ZIPs, mutations of in-memory copies and clearly labeled synthetic test jobs. They cover slot geometry, mixed plating, origin shifts, duplicates, ambiguous translations, tolerance boundaries, invalid records and ZIP limits.

The [CI workflow](.github/workflows/ci.yml) targets Ubuntu and Windows with Python 3.10, 3.12 and 3.13. Each job runs unit tests and both example commands, verifies both SHA-256 manifests and checks all three slot reports and eight netlist reports against fresh CLI output and expected exit codes. `.gitattributes` marks evidence `-text` to preserve bytes across platforms.

Format references: [KiCad PCB Editor documentation](https://docs.kicad.org/master/en/pcbnew/pcbnew.html), [ODB++ line records](https://odbplusplus.com/wp-content/uploads/sites/2/2021/02/odb_spec_user.pdf#page=178), [ODB++ pad records](https://odbplusplus.com/wp-content/uploads/sites/2/2021/02/odb_spec_user.pdf#page=179).

## License

The scripts are [MIT licensed](LICENSE). The USB-C board uses a [KiCad library footprint](https://www.kicad.org/libraries/license/). The [ColdFire evidence](evidence/kicad-odb-netlist-aux-origin/) identifies the upstream demo and issue attachment separately.

## 简体中文

**送板前检查镀通槽有没有漏。** 把同一块板另存的 IPC-2581C XML 和准备交付的 ODB++ ZIP 一起交给工具，逐个核对槽的中心线两端、宽度及镀通属性；总数相同也能抓出镀通与非镀通互换。工具不会修改原文件。`evidence/` 目录附带真实 KiCad 10.0.4 / 10.0.5 / 10.0.8 导出的 USB-C 测试板文件，可直接复现 #24677。仅支持指定的贯穿槽记录，不替代圆孔、板框或工厂 DFM 检查。

`slot_audit.py` 检测到 ZIP 损坏（包括 ZIP64 本地文件头偏移量越界）时，退出码为 2。使用 `--json` 时，工具会将状态为 `invalid` 的报告写入标准输出，标准错误输出为空。

**单独检查网络点是否整体偏移。** 运行 `python netlist_audit.py shipping.zip --json`，只读比较同一 ZIP 内的 cadnet 网络点与外层铜焊盘、贯穿钻孔中心。[#21426](https://gitlab.com/kicad/code/kicad/-/issues/21426) 附件中 1078 个点均偏移，给网络点加上 `(+65.151, −148.4122) mm` 后全部对齐。KiCad 10.0.5 修复了 [#21427](https://gitlab.com/kicad/code/kicad/-/issues/21427)。此检查不验证电气连接或 Siemens 导入结果。

- 退出码 0 表示全部对齐，1 表示整体偏移（`offset`）或其他差异（`difference`），2 表示检测到输入错误、超出限制或格式不支持（`invalid`）。命令行语法错误也返回 2，向标准错误输出用法提示，不生成 JSON。
- 层类型不区分大小写。工具拒绝 `MIXED` 铜层和未贯穿顶层与底层的 `DRILL` 层。只有正极性的 `P` 记录提供中心。**自定义焊盘若导出为面，即使位置正确也可能报 `difference`。** 请查看所报坐标处的铜面轮廓。工具不会完整校验走线和面轮廓的语法。
- 默认每轴容差为 0.005 mm，含边界。重合的网络点逐条计数。统计 `distinct_matches` 时，先按源坐标归并各条记录命中的最近中心，再求最大配对数，每个源坐标和目标中心最多各用一次。
- 原始坐标有失配时，工具先尝试用两组等量坐标的重心差对齐所有点，再分别统计完全相同和近似的偏移向量。精确统计在不超过 20 万个点对时遍历所有点对，超过时和近似分组一样最多抽取 16 个源坐标。候选向量需获得至少 75% 的支持，再用全文件核验。偏移必须改善两项匹配数，至少对齐 3 个不同位置，并覆盖至少 90% 的位置和 90% 的记录。参与核验的向量中，若互不相容的偏移并列第一、候选超过 64 个或诊断时用尽比较次数，则返回 `difference`。抽样和分组可能漏掉其他偏移。
- 工具拒绝标为符号链接的必需文件，并检查 ZIP 头、数据边界、解压长度和 CRC。为限制内存占用，打开前会统计整个 ZIP 中的中央目录记录标记，超过 4096 个即拒绝。文件内容中碰巧出现的相同字节也会计入。

如需重新导出漏槽测试板，请从仓库根目录运行[复现命令](#real-reproduction-kicad-24677)。命令使用临时目录存放新文件，并直接核对仓库中的脚本哈希。
