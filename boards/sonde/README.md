# Xilinx probe

A programming cable for Xilinx chips, one of KiCad's demo designs.

80.6 x 43.4 mm, 2 copper layers, 25 parts. Never built.

| Version | Open connections | Rule errors | Track | Vias | Time |
|---|---:|---:|---:|---:|---:|
| [boardman alone](alone/) | 0 | 1 | 623 mm | 8 | 0.8 min |

Counted by KiCad 10.0.9 with the copper areas filled afresh. Every rule error counts, also those that the maker's own parts bring along.

The one error is the board's own words in copper, 0.28 mm from the edge where 0.3 is asked.

This board was used while boardman's placing was being improved, so it is no test of a board it had never met.

**boardman alone**

![Xilinx probe: the tracks by boardman alone](alone.png)

Orange is the front, blue the back, green the layers between. Copper areas are left out, so that the tracks show.

## Whose design it is

- **Made by:** the KiCad project
- **Original:** [KiCad 10.0.9, demos/sonde xilinx/sonde xilinx.kicad_pcb](https://gitlab.com/kicad/code/kicad/-/blob/10.0.9/demos/sonde%20xilinx/sonde%20xilinx.kicad_pcb)
- **Licence:** Creative Commons Attribution-ShareAlike 4.0 (CC BY-SA 4.0), the text is in [LICENSE.txt](LICENSE.txt). KiCad's [LICENSE.README](https://gitlab.com/kicad/code/kicad/-/blob/10.0.9/LICENSE.README) says so for all its demo designs.
- **These changed versions** are under the same licence and are found at https://github.com/ErChoi-com/boardman/tree/boards/boards/sonde
- **Changed on 29 December 2026:** plugs, buttons, holes and the like stayed where the maker put them. All other parts, all tracks and all copper areas were taken off and made anew. Home folders were cut from file paths, and a note of the change stands in the board's title block.

The maker has nothing to do with boardman and hasn't looked at these versions. They come as they are, without any warranty.
