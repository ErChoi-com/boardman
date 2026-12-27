# Loaded once into each Renode that renode_session.py drives (IronPython 2.7, in the monitor's Python scope).
# Python here prints one line per answer, 'TW' and JSON. `monitor` is Renode's; hooks reach these functions through `sys`.
import clr
import json
import re
import sys
import time
from System import Action, Convert, Enum
from System.Reflection import BindingFlags
from Antmicro.Renode.Core import EmulationManager
from Antmicro.Renode.Peripherals.CPU import CpuAddressHook
from Antmicro.Renode.Peripherals.UART import IUART
from Antmicro.Renode.Time import TimeInterval, TimeStamp

_tw_machines = {}       # name -> Machine
_tw_uart = {}           # 'machine.uart' -> the characters since the last answer
_tw_taps = []           # what listens on the serial ports: (uart, listener)
_tw_wait = {}           # 'machine.uart' -> [[bytes waited for, the last ones heard, which wait it is]]
_tw_stops = []          # why the run in progress stops: [what, id, machine, more]
_tw_here = {}           # breakpoint id -> [processor, its PC and the instructions it had run when that was set]
_tw_hooks = {}          # breakpoint id -> what takes it away again


def _tw_say(value):
    print('TW' + json.dumps(value))


def _tw_emulation():
    return EmulationManager.Instance.CurrentEmulation


def _tw_now():
    return _tw_emulation().MasterTimeSource.ElapsedVirtualTime.TotalSeconds


def _tw_cpu(machine, cpu):
    return _tw_machines[machine]['sysbus.' + cpu]


def _tw_stop(what, ident, machine, more=None, at_once=True):
    _tw_stops.append([what, ident, machine, more])
    _tw_machines[machine].PauseAndRequestEmulationPause(at_once)


def _tw_add(name):
    m = monitor.Machine
    _tw_machines[name] = m
    _tw_listen(name)
    _tw_say([[m.GetLocalName(c), str(c.Architecture), str(c.Model)] for c in m.SystemBus.GetCPUs()])


def _tw_listen(name):
    m = _tw_machines[name]
    for u in m.GetPeripheralsOfType[IUART]():
        key = name + '.' + m.GetLocalName(u)
        if key not in _tw_uart:
            _tw_uart[key] = []
        tap = _tw_tap(name, key)
        u.CharReceived += tap
        _tw_taps.append((u, tap))


def _tw_deaf():
    # nothing of ours may hang on the machines while Renode writes them to a snapshot
    for u, tap in _tw_taps:
        u.CharReceived -= tap
    del _tw_taps[:]


def _tw_loaded():
    # after a snapshot was loaded: the machines are new objects
    e = _tw_emulation()
    del _tw_taps[:]
    _tw_hooks.clear()
    for m in e.Machines:
        name = str(e[m])
        if name in _tw_machines:
            _tw_machines[name] = m
            _tw_listen(name)
    _tw_state()


def _tw_tap(name, key):
    def heard(c):
        _tw_uart[key].append(int(c))
        for w in _tw_wait.get(key, ()):
            w[1] = (w[1] + [int(c)])[-len(w[0]):]
            if w[1] == w[0]:
                _tw_stop('uart', key, name, w[2])
    return heard


def _tw_run(seconds, wall, waits):
    del _tw_stops[:]
    _tw_wait.clear()
    for n, (key, codes) in enumerate(waits):
        _tw_wait.setdefault(key, []).append([codes, [], n])
    source = _tw_emulation().MasterTimeSource
    first = sorted(_tw_machines)[0]

    def ended(t):
        _tw_stops.append(['time', None, None, None])
        _tw_machines[first].PauseAndRequestEmulationPause(False)
    at = source.ExecuteInSyncedState(Action[TimeStamp](ended), TimeStamp(source.ElapsedVirtualTime + TimeInterval.FromSeconds(seconds), source.Domain))
    paused = _tw_emulation().GetStartedStateChangedEvent(False, True)
    _tw_emulation().StartAll()
    in_time = paused.WaitOne(int(wall * 1000))
    if _tw_emulation().IsStarted:
        _tw_emulation().PauseAll()
    if not [s for s in _tw_stops if s[0] == 'time']:
        source.CancelActionToExecuteInSyncedState(at)
    if not in_time and not _tw_stops:
        _tw_stops.append(['wall', None, None, None])
    _tw_wait.clear()
    _tw_state()


def _tw_state():
    uart = {}
    for k in _tw_uart:
        if _tw_uart[k]:
            uart[k] = ''.join(['%02x' % c for c in _tw_uart[k]])
            _tw_uart[k][:] = []
    pcs = {}
    for name in _tw_machines:
        for c in _tw_machines[name].SystemBus.GetCPUs():
            pcs[name + '.' + _tw_machines[name].GetLocalName(c)] = [int(c.PC.RawValue), bool(getattr(c, 'IsHalted', False))]
    _tw_say({'t': _tw_now(), 'stops': _tw_stops, 'uart': uart, 'pc': pcs})


def _tw_break(ident, machine, cpu, address, below=None):
    # below: only when the stack is no deeper than this, for a step over a call that may call itself
    c = _tw_cpu(machine, cpu)
    _tw_here[ident] = [c, int(c.PC.RawValue), int(c.ExecutedInstructions)]

    def hit(who, at):
        if _tw_just_here(ident):
            return
        if below is None or int(who.SP.RawValue) >= below:
            _tw_stop('breakpoint', ident, machine, None)
    hook = CpuAddressHook(hit)
    c.AddHook(address, hook)
    _tw_hooks[ident] = lambda: c.RemoveHook(address, hook)


def _tw_just_here(ident):
    # a breakpoint set on the instruction that the processor stands on: it stopped here already
    c, pc, count = _tw_here.pop(ident, (None, 0, 0))
    return c is not None and int(c.PC.RawValue) == pc and int(c.ExecutedInstructions) <= count + 1


def _tw_watching(ident, machine, cpu):
    c = _tw_cpu(machine, cpu)
    _tw_here[ident] = [c, int(c.PC.RawValue), int(c.ExecutedInstructions)]


def _tw_unbreak(ident):
    if ident in _tw_hooks:
        _tw_hooks.pop(ident)()


def _tw_watched(ident, machine, cpu, address, value):
    if _tw_just_here(ident):
        return
    # not at once: that leaves the instruction before its write reaches memory
    _tw_stop('watch', ident, machine, [int(address), int(value)], False)


sys.tw_watched = _tw_watched


def _tw_registers_of(p):
    # the registers a peripheral's own C# names: its nested enums called ...Registers
    t, out = clr.GetClrType(type(p)), {}
    while t is not None:
        for n in t.GetNestedTypes(BindingFlags.NonPublic | BindingFlags.Public):
            if n.IsEnum and 'Register' in n.Name:
                for v in Enum.GetValues(n):
                    out[str(v)] = int(Convert.ToInt64(v))
        t = t.BaseType
    return out


def _tw_peripherals(machine):
    m, out = _tw_machines[machine], {}
    for r in m.SystemBus.GetRegisteredPeripherals():
        name = m.GetLocalName(r.Peripheral)
        point = r.RegistrationPoint
        at = getattr(point, 'Range', None)
        if name not in out:
            out[name] = {'type': clr.GetClrType(type(r.Peripheral)).Name, 'at': int(at.StartAddress) if at else None,
                         'size': int(at.Size) if at else None}
    _tw_say(out)


def _tw_describe(machine, name):
    _tw_say(_tw_registers_of(_tw_machines[machine]['sysbus.' + name]))


def _tw_type(machine, uart, codes):
    u = _tw_machines[machine]['sysbus.' + uart]
    for c in codes:
        u.WriteChar(c)


def _tw_properties(machine, path):
    # the numbers and switches a sensor or a chip model lets one set
    p, out = _tw_machines[machine][path], {}
    for q in clr.GetClrType(type(p)).GetProperties():
        if q.CanWrite and q.GetSetMethod() is not None and q.PropertyType.Name in ('Decimal', 'Double', 'Single', 'Int32', 'UInt32', 'Int16', 'UInt16', 'Byte', 'Boolean'):
            try:
                out[q.Name] = str(q.GetValue(p, None))
            except Exception:
                pass
    _tw_say(out)
