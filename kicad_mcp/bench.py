"""`python -m kicad_mcp.bench`: the command stays here, the test bench is in sim/bench.py."""
if __name__ == "__main__":
    import sys
    from .sim.bench import main
    sys.exit(main())
