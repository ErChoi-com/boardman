# Loads C# models into Renode from libraries compiled once: MODELS has, for each, the library's path and its sources', as characters'
# numbers. Renode's own `include` compiles each file anew at every start, a second or more apiece.
import os
import shutil
import sys
import System
from Antmicro.Renode.Utilities import AdHocCompiler, TypeManager


def _load_model(library, sources):
    if library in sys.tw_models:
        return                          # by another machine of this Renode
    sys.tw_models.add(library)
    if os.path.isfile(library):
        os.utime(library, None)         # the folder keeps those used last
    else:
        made = AdHocCompiler().Compile(System.Array[System.String](sources))
        part = '%s.%d' % (library, System.Diagnostics.Process.GetCurrentProcess().Id)
        try:
            shutil.copyfile(made, part)
            os.rename(part, library)
        except (OSError, IOError):      # another Renode was first, or the folder can't be written
            if not os.path.isfile(library):
                library = made
    TypeManager.Instance.ScanFile(library)


if not hasattr(sys, 'tw_models'):
    sys.tw_models = set()
for _paths in MODELS:
    _paths = [u''.join(map(unichr, _x)) for _x in _paths]
    _load_model(_paths[0], _paths[1:])
