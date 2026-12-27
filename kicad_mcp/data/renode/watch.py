# Ends this Renode when the process that started it is gone, however that ended. OWNER: its process id.
import clr
clr.AddReference('System.Diagnostics.Process')
from System import Environment
from System.Diagnostics import Process
from System.Threading import Thread, ThreadStart
_owner = Process.GetProcessById(OWNER)


def _owner_gone():
    _owner.WaitForExit()
    Environment.Exit(3)


_watch = Thread(ThreadStart(_owner_gone))
_watch.IsBackground = True
_watch.Start()
