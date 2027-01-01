# The Open Book

The main board of an open e-book reader, the Abridged Edition of 2022.

85.1 x 115.1 mm, 2 copper layers, 73 parts. Never built.

| Version | Open connections | Rule errors | Track | Vias | Time |
|---|---:|---:|---:|---:|---:|
| [boardman](boardman/) | 0 | 20 | 2,716 mm | 92 | 2.2 min |
| [Freerouting 2.6.0](freerouting/) | 0 | 48 | 3,064 mm | 111 | 4.9 min |

Counted by KiCad 10.0.9 with the copper areas filled afresh. Rule errors that were on the board before any track was laid, and faults of a part's own drawing, are left out for both alike.

All connected. boardman's 20 rule errors are all places where one opening in the solder mask lays two connections bare.

**boardman**

![The Open Book: the tracks by boardman](boardman.png)

**Freerouting 2.6.0**

![The Open Book: the tracks by Freerouting 2.6.0](freerouting.png)

Orange is the front, blue the back, green the layers between. Copper areas are left out, so that the tracks show.

## Whose design it is

- **Made by:** Joey Castillo (Oddly Specific Objects)
- **Original:** [joeycastillo/The-Open-Book, OSO-BOOK-B1/OSO-BOOK-B1.kicad_pcb, commit 6bb483f92e](https://github.com/joeycastillo/The-Open-Book/blob/6bb483f92e58f4b75d8fcfc72c7c8022f19fe40b/OSO-BOOK-B1/OSO-BOOK-B1.kicad_pcb)
- **Licence:** Creative Commons Attribution-ShareAlike 4.0 (CC BY-SA 4.0), the text is in [LICENSE.txt](LICENSE.txt). The project's LICENSE.md holds it.
- **These changed versions** are under the same licence and are found at https://github.com/ErChoi-com/boardman/tree/boards/boards/the-open-book
- **Changed on 29 December 2026:** all tracks and vias were taken off and laid anew, by boardman's router in one version and by Freerouting in the other. Parts, outline and copper areas are the maker's. KiCad's default levels for rule checks replace the project's own, home folders were cut from file paths, and a note of the change stands in the board's title block.

The maker has nothing to do with boardman and hasn't looked at these versions. They come as they are, without any warranty.
