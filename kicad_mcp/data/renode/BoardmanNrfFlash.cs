//
// Flash, its controller (NVMC) and the settings words (UICR) of Nordic's chips: writes only clear bits, erasing takes whole pages and its time, and nothing changes
// without the matching mode in CONFIG.
//
// The processor runs from this memory at full speed. Writes have to pass the controller, so pages are switched to access over the bus: those outside the loaded
// program always, the program's own only while writing is enabled. So one fault isn't seen: a write into the program's own pages without enabling it first.
//
using System;
using System.Collections.Generic;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.CPU;
using Antmicro.Renode.Peripherals.Memory;
using Antmicro.Renode.Peripherals.Miscellaneous;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // the controller that a memory asks about each write of the processor
    public interface INrfMemoryGuard : IPeripheral
    {
        BoardmanNrfFlash Flash { get; set; }
        bool Write(uint old, uint value, int bytes, string where, out uint kept);
    }
}

namespace Antmicro.Renode.Peripherals.Memory
{
    public class BoardmanNrfFlash : IMemory, IMapped, IMultibyteWritePeripheral
    {
        public BoardmanNrfFlash(IMachine machine, long size, INrfMemoryGuard nvmc)
        {
            this.machine = machine;
            this.nvmc = nvmc;
            nvmc.Flash = this;
            inner = new MappedMemory(machine, size);
            Fill(0, (uint)size);
            program = new bool[size / Step];
            machine.StateChanged += (_, state) =>
            {
                if(state.CurrentState == MachineStateChangedEventArgs.State.Started && !placed)
                {
                    placed = true;
                    // Renode can watch 1024 pages. In a larger memory the ones right above the program go without: what is written there skips the controller.
                    var watched = 1024 - program.Count(p => p);
                    for(var i = program.Length - 1; i >= 0 && watched > 0; i--)
                    {
                        if(!program[i])
                        {
                            Bus(i, true);
                            watched--;
                        }
                    }
                }
            };
        }

        public void OverTheBus(bool on)
        {
            if(on == bus)
            {
                return;
            }
            bus = on;
            for(var i = 0; i < program.Length; i++)
            {
                if(program[i])
                {
                    Bus(i, on);
                }
            }
        }

        private void Bus(int step, bool on)
        {
            foreach(var cpu in machine.SystemBus.GetCPUs().OfType<ICPUWithMappedMemory>())
            {
                if(on)
                {
                    cpu.SetPageAccessViaIo((ulong)step * Step);
                }
                else
                {
                    cpu.ClearPageAccessViaIo((ulong)step * Step);
                }
            }
        }

        public void Fill(uint at, uint count) => inner.WriteBytes(at, Enumerable.Repeat((byte)0xFF, (int)count).ToArray(), 0, (int)count);

        private void Put(long offset, uint value, int bytes)
        {
            if(!NrfChip.FromProcessor(machine))
            {
                inner.WriteBytes(offset, BitConverter.GetBytes(value), 0, bytes);
            }
            else if(nvmc.Write(bytes == 4 ? inner.ReadDoubleWord(offset) : 0, value, bytes, $"0x{offset:X}", out var kept))
            {
                inner.WriteBytes(offset, BitConverter.GetBytes(kept), 0, bytes);
            }
        }

        public byte ReadByte(long offset) => inner.ReadByte(offset);
        public ushort ReadWord(long offset) => inner.ReadWord(offset);
        public uint ReadDoubleWord(long offset) => inner.ReadDoubleWord(offset);
        public ulong ReadQuadWord(long offset) => inner.ReadQuadWord(offset);
        public byte[] ReadBytes(long offset, int count, IPeripheral context = null) => inner.ReadBytes(offset, count, context);
        public void WriteByte(long offset, byte value) => Put(offset, value, 1);
        public void WriteWord(long offset, ushort value) => Put(offset, value, 2);
        public void WriteDoubleWord(long offset, uint value) => Put(offset, value, 4);

        public void WriteQuadWord(long offset, ulong value)
        {
            Put(offset, (uint)value, 4);
            Put(offset + 4, (uint)(value >> 32), 4);
        }

        // the loader, or a debugger: the program
        public void WriteBytes(long offset, byte[] array, int startingIndex, int count, IPeripheral context = null)
        {
            for(var p = offset / Step; p <= (offset + count - 1) / Step; p++)
            {
                if(!program[p] && !placed)
                {
                    program[p] = true;
                }
            }
            inner.WriteBytes(offset, array, startingIndex, count, context);
        }

        public void Reset()
        {
        }

        public long Size => inner.Size;
        public IEnumerable<IMappedSegment> MappedSegments => inner.MappedSegments;

        private const int Step = 1024;
        private bool bus, placed;
        private readonly bool[] program;
        private readonly MappedMemory inner;
        private readonly IMachine machine;
        private readonly INrfMemoryGuard nvmc;
    }
}
