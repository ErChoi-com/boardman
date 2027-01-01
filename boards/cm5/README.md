# CM5 MINIMA

A small carrier board for the Raspberry Pi Compute Module 5.

61.2 x 64.2 mm, 6 copper layers, 84 parts. Never built.

| Version | Open connections | Rule errors | Track | Vias | Time |
|---|---:|---:|---:|---:|---:|
| [Claude with boardman](agent/) | 0 | 4 | 2,722 mm | 317 | 107 min |
| [boardman alone](alone/) | 1 | 16 | 2,590 mm | 371 | 31 min |

Counted by KiCad 10.0.9 with the copper areas filled afresh. Every rule error counts, also those that the maker's own parts bring along.

The 4 errors of Claude's version lie between parts that the maker placed and that were held still.

For comparison, the maker's own placement routed by the same router ended at 0 open connections and 4 rule errors. The maker's own finished board has all its tracks; this only says how far boardman's router gets.

**Claude with boardman**

![CM5 MINIMA: the tracks by Claude with boardman](agent.png)

**boardman alone**

![CM5 MINIMA: the tracks by boardman alone](alone.png)

Orange is the front, blue the back, green the layers between. Copper areas are left out, so that the tracks show.

## Whose design it is

- **Made by:** Pierluigi Colangeli ([piecol/CM5_MINIMA_REV3](https://github.com/piecol/CM5_MINIMA_REV3)); this copy comes with KiCad's demo designs
- **Original:** [KiCad 10.0.9, demos/cm5_minima/CM5_MINIMA_3.kicad_pcb](https://gitlab.com/kicad/code/kicad/-/blob/10.0.9/demos/cm5_minima/CM5_MINIMA_3.kicad_pcb)
- **Licence:** CERN Open Hardware Licence v2, Strongly Reciprocal (CERN-OHL-S 2.0), the text is in [LICENSE.txt](LICENSE.txt). The design's own folder holds it.
- **These changed versions** are under the same licence and are found at https://github.com/ErChoi-com/boardman/tree/boards/boards/cm5
- **Changed on 29 December 2026:** plugs, buttons, holes and the like stayed where the maker put them. All other parts, all tracks and all copper areas were taken off and made anew. Home folders were cut from file paths, and a note of the change stands in the board's title block.

The maker has nothing to do with boardman and hasn't looked at these versions. They come as they are, without any warranty.
