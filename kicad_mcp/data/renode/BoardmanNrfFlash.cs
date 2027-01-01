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
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.CPU;
using Antmicro.Renode.Peripherals.IRQControllers;
using Antmicro.Renode.Peripherals.Memory;
using Antmicro.Renode.Peripherals.Miscellaneous;
using Antmicro.Renode.Time;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // the controller that a memory asks about each write of the processor
    public interface INrfMemoryGuard : IPeripheral
    {
        BoardmanNrfFlash Flash { get; set; }
        bool Write(uint old, uint value, int bytes, string where, out uint kept);
    }

    public class BoardmanNrfNvmc : NrfBlock, INrfMemoryGuard
    {
        public BoardmanNrfNvmc(IMachine machine, string data, string block = "NVMC") : base(machine, data, block)
        {
            this.machine = machine;
            page = (uint)regs.Option("page", 4096);
            regs.Reg("READY").OnRead = () => Busy ? 0u : 1;
            regs.Reg("READYNEXT").OnRead = () => Busy ? 0u : 1;
            regs.Reg("CONFIG").OnWrite = (_, v) =>
            {
                Flash?.OverTheBus(v != Ren);
            };
            regs.Reg("ERASEPAGE").OnWrite = (_, at) => Erase("ERASEPAGE", () => ErasePage(at));
            regs.Reg("ERASEPAGEPARTIAL").OnWrite = (_, at) => Erase("ERASEPAGEPARTIAL", () =>
            {
                var ms = regs.Reg("ERASEPAGEPARTIALCFG").Value;
                at -= at % page;
                partial[at] = (partial.TryGetValue(at, out var so) ? so : 0) + ms;
                if(partial[at] * 1000 >= EraseUs)
                {
                    ErasePage(at);
                }
            }, regs.Reg("ERASEPAGEPARTIALCFG").Value * 1000.0);
            regs.Reg("ERASEUICR").OnWrite = (_, v) =>
            {
                if((v & 1) != 0)
                {
                    Erase("ERASEUICR", () => Uicr?.Erase());
                }
            };
            regs.Reg("ERASEALL").OnWrite = (_, v) =>
            {
                if((v & 1) != 0)
                {
                    Erase("ERASEALL", () =>
                    {
                        Flash?.Fill(0, (uint)Flash.Size);
                        Uicr?.Erase();
                    }, regs.Option("erase_all_us", 169000));
                }
            };
            // the cache counts for profiling only: every instruction is taken as a hit
            regs.Reg("ICACHECNF").OnWrite = (old, v) => since = Instructions;
            regs.Reg("IHIT").OnRead = () => regs.Reg("ICACHECNF").Value == 0x101 ? (uint)(Instructions - since) : 0;
            regs.Reg("IHIT").OnWrite = (_, v) => since = Instructions;
            regs.Reg("IMISS").OnRead = () => 0;
        }

        // A word from the processor. What is left is the old bits and the new ones.
        public bool Write(uint old, uint value, int bytes, string where, out uint kept)
        {
            kept = old;
            if(bytes != 4)
            {
                this.Log(LogLevel.Error, "{0}: flash takes whole words only, this is a hard fault", where);
                (machine.SystemBus.GetCPUs().FirstOrDefault() as CortexM)?.NVIC?.SetPendingIRQ(3);
                return false;
            }
            if(regs.Reg("CONFIG").Value != Wen)
            {
                this.Log(LogLevel.Warning, "{0}: written without CONFIG.WEN = Wen, nothing changes", where);
                return false;
            }
            kept = old & value;
            Take(regs.Option("write_us", 41));
            return true;
        }

        private void Erase(string what, Action run, double? us = null)
        {
            if(regs.Reg("CONFIG").Value != Een)
            {
                this.Log(LogLevel.Warning, "{0} without CONFIG.WEN = Een, nothing changes", what);
                return;
            }
            run();
            Take(us ?? EraseUs);
        }

        private void ErasePage(uint at)
        {
            at -= at % page;
            partial.Remove(at);
            if(Flash == null || at >= Flash.Size)
            {
                this.Log(LogLevel.Warning, "0x{0:X} isn't a page", at);
                return;
            }
            Flash.Fill(at, page);
        }

        // Busy for a while; code that runs from the flash waits for it, code in RAM goes on.
        private void Take(double us)
        {
            var now = chip.Now;
            ready = Math.Max(ready, now) + (ulong)(us * NrfChip.Us);
            if(machine.SystemBus.TryGetCurrentCPU(out var cpu) && cpu is TranslationCPU core && core.PC.RawValue < (ulong)(Flash?.Size ?? 0))
            {
                core.SkipTime(TimeInterval.FromMicroseconds((ready - now + NrfChip.Us - 1) / NrfChip.Us));     // halting it instead lets the machine's clock run on by itself
            }
        }

        public override void Reset()
        {
            base.Reset();
            ready = 0;
            Flash?.OverTheBus(false);
        }

        public BoardmanNrfFlash Flash { get; set; }
        public BoardmanNrfUicr Uicr;

        private bool Busy => chip.Now < ready;
        private double EraseUs => regs.Option("erase_us", 85000);
        private ulong Instructions => (machine.SystemBus.GetCPUs().FirstOrDefault() as BaseCPU)?.ExecutedInstructions ?? 0;

        private const uint Ren = 0, Wen = 1, Een = 2;
        private ulong ready, since;
        private readonly uint page;
        private readonly Dictionary<uint, uint> partial = new Dictionary<uint, uint>();
        private readonly IMachine machine;
    }

    // The settings words: written and erased through the controller, kept over every reset.
    public class BoardmanNrfUicr : NrfBlock
    {
        public BoardmanNrfUicr(IMachine machine, string data, BoardmanNrfNvmc nvmc, string block = "UICR") : base(machine, data, block, false)
        {
            this.nvmc = nvmc;
            nvmc.Uicr = this;
            chip.Setting = name => words[regs.Reg(name).Offset / 4];
            Erase();
        }

        public override uint ReadDoubleWord(long offset) => words[offset / 4];

        public override void WriteDoubleWord(long offset, uint value)
        {
            if(!Antmicro.Renode.Peripherals.Miscellaneous.NrfChip.FromProcessor(chip.Machine))
            {
                words[offset / 4] = value;          // put there by the loader
            }
            else if(nvmc.Write(words[offset / 4], value, 4, $"UICR at 0x{offset:X}", out var kept))
            {
                words[offset / 4] = kept;
            }
        }

        public void Erase()
        {
            Array.Fill(words, 0xFFFFFFFFu);
        }

        public override void Reset()
        {
        }

        private readonly uint[] words = new uint[0x400];
        private readonly BoardmanNrfNvmc nvmc;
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
