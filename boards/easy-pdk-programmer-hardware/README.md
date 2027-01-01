# Easy PDK adapter

An adapter board of the Easy PDK programmer for Padauk chips.

26.7 x 118.2 mm, 2 copper layers, 28 parts. Never built.

| Version | Open connections | Rule errors | Track | Vias | Time |
|---|---:|---:|---:|---:|---:|
| [boardman](boardman/) | 0 | 0 | 455 mm | 2 | 0.1 min |
| [Freerouting 2.6.0](freerouting/) | 0 | 0 | 481 mm | 1 | 0.1 min |

Counted by KiCad 10.0.9 with the copper areas filled afresh. Rule errors that were on the board before any track was laid, and faults of a part's own drawing, are left out for both alike.

A draw: both are finished without an error.

**boardman**

![Easy PDK adapter: the tracks by boardman](boardman.png)

**Freerouting 2.6.0**

![Easy PDK adapter: the tracks by Freerouting 2.6.0](freerouting.png)

Orange is the front, blue the back, green the layers between. Copper areas are left out, so that the tracks show.

## Whose design it is

- **Made by:** the free-pdk project
- **Original:** [free-pdk/easy-pdk-programmer-hardware, adapter-pcbs/kicad-source/programming-adapter.kicad_pcb, commit 9bb62c6432](https://github.com/free-pdk/easy-pdk-programmer-hardware/blob/9bb62c64328e3968737b244c970d66c3570f6f59/adapter-pcbs/kicad-source/programming-adapter.kicad_pcb)
- **Licence:** Creative Commons Attribution-ShareAlike 4.0 (CC BY-SA 4.0), the text is in [LICENSE.txt](LICENSE.txt). The project's LICENSE holds it.
- **These changed versions** are under the same licence and are found at https://github.com/ErChoi-com/boardman/tree/boards/boards/easy-pdk-programmer-hardware
- **Changed on 29 December 2026:** all tracks and vias were taken off and laid anew, by boardman's router in one version and by Freerouting in the other. Parts, outline and copper areas are the maker's. KiCad's default levels for rule checks replace the project's own, home folders were cut from file paths, and a note of the change stands in the board's title block.

The maker has nothing to do with boardman and hasn't looked at these versions. They come as they are, without any warranty.
