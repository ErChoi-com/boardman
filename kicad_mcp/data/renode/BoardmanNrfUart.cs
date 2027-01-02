//
// UARTE and UART of Nordic's chips. Product specification nRF52840 v1.11, chapters UARTE and UART. Every byte takes its time on the wire at the chosen rate.
//
using System;
using System.Collections.Generic;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.Miscellaneous;
using Antmicro.Renode.Utilities;

namespace Antmicro.Renode.Peripherals.UART
{
    [AllowedTranslations(AllowedTranslation.ByteToDoubleWord | AllowedTranslation.WordToDoubleWord)]
    public class BoardmanNrfUart : UARTBase, IDoubleWordPeripheral, IKnownSize, INrfTasks
    {
        public BoardmanNrfUart(IMachine machine, string data, string number) : base(machine)
        {
            this.machine = machine;
            IRQ = new GPIO();
            dma = new NrfRegs(machine, this, data, $"UARTE{number}", new[] { IRQ }, false);
            chip = dma.Chip;
            if(chip.Data["blocks"][$"UART{number}"] != null)
            {
                old = new NrfRegs(machine, this, data, $"UART{number}", new[] { IRQ }, false);
            }
            chip.Put(dma.Base, this);
            pins = NrfPins.Of(chip);
            pins.Character += Hear;
            pins.Changed += (pin, high) =>
            {
                if(enable != 0 && pin == NrfPins.Number(On.Reg("PSEL.CTS")))
                {
                    On.Event(high ? "NCTS" : "CTS");
                    if(Clear && held != null)
                    {
                        var go = held;
                        held = null;
                        go();
                    }
                }
            };
            foreach(var r in new[] { dma, old }.Where(x => x != null))
            {
                r.Reg("ERRORSRC").OnWrite = (was, v) => r.Reg("ERRORSRC").Value = was & ~v;
                r.On("STARTRX", StartReceiving);
                r.On("STOPRX", StopReceiving);
                r.Reg("CONFIG").OnWrite = (_, __) => Signal();
                r.Reg("PSEL.RTS").OnWrite = (_, __) => Signal();
            }
            dma.On("FLUSHRX", Flush);
            dma.On("STARTTX", () =>
            {
                if(!Dma || sending)
                {
                    return;
                }
                sending = true;
                tx = (dma.Reg("TXD.PTR").Value, (int)dma.Reg("TXD.MAXCNT").Value);
                sent = 0;
                Later(NrfChip.Tick16M, () =>
                {
                    dma.Event("TXSTARTED");
                    if(tx.Count == 0)
                    {
                        EndSending();
                    }
                });
                if(tx.Count > 0)
                {
                    SendNext();
                }
            });
            dma.On("STOPTX", () =>
            {
                if(!Dma)
                {
                    return;
                }
                if(sending)
                {
                    stopSending = true;
                    if(held != null)
                    {
                        held = null;
                        EndSending();
                    }
                }
                else
                {
                    Later(NrfChip.Tick16M, () => dma.Event("TXSTOPPED"));
                }
            });
            if(old != null)
            {
                old.On("STARTTX", () => sendOn = true);
                old.On("STOPTX", () => sendOn = false);
                old.Reg("TXD").OnWrite = (_, v) =>
                {
                    if(!sendOn || !Plain)
                    {
                        return;
                    }
                    WhenClear(() => Later(CharTime, () =>
                    {
                        Say((byte)v);
                        old.Event("TXDRDY");
                    }));
                };
                old.Reg("RXD").OnRead = () =>
                {
                    if(fifo.Count > 0)
                    {
                        old.Reg("RXD").Value = fifo.Dequeue();
                        Signal();
                        if(fifo.Count > 0)
                        {
                            Later(NrfChip.Tick16M, () => old.Event("RXDRDY"));
                        }
                    }
                    return old.Reg("RXD").Value;
                };
            }
        }

        // ------------------------------------------------------------------ out
        // with flow control on, a character starts only while CTS is low
        private bool Clear => !On.Field("CONFIG", "HWFC").On || NrfPins.Number(On.Reg("PSEL.CTS")) is var pin && (pin < 0 || !pins.Level(pin));

        private void WhenClear(Action act)
        {
            if(Clear)
            {
                act();
            }
            else
            {
                held = act;
            }
        }

        private void SendNext() => WhenClear(() => Later(CharTime, () =>
            {
                Say(machine.SystemBus.ReadByte(tx.At + (ulong)sent));
                sent++;
                dma.Event("TXDRDY");
                if(sent == tx.Count || stopSending)
                {
                    EndSending();
                }
                else
                {
                    SendNext();
                }
            }));

        private void EndSending()
        {
            sending = false;
            dma.Reg("TXD.AMOUNT").Value = (uint)sent;
            dma.Event("ENDTX");
            if(stopSending)
            {
                stopSending = false;
                dma.Event("TXSTOPPED");
            }
        }

        private void Say(byte b)
        {
            TransmitCharacter(b);
            pins.Character?.Invoke(NrfPins.Number(On.Reg("PSEL.TXD")), b, Baud);
        }

        private void Hear(int pin, byte b, double baud)
        {
            if(pins.Wired(pin, NrfPins.Number(On.Reg("PSEL.RXD"))))
            {
                if(Math.Abs(baud / Baud - 1) < 0.05)
                {
                    Received(b);
                }
                else if(listening)
                {
                    On.Field("ERRORSRC", "FRAMING").Value = 1;
                    On.Event("ERROR");
                }
            }
        }

        // ------------------------------------------------------------------ in
        // RTS: low while the receiver runs and has room for more than four characters
        private void Signal()
        {
            var pin = enable != 0 && On.Field("CONFIG", "HWFC").On ? NrfPins.Number(On.Reg("PSEL.RTS")) : -1;
            if(rts >= 0 && rts != pin)
            {
                pins.Release(rts, this);
            }
            var stop = !listening || ending || fifo.Count > 1;
            if(pin >= 0 && rts != pin)
            {
                pins.Take(pin, this, stop);
            }
            else if(pin >= 0)
            {
                pins.Drive(pin, this, stop);
            }
            rts = pin;
        }

        public override void WriteChar(byte value) => Arrive(value, CharTime);

        // text from outside at a rate of its own
        public void Type(string hex, int baud = 115200)
        {
            foreach(var b in Misc.HexStringToByteArray(hex))
            {
                Arrive(b, (ulong)(10e12 / baud));
            }
        }

        // the wire takes one character at a time
        private void Arrive(byte b, ulong time)
        {
            lastArrival = Math.Max(lastArrival, chip.Now) + time;
            chip.At(lastArrival, () => Received(b));
        }

        private void Received(byte b)
        {
            if(!listening || (!Dma && !Plain))
            {
                return;
            }
            if(Plain)
            {
                if(fifo.Count == 6)
                {
                    Overrun(old);
                    return;
                }
                fifo.Enqueue(b);
                Signal();
                old.Event("RXDRDY");
                return;
            }
            dma.Event("RXDRDY");
            if(filling)
            {
                Store(b);
            }
            else if(fifo.Count < 6)
            {
                fifo.Enqueue(b);
                Signal();
            }
            else
            {
                Overrun(dma);
            }
        }

        private void Overrun(NrfRegs r)
        {
            r.Field("ERRORSRC", "OVERRUN").Value = 1;
            r.Event("ERROR");
        }

        private void Store(byte b)
        {
            machine.SystemBus.WriteByte(rx.At + (ulong)got, b);
            got++;
            if(got == rx.Count)
            {
                EndReceiving();
            }
        }

        private void EndReceiving()
        {
            filling = false;
            dma.Reg("RXD.AMOUNT").Value = (uint)got;
            dma.Event("ENDRX");
        }

        private void StartReceiving()
        {
            if(!Dma && !Plain)
            {
                return;
            }
            stopping++;
            listening = true;
            ending = false;
            if(!Dma)
            {
                Signal();
                return;
            }
            rx = (dma.Reg("RXD.PTR").Value, (int)dma.Reg("RXD.MAXCNT").Value);
            got = 0;
            filling = true;
            Later(NrfChip.Tick16M, () => dma.Event("RXSTARTED"));
            if(rx.Count == 0)
            {
                Later(2 * NrfChip.Tick16M, EndReceiving);
            }
            while(filling && fifo.Count > 0 && rx.Count > 0)
            {
                Store(fifo.Dequeue());
            }
            Signal();
        }

        // up to four characters may still come in
        private void StopReceiving()
        {
            if(!listening)
            {
                return;
            }
            var mine = ++stopping;
            ending = true;
            Signal();
            Later(5 * CharTime, () =>
            {
                if(mine != stopping)
                {
                    return;
                }
                listening = false;
                if(Dma && filling)
                {
                    EndReceiving();
                }
                (Dma ? dma : old).Event("RXTO");
            });
        }

        private void Flush()
        {
            if(!Dma)
            {
                return;
            }
            rx = (dma.Reg("RXD.PTR").Value, (int)dma.Reg("RXD.MAXCNT").Value);
            got = 0;
            while(fifo.Count > 0 && got < rx.Count)
            {
                machine.SystemBus.WriteByte(rx.At + (ulong)got++, fifo.Dequeue());
            }
            if(got > 0)
            {
                Later(NrfChip.Tick16M, () => dma.Event("RXSTARTED"));       // in no manual; Zephyr's driver (RX_FLUSH_WORKAROUND) tells by it whether anything came
            }
            Later(NrfChip.Tick16M, EndReceiving);
        }

        // ------------------------------------------------------------------ the bus
        private void Later(ulong ps, Action act)
        {
            var mine = run;
            dma.After(ps, () =>
            {
                if(mine == run)
                {
                    act();
                }
            });
        }

        public uint ReadDoubleWord(long offset) => offset == 0x500 ? enable : On.Read(offset);

        public void WriteDoubleWord(long offset, uint value)
        {
            if(offset == 0x500)
            {
                value &= 0xF;
                if(value != enable)
                {
                    enable = value;
                    Abort();
                }
                return;
            }
            if(enable != 0 || offset < 0x100)
            {
                On.Write(offset, value);
                return;
            }
            dma.WriteQuietly(offset, value);
            old?.WriteQuietly(offset, value);
        }

        public void Task(uint offset) => On.Task(offset);
        public int Order(uint offset) => On.Order(offset);

        private void Abort()
        {
            run++;
            sending = stopSending = listening = filling = sendOn = ending = false;
            held = null;
            fifo.Clear();
            Signal();
        }

        public override void Reset()
        {
            base.Reset();
            dma.Reset();
            old?.Reset();
            enable = 0;
            Abort();
            lastArrival = 0;
        }

        protected override void CharWritten()
        {
        }

        protected override void QueueEmptied()
        {
        }

        protected override bool IsReceiveEnabled => listening;

        private bool Dma => enable == 8;
        private bool Plain => enable == 4;
        private NrfRegs On => enable == 4 && old != null ? old : dma;
        private double Baud => NrfSerialFunction.Rate(On.Reg("BAUDRATE").Value);
        private int CharBits => 10 + (On.Field("CONFIG", "PARITY").On ? 1 : 0) + (On.Field("CONFIG", "STOP").Value == 1 ? 1 : 0);
        private ulong CharTime => (ulong)(CharBits * 1e12 / Baud);

        public override uint BaudRate => (uint)Math.Round(Baud);
        public override Bits StopBits => On.Field("CONFIG", "STOP").Value == 1 ? Bits.Two : Bits.One;
        public override Parity ParityBit => On.Field("CONFIG", "PARITY").On ? Parity.Even : Parity.None;
        public long Size => 0x1000;
        public GPIO IRQ { get; }

        private int rts = -1;
        private Action held;                // what waits for CTS
        private bool ending, sending, stopSending, sendOn, listening, filling;
        private (uint At, int Count) tx, rx;
        private int sent, got, run, stopping;
        private uint enable;
        private ulong lastArrival;
        private readonly Queue<byte> fifo = new Queue<byte>();
        private readonly NrfPins pins;
        private readonly NrfRegs dma, old;
        private readonly NrfChip chip;
        private new readonly IMachine machine;
    }
}
