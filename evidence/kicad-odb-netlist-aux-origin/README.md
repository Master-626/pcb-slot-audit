# ODB++ net points and the KiCad auxiliary origin

The [#21426 attachment][zip] contains 1,078 net points. None coincide with pad centers as written. Adding **(+65.151, −148.4122) mm** to each point aligns all 1,078. The same displacement occurs when KiCad CLI 10.0.4 exports the [ColdFire demo][board] in mm and in inches. Both 10.0.5 exports line up directly.

These ZIPs are unmodified. The JSONs are stdout from [netlist_audit.py](../../netlist_audit.py) with `--json` and the default 0.005 mm tolerance. [SHA256SUMS](SHA256SUMS) covers all five archives, all eight reports, the package manifest and this file.

| Source | Units | Matched as written | Pad minus net point in mm | After translation | Exit | Report |
| --- | --- | ---: | --- | ---: | ---: | --- |
| [9.0.3 issue ZIP][zip] | MM | 0/1078 | +65.151, −148.4122 | 1078 | 1 | [JSON](kit-dev-coldfire-xilinx_5213-odb-result.json) |
| [10.0.4 CLI][deb4] | MM | 0/1078 | +65.151, −148.4122 | 1078 | 1 | [JSON](coldfire-10.0.4-mm-result.json) |
| [10.0.4 CLI][deb4] | INCH | 0/1078 | +65.151, −148.4122 | 1078 | 1 | [JSON](coldfire-10.0.4-in-result.json) |
| [10.0.5 CLI][deb5] | MM | 1078/1078 | 0, 0 | 1078 | 0 | [JSON](coldfire-10.0.5-mm-result.json) |
| [10.0.5 CLI][deb5] | INCH | 1078/1078 | 0, 0 | 1078 | 0 | [JSON](coldfire-10.0.5-in-result.json) |

## Provenance and interpretation

- The ZIP named `kit-dev-coldfire-xilinx_5213-odb.zip` comes from [#21426, note 2668563306](https://gitlab.com/kicad/code/kicad/-/issues/21426#note_2668563306). Its `misc/info` identifies KiCad EDA 9.0.3, ODB++ 8.1 and MM. The downloaded bytes hash to `620d99969d9b6fe46974d749c939f20fb94b00820fea112364a895b8c65e5798`. This run did not use a local 9.0.3 binary.
- The four `coldfire-*.zip` files were exported on 2026-12-27 on Debian 13 amd64. The input was the unmodified [board from the KiCad 9.0.3 tag][board], SHA-256 `392cf6bf4b9b62beb435f965ccd7671a46decb17f947b74bfde482acd2132a5e`. The board alone was downloaded. It already has `(aux_axis_origin 65.151 148.4122)`. No assumption about the exact project files used by the issue reporter is needed.
- The [earlier exporter](https://gitlab.com/kicad/code/kicad/-/blob/10.0.4/pcbnew/pcb_io/odbpp/odb_netlist.cpp) wrote `(x − ax, ay − y)` for pads and vias. Copper uses `(x, −y)`. The [fix](https://gitlab.com/kicad/code/kicad/-/commit/35501622f33b6bd02b98a84dd44b03fdeadbdf28) and [10.0 cherry-pick](https://gitlab.com/kicad/code/kicad/-/commit/bd02dbdafb064e6316ae33b76764c7eab2e891ce) remove the auxiliary-origin terms. The [10.0.5 release notes](https://www.kicad.org/blog/2026/07/KiCad-10.0.5-Release/) list [#21427](https://gitlab.com/kicad/code/kicad/-/issues/21427). Only archive coordinates were tested here. The importer's behavior remains untested.

The first point in the attachment is at (94.25, 44.9732) mm. Its translated location (159.401, −103.439) is a positive pad on `TOP_LAYER`. The five ColdFire files each have 524 top, 28 bottom and 526 both-side points. Those 526 include 253 vias. Nine records belong to `$NONE$`. All 1,078 locations are distinct and match copper after the indicated shift, even at zero tolerance. The 10.0.4 exports have 523 drill centers versus 526 on the other ColdFire exports. Copper supplies the remaining three locations. **A coordinate match cannot certify the drill files.**

The [USB-C slot evidence](../kicad-10.0.4-odb-missing-slots/) provides zero-auxiliary-origin controls. Its [existing hashes](../kicad-10.0.4-odb-missing-slots/SHA256SUMS) cover the input ZIPs. All 22 records at 18 distinct locations match, including two drill-only locations. See the [10.0.4](control-old-result.json), [10.0.5](control-fixed-result.json) and [10.0.8](control-current-result.json) reports. All 22 belong to `$NONE$`. The separate slot check still flags the 10.0.4 USB-C export.

## Repeat the checks offline

From the repository root with Python 3.10 or newer, run the following. Substitute `python3` for `python` where needed. `tests/check_evidence.py` compares the saved JSON and expected exit code for each archive, including the two inch exports and all controls.

```sh
d=evidence/kicad-odb-netlist-aux-origin
(cd "$d" && sha256sum -c SHA256SUMS)
(cd evidence/kicad-10.0.4-odb-missing-slots && sha256sum -c SHA256SUMS)
python tests/check_evidence.py
```

For individual reports, the first three commands should exit 1 and the final two should exit 0.

```sh
python netlist_audit.py "$d/kit-dev-coldfire-xilinx_5213-odb.zip" --json
python netlist_audit.py "$d/coldfire-10.0.4-mm.zip" --json
python netlist_audit.py "$d/coldfire-10.0.4-in.zip" --json
python netlist_audit.py "$d/coldfire-10.0.5-mm.zip" --json
python netlist_audit.py "$d/coldfire-10.0.5-in.zip" --json
```

## Make fresh exports on Debian amd64

The optional reproduction below uses Bash, curl, dpkg-deb, sha256sum and a Debian 13 host with basic desktop and runtime libraries. [debian-packages.txt](debian-packages.txt) lists the SHA-256, local filename and Debian Snapshot URL of every downloaded package. It includes KiCad `10.0.4+dfsg-1` and `10.0.5+dfsg-1` and their additional runtime libraries. System libraries already present on this host are outside the manifest. The commands unpack packages into an isolated working directory, without installing them. Only the exporter reproduction requires downloads.

Run from the repository root. The commands print the temporary directory where they leave the packages and fresh exports for inspection. The input hash is checked both before and after export. Fresh ZIP timestamps and hashes can vary. Compare the point counts and offsets above.

```bash
(
set -eu
repo="$PWD"
manifest="$repo/evidence/kicad-odb-netlist-aux-origin/debian-packages.txt"
work=$(mktemp -d)
printf 'Working directory %s\n' "$work"
cd "$work"
mkdir -p debs home tmp src exports run
export HOME="$work/home" TMPDIR="$work/tmp"
export XDG_CONFIG_HOME="$HOME/.config" XDG_DATA_HOME="$HOME/.local/share" XDG_CACHE_HOME="$HOME/.cache"
export KICAD_CONFIG_HOME="$HOME/.config/kicad"
while read -r hash file url; do
    curl -fsSL --retry 2 "$url" -o "debs/$file"
    printf '%s  %s\n' "$hash" "debs/$file" | sha256sum -c -
    case "$file" in
        kicad-10.0.4.deb) dest=run/10.0.4 ;;
        kicad-10.0.5.deb) dest=run/10.0.5 ;;
        *) dest=run/libs ;;
    esac
    dpkg-deb -x "debs/$file" "$dest"
done < "$manifest"

demo=kit-dev-coldfire-xilinx_5213
board="$work/src/$demo.kicad_pcb"
curl -fsSL --retry 2 "https://gitlab.com/kicad/code/kicad/-/raw/9.0.3/demos/$demo/$demo.kicad_pcb" -o "$board"
printf '%s  %s\n' 392cf6bf4b9b62beb435f965ccd7671a46decb17f947b74bfde482acd2132a5e "$board" > board.sha256
sha256sum -c board.sha256
for v in 10.0.4 10.0.5; do
    (
    export APPDIR="$work/run/$v"
    export KICAD_STOCK_DATA_HOME="$APPDIR/usr/share/kicad"
    export LD_LIBRARY_PATH="$APPDIR/usr/lib/x86_64-linux-gnu:$work/run/libs/usr/lib/x86_64-linux-gnu:$work/run/libs/usr/lib"
    cli="$APPDIR/usr/bin/kicad-cli"
    "$cli" version
    for u in mm in; do
        "$cli" pcb export odb --units "$u" --precision 6 --compression zip \
            -o "$work/exports/coldfire-$v-$u.zip" "$board"
    done
    )
done
sha256sum -c board.sha256
sha256sum exports/*.zip
for file in exports/*.zip; do
    code=0
    python3 "$repo/netlist_audit.py" "$file" --json || code=$?
    case "$file" in
        *10.0.4*) test "$code" = 1 ;;
        *10.0.5*) test "$code" = 0 ;;
    esac
done
)
```

## 简体中文

在仓库根目录运行上面的复现命令。脚本会打印临时目录的路径，下载的软件包和新导出的文件都保留在该目录中，方便核对。

原始附件来自 [#21426][zip]，另四份 ZIP 由 KiCad CLI 10.0.4 和 10.0.5 对同一份未改动的 [ColdFire 示例板][board] 分别以毫米和英寸导出。旧版的 1078 个网络点均需加上 (+65.151, −148.4122) mm 才能对齐，10.0.5 全部直接对齐。这里只检查压缩包内的坐标，没有运行 Siemens 软件，也不验证电气连接。

[zip]: https://gitlab.com/-/project/15502567/uploads/46f2ea35492f3ad7d2c1b021383e857a/kit-dev-coldfire-xilinx_5213-odb.zip
[board]: https://gitlab.com/kicad/code/kicad/-/raw/9.0.3/demos/kit-dev-coldfire-xilinx_5213/kit-dev-coldfire-xilinx_5213.kicad_pcb
[deb4]: https://snapshot.debian.org/file/dced1827b94c4c20397e5d338236e08f961ccbbf
[deb5]: https://snapshot.debian.org/file/bed5bb03c197e77ce6a1e6cfa4b002c25118ba57
