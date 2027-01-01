# AirGradient Open Air Max

The board of an outdoor air quality monitor.

99.5 x 72.1 mm, 4 copper layers, 204 parts. Never built.

| Version | Open connections | Rule errors | Track | Vias | Time |
|---|---:|---:|---:|---:|---:|
| [Claude with boardman](agent/) | 0 | 4 | 3,130 mm | 421 | 90 min |
| [boardman alone](alone/) | 54 | 33 | 2,121 mm | 323 | 17 min |

Counted by KiCad 10.0.9 with the copper areas filled afresh. Every rule error counts, also those that the maker's own parts bring along.

Not a like for like comparison: Claude made the smallest hole that the board allows smaller, from 0.508 to 0.3 mm, and mended some of the parts' drawings and the nets of three pads.

The 4 errors of Claude's version are a fuse that the maker drew in copper. 48 of the 54 connections left open by boardman alone belong to a second ground that it didn't pour then.

Claude's version misses 3 of boardman's own limits for how far parts may stand apart, mostly capacitors from their chips.

For comparison, the maker's own placement routed by the same router ended at 48 open connections and 31 rule errors. The maker's own finished board has all its tracks; this only says how far boardman's router gets.

**Claude with boardman**

![AirGradient Open Air Max: the tracks by Claude with boardman](agent.png)

**boardman alone**

![AirGradient Open Air Max: the tracks by boardman alone](alone.png)

Orange is the front, blue the back, green the layers between. Copper areas are left out, so that the tracks show.

## Whose design it is

- **Made by:** AirGradient; this copy comes with KiCad's demo designs
- **Original:** [KiCad 10.0.9, demos/openair-max/One-Air-Max.kicad_pcb](https://gitlab.com/kicad/code/kicad/-/blob/10.0.9/demos/openair-max/One-Air-Max.kicad_pcb)
- **Licence:** Creative Commons Attribution-ShareAlike 4.0 (CC BY-SA 4.0), the text is in [LICENSE.txt](LICENSE.txt). The design's own folder holds it.
- **These changed versions** are under the same licence and are found at https://github.com/ErChoi-com/boardman/tree/boards/boards/openair
- **Changed on 29 December 2026:** plugs, buttons, holes and the like stayed where the maker put them. All other parts, all tracks and all copper areas were taken off and made anew. Home folders were cut from file paths, and a note of the change stands in the board's title block.

The maker has nothing to do with boardman and hasn't looked at these versions. They come as they are, without any warranty.
