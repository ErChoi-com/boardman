# ColdFire 5213 kit

A development kit for a ColdFire 5213 processor, one of KiCad's demo designs.

157.9 x 91.8 mm, 4 copper layers, 160 parts. Never built.

| Version | Open connections | Rule errors | Track | Vias | Time |
|---|---:|---:|---:|---:|---:|
| [Claude with boardman](agent/) | 0 | 0 | 7,291 mm | 540 | 155 min |
| [boardman alone](alone/) | 9 | 0 | 7,199 mm | 556 | 33 min |

Counted by KiCad 10.0.9 with the copper areas filled afresh. Every rule error counts, also those that the maker's own parts bring along.

Claude raised two clearances. boardman alone ran into its time limit in every try.

Claude's version misses 9 of boardman's own limits for how far parts may stand apart, mostly capacitors from their chips.

For comparison, the maker's own placement routed by the same router ended at 8 open connections and 0 rule errors. The maker's own finished board has all its tracks; this only says how far boardman's router gets.

**Claude with boardman**

![ColdFire 5213 kit: the tracks by Claude with boardman](agent.png)

**boardman alone**

![ColdFire 5213 kit: the tracks by boardman alone](alone.png)

Orange is the front, blue the back, green the layers between. Copper areas are left out, so that the tracks show.

## Whose design it is

- **Made by:** the KiCad project
- **Original:** [KiCad 10.0.9, demos/kit-dev-coldfire-xilinx_5213/kit-dev-coldfire-xilinx_5213.kicad_pcb](https://gitlab.com/kicad/code/kicad/-/blob/10.0.9/demos/kit-dev-coldfire-xilinx_5213/kit-dev-coldfire-xilinx_5213.kicad_pcb)
- **Licence:** Creative Commons Attribution-ShareAlike 4.0 (CC BY-SA 4.0), the text is in [LICENSE.txt](LICENSE.txt). KiCad's [LICENSE.README](https://gitlab.com/kicad/code/kicad/-/blob/10.0.9/LICENSE.README) says so for all its demo designs.
- **These changed versions** are under the same licence and are found at https://github.com/ErChoi-com/boardman/tree/boards/boards/coldfire
- **Changed on 29 December 2026:** plugs, buttons, holes and the like stayed where the maker put them. All other parts, all tracks and all copper areas were taken off and made anew. Home folders were cut from file paths, and a note of the change stands in the board's title block.

The maker has nothing to do with boardman and hasn't looked at these versions. They come as they are, without any warranty.
