import sys,runpy; sys.path[:0]=["/repo","/repo/tests"]; sys.dont_write_bytecode=True; sys.argv=["run_tests.py"]+sys.argv[1:]; runpy.run_path("/repo/tests/run_tests.py",run_name="__main__")
