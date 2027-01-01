# Boards laid out by boardman

These are the <!-- count --> boards from [boardman](https://github.com/ErChoi-com/boardman)'s tests: what it did with other people's designs, and a few of
its own. Each one opens in KiCad 10.

**None of them has been built or measured.** They show how well boardman places parts and lays tracks, and where it fails. Don't order one without
checking it yourself.

Every result below is *open connections / rule errors*, counted by KiCad's own check, so 0 / 0 is a finished board. This branch stands apart from
the program, and installing boardman doesn't download it.

## Tracks only, next to Freerouting

The maker's parts stay where they are. All tracks are taken off, then boardman and [Freerouting](https://github.com/freerouting/freerouting) 2.6.0 lay
them again from the same file, each with up to 30 minutes. Both results are here to open.

The first run is the fair score, because boardman had never met these boards: on 15 boards it was ahead on 9, Freerouting on 5, and one was a draw (14 of the
15 are below). On the ten small ones boardman won 8 to 1; on the five big ones Freerouting won 4 to 1. What went wrong there was then mended and boardman ran again.
The boards here are from that second run, so its numbers flatter it. Freerouting ran once.

| &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp; | Board | boardman | boardman, first run | Freerouting |
|---|---|:---:|:---:|:---:|
<!-- routed -->

"Out of time" means that boardman had no finished file after 30 minutes. For the USB armory and Glasgow, the two it still doesn't finish, this is the
best of its later tries.

## Parts and tracks

Plugs, buttons and holes stay where the maker put them. Everything else is taken off the board, placed anew and routed. In one version boardman works
alone, in the other Claude uses boardman's tools and looks at the result between the steps, for one to three hours.

The first five had never been used to improve how boardman places parts; two of them, CM5 MINIMA and Tiny Tapeout, had been used for its router.
The last three had been used for placing.

| &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp; | Board | Claude with boardman | boardman alone |
|---|---|:---:|:---:|
<!-- placed -->

## boardman's own designs

| &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp; | Board | Claude with boardman | boardman alone |
|---|---|:---:|:---:|
<!-- own -->

Five more, with their firmware and notes, are the [examples](https://github.com/ErChoi-com/boardman/tree/main/examples) that come with boardman:
[gamepad](https://github.com/ErChoi-com/boardman/tree/main/examples/gamepad-two-stick), [NodeX-F407](https://github.com/ErChoi-com/boardman/tree/main/examples/NodeX-F407),
[flight controller](https://github.com/ErChoi-com/boardman/tree/main/examples/flight-controller), [FPGA computer](https://github.com/ErChoi-com/boardman/tree/main/examples/fpga-computer)
and [room station](https://github.com/ErChoi-com/boardman/tree/main/examples/room-station).

## Tested, but not here

- **EEZ Bench Box 3, MCU board:** its licence (TAPR) asks that changed files are emailed to the maker, and that hasn't been done. boardman ran out of time on
  it in the first run, left 5 connections open later, and Freerouting left 22 and one error.
- **StickHub:** its licence rules out most commercial use. boardman alone left 8 connections open; Claude with boardman finished it.
- **RoyalBlue54L Feather:** boardman finished no layout of it within its time limit, so there is no board to show.

## Licences

The MIT licence of boardman covers its own designs and `make.py` here ([text](LICENSE-boardman.txt)). **Every other board belongs to its maker and keeps
its maker's licence.** Each folder names the maker, links the original file, says what was changed, and holds the licence text. The makers have nothing
to do with boardman.

Is one of these yours, and something isn't right? [Open an issue](https://github.com/ErChoi-com/boardman/issues) and it will be mended or taken down.

`make.py` checks the boards, draws the pictures and writes these pages; its first lines say how to add a board.
