# PSLab

An instrument in pocket size: oscilloscope, waveform generator, frequency counter and supply.

99.1 x 53.4 mm, 4 copper layers, 192 parts. Never built.

| Version | Open connections | Rule errors | Track | Vias | Time |
|---|---:|---:|---:|---:|---:|
| [boardman](boardman/) | 0 | 0 | 3,213 mm | 263 | 1.1 min |
| [Freerouting 2.6.0](freerouting/) | 8 | 0 | 3,427 mm | 313 | 30.1 min |

Counted by KiCad 10.0.9 with the copper areas filled afresh. Rule errors that were on the board before any track was laid, and faults of a part's own drawing, are left out for both alike.

**boardman**

![PSLab: the tracks by boardman](boardman.png)

**Freerouting 2.6.0**

![PSLab: the tracks by Freerouting 2.6.0](freerouting.png)

Orange is the front, blue the back, green the layers between. Copper areas are left out, so that the tracks show.

## Whose design it is

- **Made by:** FOSSASIA
- **Original:** [fossasia/pslab-hardware, schematics/PSLab.kicad_pcb, commit c9d668747c](https://github.com/fossasia/pslab-hardware/blob/c9d668747cf6cb6dd6fb204b8ea2e61044dfdfcc/schematics/PSLab.kicad_pcb)
- **Licence:** Apache License 2.0, the text is in [LICENSE.txt](LICENSE.txt). The project's LICENSE holds it.
- **These changed versions** are under the same licence and are found at https://github.com/ErChoi-com/boardman/tree/boards/boards/pslab-hardware
- **Changed on 29 December 2026:** all tracks and vias were taken off and laid anew, by boardman's router in one version and by Freerouting in the other. Parts, outline and copper areas are the maker's. KiCad's default levels for rule checks replace the project's own, home folders were cut from file paths, and a note of the change stands in the board's title block.

The maker has nothing to do with boardman and hasn't looked at these versions. They come as they are, without any warranty.
