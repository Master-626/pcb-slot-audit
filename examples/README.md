# Sample provenance

`slot-demo.kicad_pcb` is an original, synthetic connector test board written for this project. These two unmodified exporter outputs came from KiCad 10.0.8 with the underlying board kept unchanged:

- `slot-demo-ipc.xml`: IPC-2581C XML, millimeters, six-place setting.
- `slot-demo-odb.zip`: ODB++ ZIP, millimeters, six-place setting.

The file's positive layout has these slot centers in the coordinate system of the two exports. Major length is the end-to-end length including the caps.

| Slot | Plating | Center, mm | Major length × width, mm | Angle from +X (counterclockwise) |
| --- | --- | --- | --- | --- |
| 1 | Plated | (14, -14) | 1.7 × 0.6 | 0° |
| 2 | Plated | (21, -17) | 1.9 × 0.7 | 30° |
| 3 | Non-plated | (27, -20) | 2.2 × 0.8 | 90° |

The board also has a single 0.9 mm round plated drill at (21, -22), which the slot checker ignores. A separate KiCad Excellon export confirmed the same two plated and one non-plated G85 slots. This drill reference and the mixed-unit validation were used for verification rather than included as additional binary fixtures.

To recreate (timestamps in new exports will differ):

```sh
kicad-cli pcb export ipc2581 --version C --units mm --precision 6 -o slot-demo-ipc.xml slot-demo.kicad_pcb
kicad-cli pcb export odb --units mm --precision 6 --compression zip -o slot-demo-odb.zip slot-demo.kicad_pcb
```

The sample is not licensed fabrication data from a third party and is not presented as a real product. The cause of the historical omission is documented by the [KiCad issue](https://gitlab.com/kicad/code/kicad/-/work_items/24677); this sample is separate.
