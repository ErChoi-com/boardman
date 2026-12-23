R="python3 -u /repo/tests/run_tests.py"
$R families; $R quality_xref; $R tool_; $R registration; $R copper_hints; $R specctra
rm -rf /tmp/r; cp -r /repo /tmp/r; cd /tmp/r   # the old way back in: families made at import
sed -i 's/^        collect()$/        pass/' kicad_mcp/app.py; sed -i 's/ tool_profiles, explore_pcb/ tool_profiles, families, explore_pcb/' kicad_mcp/__init__.py; printf '\n\ncollect()\n' >> kicad_mcp/families.py
echo OLD WAY; python3 -u tests/run_tests.py test_families -k famil
