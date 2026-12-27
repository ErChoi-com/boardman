"""`python -m kicad_mcp.fwsim`: the command stays here, the firmware simulators are in sim/fwsim.py."""
if __name__ == "__main__":
    import sys
    from .sim.fwsim import main
    sys.exit(main())
