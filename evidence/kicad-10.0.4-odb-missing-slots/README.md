# Slot Audit：KiCad 10.0.4 → 10.0.5 漏槽实测

2026-12-22，Linux amd64，Debian 13。仅私下验证，不是已发布仓库或产品认证。
同一个原创建有矩形边界的测试板 test.kicad_pcb，采用 KiCad 自带
USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal 封装（4 个镀通槽、2 个圆形 NPTH 孔）。
封装来源及许可：https://www.kicad.org/libraries/license/（CC BY-SA 4.0，电子设计使用例外）。
没有实际制造板；测试范围仅是文件导出与核对。

| KiCad 版本 | IPC-2581C 槽数 | ODB++ 槽数 | Slot Audit |
|---|---:|---:|---|
| 10.0.4 | 4 | 0 | 差异，缺少 4 槽，exit 1 |
| 10.0.5 | 4 | 4 | 匹配 4 槽，exit 0 |
| 10.0.8 | 4 | 4 | 匹配 4 槽，exit 0 |

10.0.4 的 ODB++ 镀通钻孔层 features 为 F 0；10.0.5 有四条相应槽记录。
10.0.4 和 10.0.5 单独导出的 Excellon PTH 文件各有四条 G85，支持设计有四个槽的判断，但它们仍来自同一工具链，不是独立制造测量。
不代表所有导出版本/板型、操作系统、制造商格式均受支持。

## 复现

每次使用对应版本的 kicad-cli（执行 version 验证），导出：
```sh
kicad-cli pcb export ipc2581 --version C --precision 6 --units mm -o witness.xml test.kicad_pcb
kicad-cli pcb export odb --precision 6 --units mm --compression zip -o exported.zip test.kicad_pcb
kicad-cli pcb export drill --format excellon --excellon-oval-format alternate --excellon-separate-th --output drill/ test.kicad_pcb
python slot_audit.py witness.xml exported.zip --json
```
Slot Audit 使用 12 月 13 日私下交付的 four-tools-retest-2026-12-13.zip 内未修改脚本（包 SHA-256 6200ed8609c5bd2d40bb42ee120bfa9e2768988527a8e30838849a226f7f02fd；脚本 SHA-256 e868dd0540039fdbbade65aaf610fb73e37d223f786c6c5730eba3c414d8beca）。
本证据包不重复分发代码；old/fixed/current 对应上表 10.0.4/10.0.5/10.0.8。

历史 KiCad CLI 来自 Debian 官方 snapshot 归档，只在临时目录解包，未进行系统安装。
各 .deb 文件以 snapshot API SHA-1 核对，再计算 SHA-256，参见 debian-package-sha256.txt。
10.0.4+dfsg-1: https://snapshot.debian.org/file/dced1827b94c4c20397e5d338236e08f961ccbbf
10.0.5+dfsg-1: https://snapshot.debian.org/file/bed5bb03c197e77ce6a1e6cfa4b002c25118ba57
两版均使用单独解包的 Debian OCCT 7.9.2+dfsg-1 归档库；
10.0.5 另单独加载 GCC 16.1.0-1 的 libstdc++6/libgcc-s1、Python 3.14.5-1 的 libpython3.14。
10.0.8 为环境自带 CLI，未变更。测试不包含 Windows。
官方修复说明：https://www.kicad.org/blog/2026/07/KiCad-10.0.5-Release/
