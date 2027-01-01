# Boards laid out by boardman

These are the 26 boards from [boardman](https://github.com/ErChoi-com/boardman)'s tests: what it did with other people's designs, and a few of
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
| <a href="boards/test-tube-photometer/"><img src="boards/test-tube-photometer/boardman.png" width="98" alt="Test tube photometer"></a> | **[Test tube photometer](boards/test-tube-photometer/)**<br>Arduino Nano board for measuring cells<br>34 x 59 mm, 2 layers, 40 connections<br>by vektorious, CC BY-SA 4.0 | 0 / 0 | 0 / 0 | 0 / 4 |
| <a href="boards/anavi-light-controller/"><img src="boards/anavi-light-controller/boardman.png" width="170" alt="ANAVI Light Controller"></a> | **[ANAVI Light Controller](boards/anavi-light-controller/)**<br>12 V RGB LED strip controller<br>75 x 41 mm, 2 layers, 45 connections<br>by ANAVI Technology, CC BY-SA 4.0 | 0 / 0 | 0 / 0 | 0 / 2 |
| <a href="boards/nodemcu/"><img src="boards/nodemcu/boardman.png" width="93" alt="NodeMCU CO2"></a> | **[NodeMCU CO2](boards/nodemcu/)**<br>CO2 sensor board for a NodeMCU<br>27 x 49 mm, 2 layers, 47 connections<br>by nerdyscout, CERN-OHL 1.2 | 0 / 0 | 0 / 0 | 1 / 2 |
| <a href="boards/usbi2c01/"><img src="boards/usbi2c01/boardman.png" width="127" alt="USBI2C01"></a> | **[USBI2C01](boards/usbi2c01/)**<br>USB to I2C converter<br>30 x 40 mm, 2 layers, 53 connections<br>by MLAB, GPL-3.0 | 0 / 0 | 0 / 0 | 1 / 5 |
| <a href="boards/hawk/"><img src="boards/hawk/boardman.png" width="170" alt="Hawk"></a> | **[Hawk](boards/hawk/)**<br>Xbox Live Communicator, made anew<br>41 x 41 mm, 2 layers, 67 connections<br>by Ryan Wendland, MIT | 0 / 0 | 0 / 0 | 1 / 7 |
| <a href="boards/aquarius/"><img src="boards/aquarius/boardman.png" width="105" alt="Aquarius"></a> | **[Aquarius](boards/aquarius/)**<br>A portrait as a circuit board, with LED stars<br>74 x 120 mm, 2 layers, 110 connections<br>by Lincoln Uehara, MIT | 0 / 0 | 0 / 0 | 1 / 13 |
| <a href="boards/the-open-book/"><img src="boards/the-open-book/boardman.png" width="126" alt="The Open Book"></a> | **[The Open Book](boards/the-open-book/)**<br>E-book reader to solder yourself<br>85 x 115 mm, 2 layers, 115 connections<br>by Joey Castillo, CC BY-SA 4.0 | 0 / 20 | 3 / 0 | 0 / 48 |
| <a href="boards/easy-pdk-programmer-hardware/"><img src="boards/easy-pdk-programmer-hardware/boardman.png" width="38" alt="Easy PDK adapter"></a> | **[Easy PDK adapter](boards/easy-pdk-programmer-hardware/)**<br>Adapter for programming small chips<br>27 x 118 mm, 2 layers, 124 connections<br>by free-pdk, CC BY-SA 4.0 | 0 / 0 | 0 / 0 | 0 / 0 |
| <a href="boards/otter-iron/"><img src="boards/otter-iron/boardman.png" width="170" alt="Otter-Iron"></a> | **[Otter-Iron](boards/otter-iron/)**<br>New electronics for a TS100 soldering iron<br>84 x 10 mm, 4 layers, 129 connections<br>by Jana-Marie, GPL-3.0 | 2 / 0 | 1 / 0 | 12 / 9 |
| <a href="boards/usbee32-s2/"><img src="boards/usbee32-s2/boardman.png" width="70" alt="USBee32-S2"></a> | **[USBee32-S2](boards/usbee32-s2/)**<br>ESP32-S2 board with USB-A and USB-C<br>28 x 68 mm, 4 layers, 140 connections<br>by dhairyashah1, MIT | 0 / 0 | 6 / 0 | 0 / 0 |
| <a href="boards/pslab-hardware/"><img src="boards/pslab-hardware/boardman.png" width="170" alt="PSLab"></a> | **[PSLab](boards/pslab-hardware/)**<br>Pocket science lab<br>99 x 53 mm, 4 layers, 446 connections<br>by FOSSASIA, Apache 2.0 | 0 / 0 | 0 / 0 | 8 / 0 |
| <a href="boards/usbarmory/"><img src="boards/usbarmory/boardman.png" width="170" alt="USB armory Mk II LAN"></a> | **[USB armory Mk II LAN](boards/usbarmory/)**<br>A secure computer as a USB stick<br>76 x 20 mm, 6 layers, 451 connections<br>by USB armory authors, CERN-OHL-S 2.0 | 51 / 0 | out of time | 31 / 4 |
| <a href="boards/unifying-pcb/"><img src="boards/unifying-pcb/boardman.png" width="170" alt="Balthazar Unifying PCB"></a> | **[Balthazar Unifying PCB](boards/unifying-pcb/)**<br>Main board of an open laptop<br>121 x 79 mm, 4 layers, 482 connections<br>by Balthazar, CERN-OHL-S 2.0 | 0 / 0 | out of time | 1 / 10 |
| <a href="boards/glasgow/"><img src="boards/glasgow/boardman.png" width="170" alt="Glasgow Interface Explorer"></a> | **[Glasgow Interface Explorer](boards/glasgow/)**<br>Tool for talking to other electronics<br>80 x 49 mm, 4 layers, 745 connections<br>by Glasgow contributors, Apache 2.0 | 87 / 0 | out of time | 111 / 0 |

"Out of time" means that boardman had no finished file after 30 minutes. For the USB armory and Glasgow, the two it still doesn't finish, this is the
best of its later tries.

## Parts and tracks

Plugs, buttons and holes stay where the maker put them. Everything else is taken off the board, placed anew and routed. In one version boardman works
alone, in the other Claude uses boardman's tools and looks at the result between the steps, for one to three hours.

The first five had never been used to improve how boardman places parts; two of them, CM5 MINIMA and Tiny Tapeout, had been used for its router.
The last three had been used for placing.

| &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp; | Board | Claude with boardman | boardman alone |
|---|---|:---:|:---:|
| <a href="boards/cm5/"><img src="boards/cm5/agent.png" width="162" alt="CM5 MINIMA"></a> | **[CM5 MINIMA](boards/cm5/)**<br>Carrier for a Raspberry Pi Compute Module 5<br>61 x 64 mm, 6 layers, 84 parts<br>by Pierluigi Colangeli, CERN-OHL-S 2.0 | 0 / 4 | 1 / 16 |
| <a href="boards/mixer/"><img src="boards/mixer/agent.png" width="168" alt="Multichannel mixer"></a> | **[Multichannel mixer](boards/mixer/)**<br>Audio mixer with a strip for each channel<br>110 x 111 mm, 2 layers, 114 parts<br>by KiCad demo, CC BY-SA 4.0 | 0 / 0 | 0 / 0 |
| <a href="boards/coldfire/"><img src="boards/coldfire/agent.png" width="170" alt="ColdFire 5213 kit"></a> | **[ColdFire 5213 kit](boards/coldfire/)**<br>Development kit with a ColdFire chip<br>158 x 92 mm, 4 layers, 160 parts<br>by KiCad demo, CC BY-SA 4.0 | 0 / 0 | 9 / 0 |
| <a href="boards/openair/"><img src="boards/openair/agent.png" width="170" alt="AirGradient Open Air Max"></a> | **[AirGradient Open Air Max](boards/openair/)**<br>Outdoor air quality monitor<br>100 x 72 mm, 4 layers, 204 parts<br>by AirGradient, CC BY-SA 4.0 | 0 / 4 | 54 / 33 |
| <a href="boards/tapeout/"><img src="boards/tapeout/agent.png" width="170" alt="Tiny Tapeout demo board"></a> | **[Tiny Tapeout demo board](boards/tapeout/)**<br>Carrier for Tiny Tapeout chips<br>105 x 81 mm, 4 layers, 299 parts<br>by Pat Deegan, Apache 2.0 | 0 / 12 | 158 / 16 |
| <a href="boards/sonde/"><img src="boards/sonde/alone.png" width="170" alt="Xilinx probe"></a> | **[Xilinx probe](boards/sonde/)**<br>Parallel cable for programming chips<br>81 x 43 mm, 2 layers, 25 parts<br>by KiCad demo, CC BY-SA 4.0 | - | 0 / 1 |
| <a href="boards/pic/"><img src="boards/pic/alone.png" width="170" alt="PIC programmer"></a> | **[PIC programmer](boards/pic/)**<br>Serial programmer for PIC chips<br>160 x 99 mm, 2 layers, 63 parts<br>by KiCad demo, CC BY-SA 4.0 | - | 0 / 0 |
| <a href="boards/hierarchy/"><img src="boards/hierarchy/alone.png" width="170" alt="Piezo driver"></a> | **[Piezo driver](boards/hierarchy/)**<br>High-voltage amplifier, two channels<br>101 x 80 mm, 2 layers, 68 parts<br>by KiCad demo, CC BY-SA 4.0 | - | 0 / 0 |

## boardman's own designs

| &nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;&nbsp; | Board | Claude with boardman | boardman alone |
|---|---|:---:|:---:|
| <a href="boards/sense/"><img src="boards/sense/alone.png" width="170" alt="Sensor board"></a> | **[Sensor board](boards/sense/)**<br>Small sensor board with USB<br>40 x 30 mm, 2 layers, 30 parts | - | 0 / 0 |
| <a href="boards/rover/"><img src="boards/rover/alone.png" width="170" alt="Rover"></a> | **[Rover](boards/rover/)**<br>Controller for a robot with two motors<br>60 x 45 mm, 2 layers, 46 parts | - | 0 / 0 |
| <a href="boards/flight-controller/"><img src="boards/flight-controller/boardman.png" width="170" alt="Flight controller, new tracks"></a> | **[Flight controller, new tracks](boards/flight-controller/)**<br>Drone controller, parts on both sides<br>36 x 36 mm, 6 layers, 158 parts | - | 0 / 0<br>tracks only |
| <a href="boards/fpga-computer/"><img src="boards/fpga-computer/agent.png" width="170" alt="FPGA computer, placed by Claude"></a> | **[FPGA computer, placed by Claude](boards/fpga-computer/)**<br>Small computer with an FPGA, HDMI and memory<br>72 x 50 mm, 8 layers, 184 parts | 0 / 0 | 1 / 3 |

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
