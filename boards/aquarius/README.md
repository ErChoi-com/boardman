# Aquarius

A portrait drawn as a circuit board, whose stars are LEDs.

74.2 x 120.2 mm, 2 copper layers, 74 parts. Never built.

| Version | Open connections | Rule errors | Track | Vias | Time |
|---|---:|---:|---:|---:|---:|
| [boardman](boardman/) | 0 | 0 | 1,961 mm | 59 | 1.1 min |
| [Freerouting 2.6.0](freerouting/) | 1 | 13 | 2,119 mm | 70 | 1.3 min |

Counted by KiCad 10.0.9 with the copper areas filled afresh. Rule errors that were on the board before any track was laid, and faults of a part's own drawing, are left out for both alike.

**boardman**

![Aquarius: the tracks by boardman](boardman.png)

**Freerouting 2.6.0**

![Aquarius: the tracks by Freerouting 2.6.0](freerouting.png)

Orange is the front, blue the back, green the layers between. Copper areas are left out, so that the tracks show.

## Whose design it is

- **Made by:** Everton Lincoln Uehara
- **Original:** [LincolnUehara/Aquarius, hardware/archives/aquarius.kicad_pcb, commit 0cf1a5438f](https://github.com/LincolnUehara/Aquarius/blob/0cf1a5438f00b51e099b0173a9eedeaed0154f46/hardware/archives/aquarius.kicad_pcb)
- **Licence:** MIT, Copyright (c) 2020 Lincoln Uehara, the text is in [LICENSE.txt](LICENSE.txt). The project's LICENSE holds it; the board's title block names CC BY 4.0, which asks for the maker's name and a note of changes, both given here.
- **These changed versions** are under the same licence and are found at https://github.com/ErChoi-com/boardman/tree/boards/boards/aquarius
- **Changed on 29 December 2026:** all tracks and vias were taken off and laid anew, by boardman's router in one version and by Freerouting in the other. Parts, outline and copper areas are the maker's. KiCad's default levels for rule checks replace the project's own, home folders were cut from file paths, and a note of the change stands in the board's title block.

The maker has nothing to do with boardman and hasn't looked at these versions. They come as they are, without any warranty.
