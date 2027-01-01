# What a Cortex-M needs once its program is loaded into Renode's machine.
from Antmicro.Renode.Hooks import CpuHooksExtensions

# An interrupt raised by an instruction just before a wfi, a wfe or a jump to itself (Renode's core sleeps there too), in one translated block
# with it, is taken by Renode's core with the order to sleep still standing: it stops at the handler's first instruction for good. So it is
# woken when it is about to sleep inside a handler at a place where the program says no such thing. As Renode's own kind of hook, a text that
# it compiles: one made here could not be saved with the machine.
SLEEPING = """
_bus = self.Bus
if isInWfi and _bus.ReadDoubleWord(0xE000ED04) & 0x1FF:
    _at = self.PC.RawValue
    if _bus.ReadWord(_at) != 0xE7FE and _bus.ReadWord(_at - 2) not in (0xBF30, 0xBF20):
        self.SetEventFlag()
        self.RequestWakeUpFromWfi()
"""


def _ready(cpu, machine):
    # Where the vector table is, Renode works out once, on the first start: after a reset of the program's own the core would read its stack
    # pointer and first address from 0. So it is told to go back to the same place.
    if not hasattr(cpu, 'InitVectorTableOffset'):
        return
    cpu.InitVectorTableOffset = machine.SystemBus.GetLookup(cpu).FirstNotNullSectionAddress
    CpuHooksExtensions.AddHookAtWfiStateChange(cpu, machine, SLEEPING)


_ready(monitor.Machine['sysbus.cpu'], monitor.Machine)
