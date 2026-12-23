import sys; sys.path.insert(0,'/tmp/claude-0/s/507577342354/scratchpad/storage'); from sub import *
f='kicad_mcp/storage.py'
sub(f,('''        self.boards: set[str] = set()
''','''        self.boards: set[str] = set()
        self.sheets: set[Path] = set()          # schematics written here: checked at the end
'''),('''        self.boards |= inner.boards
''','''        self.boards |= inner.boards
        self.sheets |= inner.sheets
'''),('''        _replace(target, data)


def write_text''','''        _replace(target, data)
        if target.suffix == ".kicad_sch":
            _OPEN[-1].sheets.add(target)


def write_text'''),
('''            yield
        except BaseException as e:
            with _CTRL_C.waits():
                _close(tx, True, e)
''','''            yield
            if outermost:
                _check_labels(tx)
        except BaseException as e:
            with _CTRL_C.waits():
                _close(tx, True, e)
'''),('''    outer one's failure undoes them all."""
''','''    outer one's failure undoes them all.
    At the end of the outermost one a schematic that now has a point with two label names, where it had
    none, counts as a failure: a step in between may, and a pair that was there before stays editable."""
'''))
before(f,'''@contextmanager
def transaction(''','''def _check_labels(tx: _Transaction):
    for p in sorted(tx.sheets & tx.files.keys()):
        if p.exists():
            old = tx.files[p].backup
            sch_labels.refuse_new_pairs(old.read_text(encoding="utf-8") if old else "",
                                        p.read_text(encoding="utf-8"), f"this change to {p.name}")


''')
s=open('kicad_mcp/sch_project_more.py').read(); i=s.index('def rename_net('); j=s.rindex('@mcp.tool()\n',0,i); assert i-j<20
s=s[:j]+'@mcp.tool()\n@storage.transaction()\n'+s[j+12:]; open('kicad_mcp/sch_project_more.py','w').write(s)
