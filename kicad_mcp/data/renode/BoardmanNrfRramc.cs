//
// RRAMC of Nordic's nRF54L chips: memory that is written without erasing (BoardmanNrfFlash.cs).
//
using System;
using System.Collections.Generic;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.Memory;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // Writes are words of any size, over whatever was there, and only while CONFIG.WEN is set. A line of 16 bytes goes to the cells at once or from the write buffer.
    public class BoardmanNrfRramc : NrfBlock, INrfMemoryGuard
    {
        public BoardmanNrfRramc(IMachine machine, string data, string block = "RRAMC") : base(machine, data, block)
        {
            this.machine = machine;
            regs.Reg("READY").OnRead = () => chip.Now >= ready ? 1u : 0;
            regs.Reg("READYNEXT").OnRead = () => Buffered || chip.Now >= ready ? 1u : 0;
            regs.Reg("BUFSTATUS.WRITEBUFEMPTY").OnRead = () => waiting.Count == 0 ? 1u : 0;
            regs.Reg("CONFIG").OnWrite = (_, v) =>
            {
                Flash?.OverTheBus((v & 1) != 0);
                if((v & 1) == 0 || !Buffered)
                {
                    Commit();
                }
            };
            regs.Reg("ERASE.ERASEALL").OnWrite = (_, v) =>
            {
                if((v & 1) != 0 && (regs.Reg("CONFIG").Value & 1) != 0)
                {
                    Flash?.Fill(0, (uint)Flash.Size);
                    Take(regs.Option("erase_all_us", 300000));
                }
            };
            regs.On("COMMITWRITEBUF", Commit);
            regs.On("CLRWRITEBUF", () => waiting.Clear());
            regs.On("WAKEUP", () => regs.Event("WOKENUP"));
        }

        public BoardmanNrfFlash Flash { get; set; }

        public bool Write(uint old, uint value, int bytes, string where, out uint kept)
        {
            kept = old;
            if((regs.Reg("CONFIG").Value & 1) == 0)
            {
                this.Log(LogLevel.Warning, "{0}: written without CONFIG.WEN, nothing changes", where);
                regs.Event("ACCESSERROR");
                return false;
            }
            kept = value;                                // a reader finds the new data at once, from the buffer or from the cells
            waiting.Add(where.Substring(0, where.Length - 1));
            if(!Buffered || waiting.Count > regs.Field("CONFIG", "WRITEBUFSIZE").Value)
            {
                Commit();
            }
            return true;
        }

        public override void Reset()
        {
            base.Reset();
            ready = 0;
            waiting.Clear();
            Flash?.OverTheBus(false);
        }

        private bool Buffered => regs.Field("CONFIG", "WRITEBUFSIZE").Value != 0;

        private void Commit()
        {
            if(waiting.Count != 0)
            {
                Take(regs.Option("line_us", 22) * waiting.Count);
                waiting.Clear();
            }
        }

        private void Take(double us)
        {
            ready = Math.Max(ready, chip.Now) + (ulong)(us * NrfChip.Us);
            var mine = ready;
            regs.At(ready, () =>
            {
                if(mine == ready)
                {
                    regs.Event("READY");
                }
            });
        }

        private ulong ready;
        private readonly HashSet<string> waiting = new HashSet<string>();       // lines of 16 bytes
        private readonly IMachine machine;
    }
}
