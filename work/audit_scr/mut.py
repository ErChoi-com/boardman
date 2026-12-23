import subprocess,sys,re,time
from pathlib import Path
K=Path('/repo/kicad_mcp')
M=[
('save ignores SaveBoard False','app.py','if not pcbnew.SaveBoard(str(board_path), board):','if pcbnew.SaveBoard(str(board_path), board) is None:'),
('.kicad_pro save not checked','app.py','        _check_project_saved(pro)\n    _CACHE','    _CACHE'),
('rollback does not drop boards','storage.py','                    fn(tx.boards)','                    pass'),
('project not unloaded on rollback','app.py','            sm.UnloadProject(project, False)    # False: without saving it','            pass'),
('held boards not reattached','app.py','            if held:\n','            if False:\n'),
('tmp file left after failure','storage.py','        tmp.unlink(missing_ok=True)\n        raise','        raise'),
('mode not kept','storage.py','            os.chmod(tmp, (old','            (tmp, (old'),
('symlink replaced by file','storage.py','Path(path), Path(os.path.realpath(path))','Path(path), Path(path)'),
('recorded after the write','storage.py','    record(target)\n    _replace(target, data)','    _replace(target, data)\n    record(target)'),
('outer tx forgets inner files','storage.py','_OPEN[-1].files.setdefault(p, old)','pass'),
('outer takes inner newer state','storage.py','_OPEN[-1].files.setdefault(p, old)','_OPEN[-1].files[p] = old'),
('failed rollback reports nothing','storage.py','    if failed:\n        raise','    if False:\n        raise'),
('restore stops at first failure','storage.py','            failed.append(f"{p} ({e})")','            raise RuntimeError(f"{p} ({e})")'),
('fill does not record','routing.py','        storage.record(*(','        (lambda *a: 0)(*('),
('run_drc refill does not record','cli_tools.py','        storage.record(*(','        (lambda *a: 0)(*('),
('run_erc report not recorded','cli_tools.py','".erc.json")\n    storage.record(out)','".erc.json")'),
('no rollback on KeyboardInterrupt','storage.py','        done = not dry_run\n','        done = not dry_run\n    except KeyboardInterrupt:\n        done = True\n        raise\n'),
('parse accepts truncated','sexpr.py','    if stack:\n        raise','    if False:\n        raise'),
('open-in-KiCad check gone from write','storage.py','guard_writable(p) if stock_guard else app.check_not_open(p)','guard_writable(p) if stock_guard else None'),
('.kicad_prl not recorded by save','app.py','storage.record(p, pro, p.with_suffix(".kicad_prl"))','storage.record(p, pro)'),
('read-only file rewritten','storage.py','if old and mode is None and not os.access','if False and not os.access'),
('fill worker ignores failed save','_fill_worker.py','if not pcbnew.SaveBoard(board_path, b):','if pcbnew.SaveBoard(board_path, b) is None:'),
('pcb_apply dry: batch key kept on failure','batch.py','        _app._BATCH.update(key=None, board=None, dirty=False)','        pass'),
('non-atomic write','storage.py','                os.replace(tmp, target)\n','                target.write_bytes(data); tmp.unlink()\n'),
('no retry on busy target','storage.py','_REPLACE_WAIT_S = 5, 0.1','_REPLACE_WAIT_S = 1, 0.1'),
('library write not atomic','_libedit.py','    storage.write_text(path, text, newline="\\r\\n" if crlf else "\\n", stock_guard=True)','    guard_writable(path); path.write_text(text, encoding="utf-8", newline="\\r\\n" if crlf else "\\n")'),
]
part=int(sys.argv[1])
for i,(n,f,a,b) in enumerate(M):
    if i%2!=part: continue
    p=K/f; o=p.read_text(); 
    if o.count(a)!=1: print('??',n,o.count(a),flush=True); continue
    p.write_text(o.replace(a,b)); t=time.time()
    try:
        r=subprocess.run([sys.executable,'-m','pytest','-x','-q','-p','no:cacheprovider','--tb=line','tests/test_storage.py'],cwd='/repo',capture_output=True,text=True,timeout=200)
        x=[l for l in r.stdout.splitlines() if l.startswith('FAILED')]; v='MISSED' if r.returncode==0 else 'caught '+(x[0][:150] if x else 'rc %d %s'%(r.returncode,r.stdout[-200:]))
    except subprocess.TimeoutExpired: v='TIMEOUT'
    print(f'{i:2} {n}: {v} [{time.time()-t:.0f}s]',flush=True); p.write_text(o)
