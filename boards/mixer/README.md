# Multichannel mixer

An audio mixer, one of KiCad's demo designs.

110 x 111 mm, 2 copper layers, 114 parts. Never built.

| Version | Open connections | Rule errors | Track | Vias | Time |
|---|---:|---:|---:|---:|---:|
| [Claude with boardman](agent/) | 0 | 0 | 1,919 mm | 52 | 49 min |
| [boardman alone](alone/) | 0 | 0 | 2,356 mm | 85 | 11 min |

Counted by KiCad 10.0.9 with the copper areas filled afresh. Every rule error counts, also those that the maker's own parts bring along.

For comparison, the maker's own placement routed by the same router ended at 0 open connections and 0 rule errors. The maker's own finished board has all its tracks; this only says how far boardman's router gets.

**Claude with boardman**

![Multichannel mixer: the tracks by Claude with boardman](agent.png)

**boardman alone**

![Multichannel mixer: the tracks by boardman alone](alone.png)

Orange is the front, blue the back, green the layers between. Copper areas are left out, so that the tracks show.

## Whose design it is

- **Made by:** the KiCad project
- **Original:** [KiCad 10.0.9, demos/multichannel/multichannel_mixer.kicad_pcb](https://gitlab.com/kicad/code/kicad/-/blob/10.0.9/demos/multichannel/multichannel_mixer.kicad_pcb)
- **Licence:** Creative Commons Attribution-ShareAlike 4.0 (CC BY-SA 4.0), the text is in [LICENSE.txt](LICENSE.txt). KiCad's [LICENSE.README](https://gitlab.com/kicad/code/kicad/-/blob/10.0.9/LICENSE.README) says so for all its demo designs.
- **These changed versions** are under the same licence and are found at https://github.com/ErChoi-com/boardman/tree/boards/boards/mixer
- **Changed on 29 December 2026:** plugs, buttons, holes and the like stayed where the maker put them. All other parts, all tracks and all copper areas were taken off and made anew. Home folders were cut from file paths, and a note of the change stands in the board's title block.

The maker has nothing to do with boardman and hasn't looked at these versions. They come as they are, without any warranty.
