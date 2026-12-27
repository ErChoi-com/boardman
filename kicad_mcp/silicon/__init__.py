"""Chips of the user's own: written in Verilog, described by a chip.json beside it, compiled by Verilator, and run as a part
of a board's Renode simulation or straight from Python.

description.py  reads and checks a chip.json
build.py        Verilog -> C++ (Verilator) -> a shared library with the C interface of data/silicon/harness.cpp
sim.py          that library in Python: set pins, run clocks, move SPI bytes (what a chip's own test.py uses)
renode.py       that library as a part in Renode (data/silicon/model.cs), its pins wired as the schematic has them
tools.py        the MCP tools new_own_chip and check_own_chip
All but tools.py need only the standard library. docs/own-chips.md is the user's side of it.
"""
