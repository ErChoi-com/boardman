//
// CRACEN of Nordic's nRF54L chips.
//
using System;
using System.Collections.Generic;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.Bus;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // The random numbers and the AES engine of the crypto block; its other engines and the public-key part aren't modelled.
    public class BoardmanNrfCracen : NrfBlock
    {
        public BoardmanNrfCracen(IMachine machine, string data, string block = "CRACENCORE") : base(machine, data, block)
        {
            random = new Random(++made);
            var control = regs.Reg("RNGCONTROL.CONTROL");
            control.OnWrite = (old, v) =>
            {
                if(regs.Field("RNGCONTROL.CONTROL", "SOFTRST").On || (v & 1) == 0)
                {
                    since = ulong.MaxValue;
                }
                else if((old & 1) == 0 || since == ulong.MaxValue)
                {
                    since = chip.Now + regs.OptionPs("random_start_us", 50);
                    taken = 0;
                }
            };
            regs.Reg("RNGCONTROL.FIFOLEVEL").OnRead = () => Level;
            regs.Reg("RNGCONTROL.STATUS").OnRead = () =>
            {
                var s = regs.Field("RNGCONTROL.STATUS", "STATE");
                s.Value = since == ulong.MaxValue ? 0u : chip.Now < since ? 1u : Level < Depth ? 4u : 2;
                return s.Reg.Value;
            };
            for(var i = 0; regs.Has($"RNGCONTROL.FIFO{i}"); i++)
            {
                regs.Reg($"RNGCONTROL.FIFO{i}").OnRead = () =>
                {
                    if(Level == 0)
                    {
                        return 0;
                    }
                    taken++;
                    return (uint)random.NextInt64(1L << 32);
                };
            }
            regs.Reg("CRYPTMSTRDMA.START").OnWrite = (_, v) =>
            {
                if((v & 1) != 0 && (v & 2) != 0)
                {
                    Work(machine);
                }
            };
            regs.Reg("CRYPTMSTRDMA.CONFIG").OnWrite = (_, v) =>
            {
                if((v & 16) != 0)
                {
                    regs.Reg("CRYPTMSTRDMA.INTSTATRAW").Value = 0;
                }
            };
            regs.Reg("CRYPTMSTRDMA.INTSTATCLR").OnWrite = (_, v) => regs.Reg("CRYPTMSTRDMA.INTSTATRAW").Value &= ~v;
        }

        public override void Reset()
        {
            base.Reset();
            since = ulong.MaxValue;
        }

        private uint Level
        {
            get
            {
                if(since == ulong.MaxValue || chip.Now < since)
                {
                    return 0;
                }
                var made = Depth + (chip.Now - since) / regs.OptionPs("random_word_us", 5);
                taken = Math.Max(taken, made - Depth);              // a full store takes no more
                return (uint)(made - taken);
            }
        }

        // descriptors of four words: where, the next one, how much, and what it is for the engine
        private void Work(IMachine machine)
        {
            var bus = machine.SystemBus;
            byte[] key = null;
            var mode = 0u;
            var o = new List<byte>();
            for(var at = regs.Reg("CRYPTMSTRDMA.FETCHADDRLSB").Value; at > 1;)
            {
                var d = Enumerable.Range(0, 4).Select(i => bus.ReadDoubleWord(at + (ulong)(4 * i))).ToArray();
                var bytes = bus.ReadBytes(d[0], (int)(d[2] & 0xFFFFFF));
                if((d[3] & 0xF) != 1)
                {
                    regs.NotModelled($"crypto engine {d[3] & 0xF}");
                }
                else if((d[3] & 0x10) != 0)                     // settings of the engine: 0 mode, 8 key
                {
                    var which = d[3] >> 8 & 0xFF;
                    if(which == 0)
                    {
                        mode = BitConverter.ToUInt32(bytes, 0);
                    }
                    else if(which == 8)
                    {
                        key = bytes;
                    }
                }
                else if(key != null)
                {
                    if((mode >> 8 & 0x1FF) != 1)
                    {
                        regs.NotModelled("an AES mode other than ECB");
                    }
                    for(var i = 0; i + 16 <= bytes.Length; i += 16)
                    {
                        o.AddRange(NrfAes.Block(key, bytes.Skip(i).Take(16).ToArray()));
                    }
                }
                at = d[1];
            }
            for(var at = regs.Reg("CRYPTMSTRDMA.PUSHADDRLSB").Value; at > 1 && o.Count > 0;)
            {
                var to = bus.ReadDoubleWord(at);
                var n = Math.Min(o.Count, (int)(bus.ReadDoubleWord(at + 8) & 0xFFFFFF));
                bus.WriteBytes(o.Take(n).ToArray(), to);
                o.RemoveRange(0, n);
                at = bus.ReadDoubleWord(at + 4);
            }
            regs.Reg("CRYPTMSTRDMA.INTSTATRAW").Value |= 0x12;
        }

        private const uint Depth = 16;
        private ulong since = ulong.MaxValue, taken;
        private readonly Random random;         // not random: the same in every run, another one in each chip
        private static int made;
    }
}
