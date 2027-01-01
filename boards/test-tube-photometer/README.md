# Test tube photometer

A board that carries an Arduino Nano and connects the measuring cells of a low-cost photometer.

34.2 x 59.2 mm, 2 copper layers, 25 parts. Never built.

| Version | Open connections | Rule errors | Track | Vias | Time |
|---|---:|---:|---:|---:|---:|
| [boardman](boardman/) | 0 | 0 | 565 mm | 2 | 0.1 min |
| [Freerouting 2.6.0](freerouting/) | 0 | 4 | 573 mm | 0 | 0.2 min |

Counted by KiCad 10.0.9 with the copper areas filled afresh. Rule errors that were on the board before any track was laid, and faults of a part's own drawing, are left out for both alike.

**boardman**

![Test tube photometer: the tracks by boardman](boardman.png)

**Freerouting 2.6.0**

![Test tube photometer: the tracks by Freerouting 2.6.0](freerouting.png)

Orange is the front, blue the back, green the layers between. Copper areas are left out, so that the tracks show.

## Whose design it is

- **Made by:** vektorious and the Test Tube Photometer project
- **Original:** [vektorious/test_tube_photometer, hardware/pcb/tt_nano_HAT_b2/tt_nano_HAT_b2.kicad_pcb, commit 0feb89c329](https://github.com/vektorious/test_tube_photometer/blob/0feb89c329b34f3dec3726c6c817441fb5919b5f/hardware/pcb/tt_nano_HAT_b2/tt_nano_HAT_b2.kicad_pcb)
- **Licence:** Creative Commons Attribution-ShareAlike 4.0 (CC BY-SA 4.0), the text is in [LICENSE.txt](LICENSE.txt). The project's LICENSE.md holds it.
- **These changed versions** are under the same licence and are found at https://github.com/ErChoi-com/boardman/tree/boards/boards/test-tube-photometer
- **Changed on 29 December 2026:** all tracks and vias were taken off and laid anew, by boardman's router in one version and by Freerouting in the other. Parts, outline and copper areas are the maker's. KiCad's default levels for rule checks replace the project's own, home folders were cut from file paths, and a note of the change stands in the board's title block.

The maker has nothing to do with boardman and hasn't looked at these versions. They come as they are, without any warranty.
