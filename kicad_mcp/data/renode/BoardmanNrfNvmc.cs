//
// NVMC of Nordic's nRF51 and nRF52 chips, the controller of their flash (BoardmanNrfFlash.cs), and UICR, the settings words in flash that it alone erases.
//
using System.Collections.Generic;
using System.Linq;
using System;

using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.CPU;
using Antmicro.Renode.Peripherals.IRQControllers;
using Antmicro.Renode.Peripherals.Memory;
using Antmicro.Renode.Time;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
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
