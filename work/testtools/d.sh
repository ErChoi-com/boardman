timeout 1200 python3 -u /repo/tests/run_tests.py test_stateful_board > /out/stateful.txt 2>&1
rm -rf /tmp/r; cp -r /repo /tmp/r; cd /tmp/r
python3 - <<'P'
p='kicad_mcp/__init__.py'; s=open(p).read(); i=s.index('from . import project'); j=s.index('\n',i); l=s[i:j]
c=l.index('  # noqa'); b=l[:c].replace(' families,',''); s=s[:i]+b+', families'+l[c:]+s[j:]; open(p,'w').write(s); print(s[i:i+60], s[i+len(b)-30:i+len(b)+14])
P
timeout 700 python3 -u /tmp/r/tests/run_tests.py quality_xref families tool_profiles tool_schemas > /out/fix1.txt 2>&1
