"""Chips of the user's own: written in Verilog, described by a chip.json beside it, compiled by Verilator, and run as a part
of a board's Renode simulation or straight from Python.

description.py  reads and checks a chip.json
build.py        Verilog -> C++ (Verilator) -> a shared library with the C interface of data/silicon/harness.cpp
sim.py          that library in Python: set pins, run clocks, move SPI bytes (what a chip's own test.py uses)
check.py        builds a chip and runs its test.py
layout.py       gates and a checked layout of it with LibreLane, and the chip's tests on the gates
fpga.py         the chip fitted to an FPGA (Yosys, nextpnr): its speed, the file to load, and what was fitted as Verilog
fpga_families.py  the FPGAs: iCE40 and ECP5, their programs, sizes and pins. Another one is another entry
renode.py       that library as a part in Renode (data/silicon/model.cs), its pins wired as the schematic has them
The MCP tools are in ../own_chips.py; docs/own-chips.md is the user's side of it.
"""
