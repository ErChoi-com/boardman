# FPGA computer, placed by Claude

The circuit of the [FPGA computer](https://github.com/ErChoi-com/boardman/tree/main/examples/fpga-computer) in boardman's examples, with its parts placed anew.

72.1 x 50.1 mm, 8 copper layers, 184 parts. Never built.

| Version | Open connections | Rule errors | Track | Vias | Time |
|---|---:|---:|---:|---:|---:|
| [Claude with boardman](agent/) | 0 | 0 | 3,346 mm | 526 | 85 min |
| [boardman alone](alone/) | 1 | 3 | 3,508 mm | 570 | 32 min |

Counted by KiCad 10.0.9 with the copper areas filled afresh. Every rule error counts, also those that the maker's own parts bring along.

The same circuit with its parts placed step by step for the example, routed by the same router, also ended at 0 open connections and 0 errors, with 3,732 mm of track.

Claude missed two distance limits: the protection chips of USB-C and HDMI stand 22.7 and 14.7 mm from their plugs, 10 mm is wanted.

**Claude with boardman**

![FPGA computer, placed by Claude: the tracks by Claude with boardman](agent.png)

**boardman alone**

![FPGA computer, placed by Claude: the tracks by boardman alone](alone.png)

Orange is the front, blue the back, green the layers between. Copper areas are left out, so that the tracks show.

## Whose design it is

boardman's own design, under the [MIT licence](https://github.com/ErChoi-com/boardman/blob/main/LICENSE) of boardman.
