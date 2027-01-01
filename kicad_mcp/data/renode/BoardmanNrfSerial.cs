//
// The serial blocks of Nordic's chips: TWIM and TWI, SPIM and SPI on one address each, UARTE and UART. Product specification nRF52840 v1.11, chapters TWIM, SPIM, UARTE.
// Every byte takes its time on the wire at the chosen rate. What hangs on a bus is a Renode model (II2CPeripheral, ISPIPeripheral), attached as to any other controller.
//
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Core.Structure;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.I2C;
using Antmicro.Renode.Peripherals.Miscellaneous;
using Antmicro.Renode.Peripherals.SPI;
using Antmicro.Renode.Peripherals.UART;
using Antmicro.Renode.Utilities;
using Newtonsoft.Json.Linq;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public abstract class NrfSerialFunction : INrfFunction
    {
        protected NrfSerialFunction(IMachine machine, IPeripheral owner, string data, string block, GPIO irq)
        {
            this.machine = machine;
            regs = new NrfRegs(machine, owner, data, block, new[] { irq }, false);
            chip = regs.Chip;
        }

        public virtual void Enable(bool on)
        {
            run++;
            enabled = on;
        }

        // EasyDMA: where the next transfer is, taken when it starts; in list mode the pointer moves on by itself
        protected (uint At, int Count) Latch(string dir)
        {
            var p = regs.Reg($"{dir}.PTR");
            var t = (p.Value, (int)regs.Reg($"{dir}.MAXCNT").Value);
            if(regs.Reg($"{dir}.LIST").Value != 0)
            {
                p.Value += (uint)t.Item2;
            }
            return t;
        }

        protected void Later(ulong ps, Action act)
        {
            var mine = run;
            regs.After(ps, () =>
            {
                if(mine == run)
                {
                    act();
                }
            });
        }

        protected double Rate(string name) => Rate(regs.Reg(name).Value);

        // FREQUENCY and BAUDRATE: the 16 MHz clock divided by the whole part of 2^32 / register. So 0x01D60000 gives 115108 baud and 0x06400000 400 kHz, as the manual's tables say.
        public static double Rate(uint register) => 16e6 / (4294967296UL / Math.Max(register, 1u));

        public NrfRegs Registers => regs;

        protected int run;
        protected bool enabled;
        protected readonly NrfRegs regs;
        protected readonly NrfChip chip;
        protected readonly IMachine machine;
    }

    // ------------------------------------------------------------------------------------------------ I2C master, both register sets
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

    // ------------------------------------------------------------------------------------------------ SPI master, both register sets
    public abstract class NrfSpiBase : NrfSerialFunction
    {
        protected NrfSpiBase(IMachine machine, IPeripheral owner, string data, string block, GPIO irq, Func<ISPIPeripheral> partner) : base(machine, owner, data, block, irq)
        {
            this.partner = partner;
        }

        protected ulong ByteTime
        {
            get
            {
                if(regs.Has("PRESCALER"))
                {
                    return (ulong)(8e6 * Math.Max(1, regs.Reg("PRESCALER").Value) / regs.Option("mhz", 16));
                }
                var f = regs.Reg("FREQUENCY").Value;
                return (ulong)(8e12 / (f == 0x0A000000 ? 16e6 : f == 0x14000000 ? 32e6 : Rate("FREQUENCY")));
            }
        }

        // one byte each way; with nothing there, the input pin has the level it has
        protected byte Swap(byte b)
        {
            Sent?.Add(b);
            var there = partner() ?? BoardmanNrfWires.Spi(NrfPins.Of(chip), NrfPins.Number(regs.Reg("PSEL.SCK")), NrfPins.Number(regs.Reg("PSEL.MOSI")), NrfPins.Number(regs.Reg("PSEL.MISO")));
            if(there != null)
            {
                return there.Transmit(b);
            }
            var pin = NrfPins.Number(regs.Reg("PSEL.MISO"));
            if(NrfPins.Of(chip).Wired(NrfPins.Number(regs.Reg("PSEL.MOSI")), pin))
            {
                return b;
            }
            return (byte)(pin >= 0 && NrfPins.Of(chip).Level(pin) ? 0xFF : 0);
        }

        public List<byte> Sent;                  // for tests: every byte on MOSI
        protected readonly Func<ISPIPeripheral> partner;
    }

    public class NrfSpim : NrfSpiBase
    {
        public NrfSpim(IMachine machine, IPeripheral owner, string data, string block, GPIO irq, Func<ISPIPeripheral> partner) : base(machine, owner, data, block, irq, partner)
        {
            regs.On("START", () =>
            {
                if(enabled && !busy)
                {
                    Begin();
                }
            });
            regs.On("STOP", () =>
            {
                if(!enabled)
                {
                    return;
                }
                if(!busy)
                {
                    Later(NrfChip.Tick16M, () => regs.Event("STOPPED"));
                    return;
                }
                var done = Math.Min(all, suspended ? doneBefore : doneBefore + (int)((chip.Now - begun + ByteTime - 1) / ByteTime));     // the byte on the way is finished
                var at = suspended ? chip.Now : begun + (ulong)(done - doneBefore) * ByteTime;
                run++;
                var mine = run;
                regs.At(Math.Max(at, chip.Now), () =>
                {
                    if(mine != run)
                    {
                        return;
                    }
                    Exchange(done);
                    // the ends that haven't come yet come now, though the buffers aren't done
                    if(!sentAll)
                    {
                        End(Math.Min(done, tx.Count), true);
                    }
                    if(!gotAll)
                    {
                        End(Math.Min(done, rx.Count), false);
                    }
                    busy = suspended = false;
                    regs.Event("END");
                    regs.Event("STOPPED");
                });
            });
            regs.On("SUSPEND", () =>
            {
                if(busy && !suspended)
                {
                    doneBefore = Math.Min(all, doneBefore + (int)((chip.Now - begun + ByteTime - 1) / ByteTime));
                    suspended = true;
                    run++;
                }
            });
            regs.On("RESUME", () =>
            {
                if(busy && suspended)
                {
                    suspended = false;
                    begun = chip.Now;
                    Plan();
                }
            });
        }

        private void Begin()
        {
            busy = true;
            suspended = sentAll = gotAll = false;
            tx = Latch("TXD");
            rx = Latch("RXD");
            all = Math.Max(tx.Count, rx.Count);
            doneBefore = moved = 0;
            begun = chip.Now;
            Later(NrfChip.Tick16M, () => regs.Event("STARTED"));
            Plan();
        }

        private void Plan()
        {
            void When(int n, Action act)
            {
                if(n >= doneBefore)
                {
                    Later((ulong)(n - doneBefore) * ByteTime + 2 * NrfChip.Tick16M, act);
                }
            }
            var first = Math.Min(tx.Count, rx.Count);
            if(first < all)
            {
                When(first, () => End(first, tx.Count == first));
            }
            When(all, () =>
            {
                Exchange(all);
                if(tx.Count == all)
                {
                    End(all, true);
                }
                if(rx.Count == all)
                {
                    End(all, false);
                }
                busy = false;
                regs.Event("END");
            });
        }

        private void End(int n, bool sending)
        {
            Exchange(n);
            sentAll |= sending;
            gotAll |= !sending;
            regs.Reg(sending ? "TXD.AMOUNT" : "RXD.AMOUNT").Value = (uint)n;
            regs.Event(sending ? "ENDTX" : "ENDRX");
        }

        private void Exchange(int until)
        {
            if(until <= moved)
            {
                return;
            }
            var over = (byte)regs.Reg("ORC").Value;
            var from = moved;
            var n = until - from;
            var send = from < tx.Count ? machine.SystemBus.ReadBytes(tx.At + (ulong)from, Math.Min(n, tx.Count - from)) : new byte[0];
            var back = new byte[n];
            for(var i = 0; i < n; i++)
            {
                back[i] = Swap(i < send.Length ? send[i] : over);
            }
            var keep = Math.Min(n, rx.Count - from);
            if(keep > 0)
            {
                machine.SystemBus.WriteBytes(back.Take(keep).ToArray(), rx.At + (ulong)from);
            }
            moved = until;
        }

        public override void Enable(bool on)
        {
            base.Enable(on);
            busy = suspended = false;
        }

        private bool busy, suspended, sentAll, gotAll;
        private (uint At, int Count) tx, rx;
        private int all, moved, doneBefore;
        private ulong begun;
    }

    public class NrfSpi : NrfSpiBase
    {
        public NrfSpi(IMachine machine, IPeripheral owner, string data, string block, GPIO irq, Func<ISPIPeripheral> partner) : base(machine, owner, data, block, irq, partner)
        {
            regs.Reg("TXD").OnWrite = (_, v) =>
            {
                if(enabled && queue.Count < 2)
                {
                    queue.Enqueue((byte)v);
                    Next();
                }
            };
            regs.Reg("RXD").OnRead = () =>
            {
                if(got.Count > 0)
                {
                    regs.Reg("RXD").Value = got.Dequeue();
                    if(got.Count > 0)
                    {
                        Later(NrfChip.Tick16M, () => regs.Event("READY"));
                    }
                }
                return regs.Reg("RXD").Value;
            };
        }

        private void Next()
        {
            if(busy || queue.Count == 0)
            {
                return;
            }
            busy = true;
            var b = queue.Dequeue();
            Later(ByteTime, () =>
            {
                busy = false;
                got.Enqueue(Swap(b));
                while(got.Count > 2)
                {
                    got.Dequeue();
                }
                regs.Event("READY");
                Next();
            });
        }

        public override void Enable(bool on)
        {
            base.Enable(on);
            busy = false;
            queue.Clear();
            got.Clear();
        }

        private bool busy;
        private readonly Queue<byte> queue = new Queue<byte>(), got = new Queue<byte>();
    }
}

namespace Antmicro.Renode.Peripherals.I2C
{
    // One address with I2C and SPI masters, as the chip has it; ENABLE chooses. Parts attach as I2C devices by address or as the SPI device.
    public class BoardmanNrfSerial : NrfShared, IRegisterablePeripheral<II2CPeripheral, NumberRegistrationPoint<int>>, IRegisterablePeripheral<ISPIPeripheral, NullRegistrationPoint>
    {
        public BoardmanNrfSerial(IMachine machine, string data, string number, bool i2c = true) : this(machine, data, number, i2c, new Parts())
        {
        }

        private BoardmanNrfSerial(IMachine machine, string data, string number, bool i2c, Parts parts) : base(machine, data, null, Make(machine, data, number, i2c, parts))
        {
            this.machine = machine;
            this.parts = parts;
            parts.Owner = this;
        }

        private static (uint, INrfFunction)[] Make(IMachine machine, string data, string n, bool i2c, Parts p)
        {
            var spim = new NrfSpim(machine, p, data, $"SPIM{n}", p.Irq, () => p.Spi);
            p.Spis.Add(spim);
            var all = new List<(uint, INrfFunction)> { (7, spim) };
            if(NrfChip.Of(machine, data).Data["blocks"][$"SPI{n}"] != null)
            {
                var spi = new NrfSpi(machine, p, data, $"SPI{n}", p.Irq, () => p.Spi);
                p.Spis.Add(spi);
                all.Add((1, spi));
            }
            if(i2c)
            {
                II2CPeripheral Find(int a) => p.I2c.TryGetValue(a, out var x) ? x : null;
                all.Add((6, new NrfTwim(machine, p, data, $"TWIM{n}", p.Irq, Find)));
                if(NrfChip.Of(machine, data).Data["blocks"][$"TWI{n}"] != null)
                {
                    all.Add((5, new NrfTwi(machine, p, data, $"TWI{n}", p.Irq, Find)));
                }
            }
            return all.ToArray();
        }

        public void Register(II2CPeripheral peripheral, NumberRegistrationPoint<int> registrationPoint)
        {
            machine.RegisterAsAChildOf(this, peripheral, registrationPoint);
            parts.I2c[registrationPoint.Address] = peripheral;
        }

        public void Unregister(II2CPeripheral peripheral)
        {
            machine.UnregisterAsAChildOf(this, peripheral);
            foreach(var k in parts.I2c.Where(x => x.Value == peripheral).Select(x => x.Key).ToArray())
            {
                parts.I2c.Remove(k);
            }
        }

        public void Register(ISPIPeripheral peripheral, NullRegistrationPoint registrationPoint)
        {
            machine.RegisterAsAChildOf(this, peripheral, registrationPoint);
            parts.Spi = peripheral;
        }

        public void Unregister(ISPIPeripheral peripheral)
        {
            machine.UnregisterAsAChildOf(this, peripheral);
            parts.Spi = null;
        }

        // test partners out of a file: {"i2c": [{"addr": 72, "registers": {"0": "1900"}, "writable": [3]}]}
        public void Partners(string file)
        {
            foreach(var e in (JArray)JObject.Parse(File.ReadAllText(file))["i2c"])
            {
                parts.I2c[(int)e["addr"]] = new NrfTestRegisters(((JObject)e["registers"]).Properties().ToDictionary(p => int.Parse(p.Name), p => Misc.HexStringToByteArray((string)p.Value)),
                    (e["writable"] ?? new JArray()).Select(x => (int)x).ToHashSet());
            }
        }

        public void RecordMosi()
        {
            var all = new List<byte>();
            parts.Spis.ForEach(s => s.Sent = all);
        }

        public void WriteMosi(string file) => File.WriteAllText(file, BitConverter.ToString((parts.Spis[0].Sent ?? new List<byte>()).ToArray()).Replace("-", "").ToLowerInvariant());

        public GPIO IRQ => parts.Irq;

        private readonly Parts parts;
        private readonly IMachine machine;

        // what both the functions and the container need, made before either; its log lines are the container's
        private sealed class Parts : IPeripheral
        {
            public void Reset()
            {
            }

            public IPeripheral Owner;
            public readonly GPIO Irq = new GPIO();
            public readonly Dictionary<int, II2CPeripheral> I2c = new Dictionary<int, II2CPeripheral>();
            public readonly List<NrfSpiBase> Spis = new List<NrfSpiBase>();
            public ISPIPeripheral Spi;
        }
    }

    // a part with a pointer register and registers behind it
    public class NrfTestRegisters : II2CPeripheral
    {
        public NrfTestRegisters(Dictionary<int, byte[]> registers, HashSet<int> writable)
        {
            this.registers = registers;
            this.writable = writable;
        }

        public void Write(byte[] data)
        {
            if(data.Length == 0)
            {
                return;
            }
            pointer = data[0];
            if(data.Length > 1 && writable.Contains(pointer))
            {
                Array.Copy(data, 1, registers[pointer], 0, Math.Min(data.Length - 1, registers[pointer].Length));
            }
        }

        public byte[] Read(int count = 1)
        {
            var r = registers.TryGetValue(pointer, out var x) ? x : new byte[] { 0xFF };
            return Enumerable.Range(0, count).Select(i => r[(place + i) % r.Length]).ToArray();
        }

        public void FinishTransmission()
        {
            place = 0;
        }

        public void Reset()
        {
            pointer = place = 0;
        }

        private int pointer, place;
        private readonly Dictionary<int, byte[]> registers;
        private readonly HashSet<int> writable;
    }
}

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
