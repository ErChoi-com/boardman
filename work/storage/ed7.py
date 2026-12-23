import sys; sys.path.insert(0,'/tmp/claude-0/s/507577342354/scratchpad/storage'); from sub import *
sub('kicad_mcp/checkpoints.py',('''    for rel in st["changed"] + st["removed_since"]:
        dst = pd / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(cp / "files" / rel, dst)
    for rel in st["added_since"]:
        (pd / rel).unlink()
    forget()  # boards cached by path: drop them, the files changed under them
''','''    back, gone = st["changed"] + st["removed_since"], st["added_since"]
    with storage.transaction(), storage.external(*(pd / rel for rel in back + gone), follow=False):
        for rel in back:
            dst = pd / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(cp / "files" / rel, dst)
        for rel in gone:
            (pd / rel).unlink()
    forget()  # boards cached by path: drop them, the files changed under them
    drop_boards({pd / rel for rel in [*man["files"], *gone] if rel.endswith(".kicad_pcb")})  # and their settings
'''))
sub('kicad_mcp/pcb_more.py',('''    p.write_bytes((json.dumps(d, indent=2, ensure_ascii=False) + "\\n").encode("utf-8"))
''','''    storage.write_text(p, json.dumps(d, indent=2, ensure_ascii=False) + "\\n")
'''))
sub('kicad_mcp/drawing_sheet.py',('''    tmp = pro.with_suffix(".kicad_pro.tmp")
    tmp.write_text(json.dumps(data, indent=2) + "\\n", encoding="utf-8")
    os.replace(tmp, pro)
''','''    storage.write_text(pro, json.dumps(data, indent=2) + "\\n")
'''))
sub('kicad_mcp/sch_graphics_variants.py',('''    pro.write_text(json.dumps(d, indent=2) + "\\n", encoding="utf-8")
''','''    storage.write_text(pro, json.dumps(d, indent=2) + "\\n")
'''))
sub('kicad_mcp/sch_project_more.py',('''    pro.write_text(json.dumps(data, indent=2) + ("\\n" if raw.endswith("\\n") else ""), encoding="utf-8")
''','''    storage.write_text(pro, json.dumps(data, indent=2) + ("\\n" if raw.endswith("\\n") else ""))
'''))
