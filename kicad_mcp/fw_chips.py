"""`python -m kicad_mcp.fw_chips`: the command stays here, the chip facts and ST's files are in sim/fw_chips.py."""
if __name__ == "__main__":
    import sys
    from .sim.fw_chips import main
    sys.exit(main())
