# Tiny Tapeout demo board

The demo board for chips made through Tiny Tapeout.

104.6 x 81.1 mm, 4 copper layers, 299 parts. Never built.

| Version | Open connections | Rule errors | Track | Vias | Time |
|---|---:|---:|---:|---:|---:|
| [Claude with boardman](agent/) | 0 | 12 | 6,761 mm | 605 | 183 min |
| [boardman alone](alone/) | 158 | 16 | 5,854 mm | 449 | 59 min |

Counted by KiCad 10.0.9 with the copper areas filled afresh. Every rule error counts, also those that the maker's own parts bring along.

The 12 errors of Claude's version lie between parts that the maker placed and that were held still; the start board had them too.

boardman alone ran into its time limit in every try, and mixed up parts that share a name on this board.

Claude's version misses 12 of boardman's own limits for how far parts may stand apart, mostly capacitors from their chips.

For comparison, the maker's own placement routed by the same router ended at 14 open connections and 13 rule errors. The maker's own finished board has all its tracks; this only says how far boardman's router gets.

**Claude with boardman**

![Tiny Tapeout demo board: the tracks by Claude with boardman](agent.png)

**boardman alone**

![Tiny Tapeout demo board: the tracks by boardman alone](alone.png)

Orange is the front, blue the back, green the layers between. Copper areas are left out, so that the tracks show.

## Whose design it is

- **Made by:** Pat Deegan, Psychogenic Technologies, for [Tiny Tapeout](https://github.com/TinyTapeout/tt-demo-pcb). (C) 2023 Pat Deegan; this copy comes with KiCad's demo designs
- **Original:** [KiCad 10.0.9, demos/tiny_tapeout/tinytapeout-demo.kicad_pcb](https://gitlab.com/kicad/code/kicad/-/blob/10.0.9/demos/tiny_tapeout/tinytapeout-demo.kicad_pcb)
- **Licence:** Apache License 2.0, the text is in [LICENSE.txt](LICENSE.txt). The design's own folder holds it.
- **These changed versions** are under the same licence and are found at https://github.com/ErChoi-com/boardman/tree/boards/boards/tapeout
- **Changed on 29 December 2026:** plugs, buttons, holes and the like stayed where the maker put them. All other parts, all tracks and all copper areas were taken off and made anew. Home folders were cut from file paths, and a note of the change stands in the board's title block.

The maker has nothing to do with boardman and hasn't looked at these versions. They come as they are, without any warranty.
