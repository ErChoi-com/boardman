//
// I2C master of Nordic's chips, both register sets: TWIM and TWI. Product specification nRF52840 v1.11, chapters TWIM and TWI.
//
using System;
using System.Collections.Generic;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.I2C;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public abstract class NrfTwiBase : NrfSerialFunction
    {
        protected NrfTwiBase(IMachine machine, IPeripheral owner, string data, string block, GPIO irq, Func<int, II2CPeripheral> find) : base(machine, owner, data, block, irq)
        {
            this.find = find;
        }

        protected ulong Bits(int n) => (ulong)(n * 1e12 / Rate("FREQUENCY"));

        // START, the address and its answer: ten bits, the first time and for a repeated start
        protected void Address(Action acked)
        {
            busy = true;
            var a = (int)regs.Reg("ADDRESS").Value;
            partner = find(a) ?? BoardmanNrfWires.I2c(NrfPins.Of(chip), NrfPins.Number(regs.Reg("PSEL.SCL")), NrfPins.Number(regs.Reg("PSEL.SDA")), a);
            Later(Bits(10), () =>
            {
                if(partner == null)
                {
                    Error("ANACK");
                    return;
                }
                acked();
            });
        }

        protected void Error(string which)
        {
            busy = false;
            regs.Field("ERRORSRC", which).Value = 1;
            regs.Event("ERROR");
            AfterByte();
        }

        protected abstract void AfterByte();

        protected void Stopped()
        {
            busy = stop = suspended = false;
            run++;
            Later(Bits(1), () =>
            {
                partner?.FinishTransmission();
                partner = null;
                regs.Event("STOPPED");
            });
        }

        public override void Enable(bool on)
        {
            base.Enable(on);
            busy = stop = suspended = false;
            partner = null;
        }

        protected void Start()
        {
            regs.Reg("ERRORSRC").OnWrite = (old, v) => regs.Reg("ERRORSRC").Value = old & ~v;           // 1 clears
        }

        protected bool busy, stop, suspended;
        protected II2CPeripheral partner;
        protected readonly Func<int, II2CPeripheral> find;
    }

    public class NrfTwim : NrfTwiBase
    {
        public NrfTwim(IMachine machine, IPeripheral owner, string data, string block, GPIO irq, Func<int, II2CPeripheral> find) : base(machine, owner, data, block, irq, find)
        {
            Start();
            regs.On("STARTTX", () => Ask(true));
            regs.On("STARTRX", () => Ask(false));
            regs.On("STOP", () =>
            {
                if(!enabled)
                {
                    return;
                }
                if(busy && !suspended)
                {
                    stop = true;
                }
                else
                {
                    Stopped();
                }
            });
            regs.On("SUSPEND", () =>
            {
                if(busy)
                {
                    suspend = true;              // without a transfer going on it has no effect
                }
            });
            regs.On("RESUME", () =>
            {
                suspend = false;
                if(suspended)
                {
                    suspended = false;
                    var go = resume;
                    resume = null;
                    go?.Invoke();
                }
            });
        }

        private void Ask(bool tx)
        {
            if(!enabled)
            {
                return;
            }
            if(busy)
            {
                next = tx;                       // a shortcut from the last byte: after it, a repeated start
                return;
            }
            Begin(tx);
        }

        private void Begin(bool tx)
        {
            next = null;
            transmit = tx;
            suspended = suspend = false;
            (at, max) = Latch(tx ? "TXD" : "RXD");
            count = 0;
            regs.Reg(tx ? "TXD.AMOUNT" : "RXD.AMOUNT").Value = 0;
            Later(NrfChip.Tick16M, () => regs.Event(tx ? "TXSTARTED" : "RXSTARTED"));
            Address(() =>
            {
                if(max == 0)
                {
                    Hold();
                    return;
                }
                buffer = tx ? machine.SystemBus.ReadBytes(at, max) : null;
                Byte();
            });
        }

        private void Byte()
        {
            if(count == max - 1)
            {
                regs.Event(transmit ? "LASTTX" : "LASTRX");
            }
            if(!transmit && buffer == null)
            {
                buffer = partner.Read(max) ?? new byte[0];
                buffer = buffer.Concat(Enumerable.Repeat((byte)0xFF, max)).Take(max).ToArray();
            }
            Later(Bits(9), () =>
            {
                if(!transmit)
                {
                    machine.SystemBus.WriteByte(at + (ulong)count, buffer[count]);
                }
                count++;
                regs.Reg(transmit ? "TXD.AMOUNT" : "RXD.AMOUNT").Value = (uint)count;
                AfterByte();
            });
        }

        protected override void AfterByte()
        {
            if(stop || (count >= max && next != null) || !busy)
            {
                Hand();
            }
            if(stop)
            {
                Stopped();
                return;
            }
            if(!busy)
            {
                return;                          // an error: the program stops the bus
            }
            void Go()
            {
                if(stop)
                {
                    Hand();
                    Stopped();
                }
                else if(count < max)
                {
                    Byte();
                }
                else
                {
                    Hold();
                }
            }
            if(suspend)
            {
                suspend = false;
                suspended = true;
                resume = Go;
                regs.Event("SUSPENDED");
                return;
            }
            Go();
        }

        // all bytes done, and the clock is held until the next task
        private void Hold()
        {
            Hand();
            busy = false;
            if(next != null)
            {
                Begin(next.Value);
            }
        }

        // what was sent goes to the partner in one piece, as Renode's sensor models want it
        private void Hand()
        {
            if(transmit && buffer != null)
            {
                partner?.Write(buffer.Take(count).ToArray());
            }
            buffer = null;
        }

        public override void Enable(bool on)
        {
            base.Enable(on);
            next = null;
            resume = null;
            suspend = false;
            buffer = null;
        }

        private bool transmit, suspend;
        private bool? next;
        private uint at;
        private int max, count;
        private byte[] buffer;
        private Action resume;
    }

    // the older register set: one byte at a time
    public class NrfTwi : NrfTwiBase
    {
        public NrfTwi(IMachine machine, IPeripheral owner, string data, string block, GPIO irq, Func<int, II2CPeripheral> find) : base(machine, owner, data, block, irq, find)
        {
            Start();
            regs.On("STARTTX", () => Begin(true));
            regs.On("STARTRX", () => Begin(false));
            regs.On("STOP", () =>
            {
                if(busy && !suspended)
                {
                    stop = true;
                }
                else
                {
                    Hand();
                    Stopped();
                }
            });
            regs.On("SUSPEND", () => suspended = true);
            regs.On("RESUME", () =>
            {
                suspended = false;
                if(!transmit && ready && !busy)
                {
                    Receive();
                }
            });
            regs.Reg("TXD").OnWrite = (_, v) =>
            {
                waiting = (byte)v;
                Send();
            };
            regs.Reg("RXD").OnRead = () =>
            {
                var v = regs.Reg("RXD").Value;
                full = false;
                if(held && !suspended && !busy)
                {
                    held = false;
                    Receive();
                }
                return v;
            };
        }

        private void Begin(bool tx)
        {
            if(!enabled)
            {
                return;
            }
            Hand();
            transmit = tx;
            ready = held = full = suspended = false;
            waiting = null;
            sent.Clear();
            Address(() =>
            {
                busy = false;
                ready = true;
                if(stop)
                {
                    Stopped();
                }
                else if(transmit)
                {
                    Send();
                }
                else if(!suspended)
                {
                    Receive();
                }
            });
        }

        private void Send()
        {
            if(!ready || busy || waiting == null || !transmit)
            {
                return;
            }
            busy = true;
            sent.Add(waiting.Value);
            waiting = null;
            Later(Bits(9), () =>
            {
                busy = false;
                regs.Event("TXDSENT");
                AfterByte();
                Send();
            });
        }

        private void Receive()
        {
            busy = true;
            Later(Bits(8), () =>
            {
                var b = partner.Read(1);
                regs.Event("BB");                                // before the answer bit: STOP or SUSPEND decide on it
                var last = stop;
                Later(Bits(1), () =>
                {
                    busy = false;
                    regs.Reg("RXD").Value = b != null && b.Length > 0 ? b[0] : 0xFFu;
                    full = true;
                    regs.Event("RXDREADY");
                    if(last || stop)
                    {
                        Stopped();
                    }
                    else if(!suspended)
                    {
                        if(full)
                        {
                            held = true;
                        }
                        else if(!busy)
                        {
                            Receive();
                        }
                    }
                });
            });
        }

        protected override void AfterByte()
        {
            if(stop)
            {
                Hand();
                Stopped();
            }
        }

        private void Hand()
        {
            if(transmit && sent.Count > 0)
            {
                partner?.Write(sent.ToArray());
            }
            sent.Clear();
        }

        public override void Enable(bool on)
        {
            base.Enable(on);
            ready = held = full = false;
            waiting = null;
            sent.Clear();
        }

        private bool transmit, ready, held, full;
        private byte? waiting;
        private readonly List<byte> sent = new List<byte>();
    }
}
