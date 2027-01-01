# Hawk

An open replacement for the board of the Xbox Live Communicator.

41.3 x 41.3 mm, 2 copper layers, 41 parts. Never built.

| Version | Open connections | Rule errors | Track | Vias | Time |
|---|---:|---:|---:|---:|---:|
| [boardman](boardman/) | 0 | 0 | 595 mm | 66 | 0.9 min |
| [Freerouting 2.6.0](freerouting/) | 1 | 7 | 646 mm | 54 | 2.3 min |

Counted by KiCad 10.0.9 with the copper areas filled afresh. Rule errors that were on the board before any track was laid, and faults of a part's own drawing, are left out for both alike.

**boardman**

![Hawk: the tracks by boardman](boardman.png)

**Freerouting 2.6.0**

![Hawk: the tracks by Freerouting 2.6.0](freerouting.png)

Orange is the front, blue the back, green the layers between. Copper areas are left out, so that the tracks show.

## Whose design it is

- **Made by:** Ryan Wendland (Ryzee119)
- **Original:** [Ryzee119/hawk, hardware/hawk.kicad_pcb, commit 5ab6f63b28](https://github.com/Ryzee119/hawk/blob/5ab6f63b280425edd9ee121f5b5520dd8e891990/hardware/hawk.kicad_pcb)
- **Licence:** MIT, Copyright (c) 2024 Ryan Wendland, the text is in [LICENSE.txt](LICENSE.txt). The project's LICENSE holds it.
- **These changed versions** are under the same licence and are found at https://github.com/ErChoi-com/boardman/tree/boards/boards/hawk
- **Changed on 29 December 2026:** all tracks and vias were taken off and laid anew, by boardman's router in one version and by Freerouting in the other. Parts, outline and copper areas are the maker's. KiCad's default levels for rule checks replace the project's own, home folders were cut from file paths, and a note of the change stands in the board's title block.

The maker has nothing to do with boardman and hasn't looked at these versions. They come as they are, without any warranty.
