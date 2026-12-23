import shutil,subprocess,sys,os
M=[
('ok',None,None,None),
('rollback_silent','storage.py','    elif problems:\n        raise RollbackError','    elif False:\n        raise RollbackError'),
('restore_stops','storage.py','            problems.append(f"{p}: {why}"','            todo.clear(); todo.append(p); problems.append(f"{p}: {why}"'),
('no_ctrl_c','storage.py','    except BaseException as e:\n        _close(tx, True, e)','    except KeyboardInterrupt:\n        _OPEN.pop(); raise\n    except BaseException as e:\n        _close(tx, True, e)'),
('drc_norecord','cli_tools.py','        written += [','        _ = ['),
('worker_ignores','_fill_worker.py','sys.exit(','print('),
('no_readonly','storage.py','if old and mode is None and not os.access','if False and not os.access'),
('no_prl','app.py','with storage.external(p, pro, p.with_suffix(".kicad_prl"))','with storage.external(p, pro)'),
('unload','app.py','                sm.SaveProjectAs(str(Path(td) / "dropped.kicad_pro"), project)','                sm.UnloadProject(project, False)'),
('overwrite_newer','storage.py','    if f.foreign or not _same(now, f.last):','    if False:'),
('undo_unchanged','storage.py','or f.last is _UNWRITTEN:','and False:'),
('prl_left','kicad/cli.py','            with _prl_kept(args):','            with contextlib.nullcontext():'),
('prl_no_count','kicad/cli.py','                if _PRL[p][0]:\n','                if False:\n'),
('trailing','sexpr.py','if len(out) != 1 or','if len(out) < 1 or'),
('panel','panelize.py','if not pcbnew.SaveBoard(str(out), pb, True):','if pcbnew.SaveBoard(str(out), pb, True) is None:'),
('libcache','schematic.py','the cache."""\n    _lib_text.cache_clear()','the cache."""'),
('eol','storage.py','newline = "\\r\\n" if b"\\r\\n" in','newline = "\\n" if b"\\r\\n" in'),
('no_inplace','storage.py','if not old or e.errno not in','if True or e.errno not in'),
('leak_tool','app.py','                    drop_boards([p for p in _USED if _settings_changed(p)])\n',''),
('backups_left','storage.py','        shutil.rmtree(tx.dir, ignore_errors=True)','        pass'),
('dru_direct','rules.py','storage.write_text(dru, text)','dru.write_text(text)'),
]
for i,(n,f,a,b) in enumerate(M):
    if i%int(sys.argv[2])!=int(sys.argv[1]): continue
    d='/tmp/m/'+n; shutil.rmtree('/tmp/m',ignore_errors=True); os.makedirs(d); shutil.copytree('/repo/kicad_mcp',d+'/kicad_mcp'); shutil.copytree('/repo/tests',d+'/tests')
    for x in os.listdir('/repo'):
        if os.path.isfile('/repo/'+x): shutil.copy('/repo/'+x,d)
    os.system('chmod -R a+rX /tmp/m')
    if f:
        p=d+'/kicad_mcp/'+f; s=open(p).read()
        if s.count(a)!=1: print(n,'PATTERN',s.count(a),flush=True); continue
        open(p,'w').write(s.replace(a,b))
    r=subprocess.run([sys.executable,'tests/run_tests.py','test_storage'],cwd=d,capture_output=True,text=True,timeout=900)
    print(f'{n:16}',[l.split('::')[1].split()[0] for l in r.stdout.splitlines() if l.startswith('FAIL')] or ('all pass' if 'passed' in r.stdout else r.stdout[-300:]+r.stderr[-300:]),flush=True)
