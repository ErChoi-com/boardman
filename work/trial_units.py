from kicad_mcp import design_check as D
for s in ("8MHz","8MHz±1%","1M","3M","10mA","18pF","4k7","1,5k","100n",3.3,"3.3V±5%","abc"):
    for nom in (None,):
        try: print(repr(s), D._want(s, nom, "x"))
        except Exception as e: print(repr(s), "refused:", type(e).__name__, str(e)[:110])
