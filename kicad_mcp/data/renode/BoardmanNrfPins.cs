//
// The pins of Nordic's chips, all of them numbered 32 * port + pin, and the GPIO registers over them, with SENSE and DETECT. Registers by name, as in BoardmanNrf.cs.
// Product specification nRF52840 v1.11, chapter GPIO.
//
using System;
using System.Collections.Generic;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Core.Structure;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.I2C;
using Antmicro.Renode.Peripherals.SPI;
using Newtonsoft.Json.Linq;
using Antmicro.Renode.Peripherals.GPIOPort;
using Antmicro.Renode.Peripherals.Miscellaneous;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // a block that puts a steady wave on pins it has taken over
    public interface INrfWave
    {
        string Name { get; }
        (double Hz, double Duty)? Wave(int pin);        // null: nothing that moves
    }

    // All pins of one chip, numbered 32 * port + pin. A pin's level comes from whoever drives it: the chip, something outside, or its pull resistor.
    public sealed class NrfPins
    {
        public static NrfPins Of(NrfChip chip) => (NrfPins)(chip.Pins ??= new NrfPins { chip = chip });

        public const int Count = 96;

        // a block takes a pin over from the GPIO registers (GPIOTE, PWM, a serial block), or gives it back with null
        // level null: an input, whatever DIR says
        public void Take(int pin, object owner, bool? level = false)
        {
            owners[pin] = owner;
            driven[pin] = level;
            Settle(pin);
        }

        public void Release(int pin, object owner)
        {
            if(owners[pin] == owner)
            {
                Take(pin, null);
            }
        }

        public void Drive(int pin, object owner, bool level)
        {
            if(owners[pin] == owner && driven[pin] != level)
            {
                driven[pin] = level;
                Settle(pin);
            }
        }

        public void Outside(int pin, bool? level)
        {
            outside[pin] = level;
            Settle(pin);
        }

        // a pull-up or pull-down on the board; the chip's own goes before it
        public void Resistor(int pin, bool? to)
        {
            resistor[pin] = to;
            Settle(pin);
        }

        // ------------------------------------------------------------------ how a pin moved since the last look: its frequency and share of time high, over whole periods
        private void Moved(int pin, bool now)
        {
            if(now)
            {
                if(rises[pin]++ == 0)
                {
                    firstRise[pin] = chip.Now;
                    high[pin] = 0;
                }
                lastRise[pin] = chip.Now;
                highThen[pin] = high[pin];
            }
            else if(rises[pin] > 0)
            {
                high[pin] += chip.Now - Math.Max(lastRise[pin], firstRise[pin]);
            }
        }

        // {"P0.13": {"oe": true, "mode": "af", "pull": "up", "level": 1, "hz": 1000.0, "duty": 0.25, "timer": "pwm0"}}; counting starts again
        public string States(string[] names)
        {
            var all = new JObject();
            foreach(var name in names)
            {
                var pin = Number(name);
                var port = ports[pin / 32];
                var block = owners[pin] is INrfWave pwm ? pwm.Name : null;
                var d = new JObject { ["oe"] = Output(pin) != null, ["level"] = level[pin] ? 1 : 0 };
                d["mode"] = owners[pin] != null ? "af" : port.IsOutput(pin % 32) ? "out" : "in";
                d["pull"] = port.Pull(pin % 32) is bool up ? (up ? "up" : "down") : null;
                if(block != null)
                {
                    d["timer"] = block;
                }
                if((owners[pin] as INrfWave)?.Wave(pin) is (double hz, double duty))
                {
                    d["duty"] = Math.Round(duty, 6);
                    if(duty > 0 && duty < 1)
                    {
                        d["hz"] = Math.Round(hz, 3);
                    }
                }
                else if(rises[pin] > 1)
                {
                    var span = lastRise[pin] - firstRise[pin];
                    d["hz"] = Math.Round((rises[pin] - 1) * 1e12 / span, 3);
                    d["duty"] = Math.Round((double)highThen[pin] / span, 6);
                    last[pin] = d;
                }
                else if(rises[pin] == 1 && last[pin] != null)
                {
                    d["hz"] = last[pin]["hz"];              // slower than one look: as it was
                    d["duty"] = last[pin]["duty"];
                }
                else
                {
                    last[pin] = null;
                }
                rises[pin] = 0;
                all[name] = d;
            }
            return all.ToString(Newtonsoft.Json.Formatting.None);
        }

        // one pin for a circuit beside the chip: whether the chip drives it, its pull (1 up, 2 down), its level, and the hertz and share of time high of a PWM, else 0 and -1
        public double[] State(int pin)
        {
            var output = Output(pin);
            var pull = ports[pin / 32].Pull(pin % 32);
            var wave = (owners[pin] as INrfWave)?.Wave(pin);
            return new[] { output != null ? 1 : 0, pull == true ? 1 : pull == false ? 2 : 0, output == true ? 1 : 0, wave?.Hz ?? 0, output != null && wave != null ? wave.Value.Duty : -1 };
        }

        private NrfChip chip;
        private readonly int[] rises = new int[Count];
        private readonly ulong[] firstRise = new ulong[Count], lastRise = new ulong[Count], high = new ulong[Count], highThen = new ulong[Count];
        private readonly JObject[] last = new JObject[Count];
        private readonly bool?[] resistor = new bool?[Count];

        public void Settle(int pin)
        {
            var port = ports[pin / 32];
            if(port == null || busy[pin])
            {
                return;
            }
            var output = Output(pin);
            var now = output ?? outside[pin] ?? Across(pin, Output) ?? port.Pull(pin % 32) ?? resistor[pin] ?? Across(pin, p => ports[p / 32]?.Pull(p % 32)) ?? false;
            var said = output ?? outside[pin] ?? port.Pull(pin % 32);
            var tell = wires[pin] != null && said != told[pin];
            told[pin] = said;
            if(output != null)
            {
                port.Show(pin % 32, output.Value);
            }
            if(now == level[pin])
            {
                port.Sense();
                if(tell)
                {
                    Pass(pin);
                }
                return;
            }
            Moved(pin, now);
            level[pin] = now;
            busy[pin] = true;
            port.Sense();
            Changed?.Invoke(pin, now);
            busy[pin] = false;
            if(tell)
            {
                Pass(pin);
            }
        }

        // ------------------------------------------------------------------ wires from one pin of the chip to another, as on a test bench
        public void Wire(int a, int b)
        {
            (wires[a] ??= new List<int>()).Add(b);
            (wires[b] ??= new List<int>()).Add(a);
            Settle(a);
            Settle(b);
        }

        public bool Wired(int a, int b) => a >= 0 && b >= 0 && (a == b || (wires[a]?.Contains(b) ?? false));

        private bool? Across(int pin, Func<int, bool?> what)
        {
            bool? v = null;
            foreach(var p in wires[pin] ?? none)
            {
                v = what(p) ?? v;
            }
            return v;
        }

        private void Pass(int pin)
        {
            foreach(var p in wires[pin])
            {
                Settle(p);
            }
        }

        // a character that a UART has sent on a pin; whoever listens on a pin with the same signal takes it
        public Action<int, byte, double> Character;

        private static readonly List<int> none = new List<int>();
        private readonly List<int>[] wires = new List<int>[Count];
        private readonly bool?[] told = new bool?[Count];

        // what the chip itself puts on the pin; null: nothing
        public bool? Output(int pin)
        {
            var port = ports[pin / 32];
            if(port == null || (owners[pin] == null && !port.IsOutput(pin % 32)))
            {
                return null;
            }
            var v = owners[pin] != null ? driven[pin] : port.Out(pin % 32);
            return v != null && port.Drives(pin % 32, v.Value) ? v : null;
        }

        public bool Register(int pin) => ports[pin / 32]?.Out(pin % 32) ?? false;
        public bool Level(int pin) => level[pin];
        public bool? OutsideLevel(int pin) => outside[pin];

        // a PSEL register: -1 when not connected
        public static int Number(string name) => 32 * int.Parse(name.Substring(1).Split('.')[0]) + int.Parse(name.Split('.')[1]);      // P1.03

        public readonly List<BoardmanNrfWires> Wires = new List<BoardmanNrfWires>();

        public static int Number(NrfReg psel) => (psel.Value & 0x80000000) != 0 ? -1 : (int)(psel.Value & 0x7F);

        public event Action<int, bool> Changed;
        public Action<int> Detected;            // DETECT of this port rose
        public readonly BoardmanNrfGpio[] ports = new BoardmanNrfGpio[Count / 32];
        private readonly object[] owners = new object[Count];
        private readonly bool?[] driven = new bool?[Count];
        private readonly bool?[] outside = new bool?[Count];
        private readonly bool[] level = new bool[Count];
        private readonly bool[] busy = new bool[Count];
    }

    // The wires of a bus on the board, between pins of the chip and the parts there. Any serial block can be joined to any pins, and only the firmware says which:
    // so parts hang on the wires, and a block finds them when its PSEL registers name these pins. Stands on a port: "wires: Miscellaneous.BoardmanNrfWires @ gpio0 1000 { port: gpio0; i2c: "P0.6 P0.8" }".
    public class BoardmanNrfWires : IGPIOReceiver, IRegisterablePeripheral<II2CPeripheral, NumberRegistrationPoint<int>>, IRegisterablePeripheral<ISPIPeripheral, NullRegistrationPoint>
    {
        // i2c: "P0.6 P0.8", SCL and SDA; spi: "P0.19 P0.20 P0.21", SCK, MOSI and MISO, "-" for one that the board doesn't have
        public BoardmanNrfWires(IMachine machine, BoardmanNrfGpio port, string i2c = null, string spi = null)
        {
            this.machine = machine;
            pins = (i2c ?? spi).Split(' ').Select(p => p == "-" ? -1 : NrfPins.Number(p)).ToArray();
            isI2c = i2c != null;
            port.Pins.Wires.Add(this);
        }

        public static II2CPeripheral I2c(NrfPins chip, int scl, int sda, int address) =>
            chip.Wires.Where(w => w.isI2c && w.pins[0] == scl && w.pins[1] == sda).Select(w => w.i2c.TryGetValue(address, out var p) ? p : null).FirstOrDefault(p => p != null);

        // a block may leave MOSI or MISO unconnected; joined to another pin it isn't this bus
        public static ISPIPeripheral Spi(NrfPins chip, int sck, int mosi, int miso) =>
            chip.Wires.Where(w => !w.isI2c && w.pins[0] == sck && (mosi < 0 || mosi == w.pins[1]) && (miso < 0 || miso == w.pins[2])).Select(w => w.spi).FirstOrDefault(p => p != null);

        public void Register(II2CPeripheral peripheral, NumberRegistrationPoint<int> registrationPoint)
        {
            machine.RegisterAsAChildOf(this, peripheral, registrationPoint);
            i2c[registrationPoint.Address] = peripheral;
        }

        public void Unregister(II2CPeripheral peripheral)
        {
            machine.UnregisterAsAChildOf(this, peripheral);
            foreach(var k in i2c.Where(x => x.Value == peripheral).Select(x => x.Key).ToArray())
            {
                i2c.Remove(k);
            }
        }

        public void Register(ISPIPeripheral peripheral, NullRegistrationPoint registrationPoint)
        {
            machine.RegisterAsAChildOf(this, peripheral, registrationPoint);
            spi = peripheral;
        }

        public void Unregister(ISPIPeripheral peripheral)
        {
            machine.UnregisterAsAChildOf(this, peripheral);
            spi = null;
        }

        public void Reset()
        {
        }

        public void OnGPIO(int number, bool value)        // only so that a port takes it
        {
        }

        private ISPIPeripheral spi;
        private readonly bool isI2c;
        private readonly int[] pins;
        private readonly IMachine machine;
        private readonly Dictionary<int, II2CPeripheral> i2c = new Dictionary<int, II2CPeripheral>();
    }
}

namespace Antmicro.Renode.Peripherals.GPIOPort
{
    // One port. Its registers begin at 0x500; `first` is its first pin's number.
    [AllowedTranslations(AllowedTranslation.ByteToDoubleWord | AllowedTranslation.WordToDoubleWord)]
    public class BoardmanNrfGpio : BaseGPIOPort, IDoubleWordPeripheral, IKnownSize
    {
        public BoardmanNrfGpio(IMachine machine, string data, string block, int port = 0) : base(machine, 32)
        {
            regs = new NrfRegs(machine, this, data, block, new GPIO[0], false);
            chip = regs.Chip;
            pins = NrfPins.Of(chip);
            pins.ports[port] = this;
            first = 32 * port;
            start = (long)regs.Option("start", 0x500);
            output = regs.Reg("OUT");
            direction = regs.Reg("DIR");
            latch = regs.Reg("LATCH");
            cnf = Enumerable.Range(0, 32).Select(i => regs.Reg($"PIN_CNF{i}")).ToArray();
            output.OnWrite = (old, now) => Settle(old ^ now);
            regs.Reg("OUTSET").OnRead = regs.Reg("OUTCLR").OnRead = () => output.Value;
            regs.Reg("OUTSET").OnWrite = (_, v) => Outputs(output.Value | v);
            regs.Reg("OUTCLR").OnWrite = (_, v) => Outputs(output.Value & ~v);
            direction.OnWrite = (_, v) => Directions(v);
            regs.Reg("DIRSET").OnRead = regs.Reg("DIRCLR").OnRead = () => direction.Value;
            regs.Reg("DIRSET").OnWrite = (_, v) => Directions(direction.Value | v);
            regs.Reg("DIRCLR").OnWrite = (_, v) => Directions(direction.Value & ~v);
            regs.Reg("IN").OnRead = () =>
            {
                uint v = 0;
                for(var i = 0; i < 32; i++)
                {
                    if(Hears(i) && pins.Level(first + i))
                    {
                        v |= 1u << i;
                    }
                }
                return v;
            };
            for(var i = 0; i < 32; i++)
            {
                var j = i;
                cnf[i].OnWrite = (_, v) =>
                {
                    direction.Value = (direction.Value & ~(1u << j)) | (v & 1) << j;
                    pins.Settle(first + j);
                };
            }
            latch.OnWrite = (old, v) =>
            {
                latch.Value = (old & ~v) | sensed;          // writing 1 clears, unless the pin still says so
                if(ByLatch)
                {
                    detect = false;                         // what is left gives a new edge
                }
                Detect();
            };
            regs.Reg("DETECTMODE").OnWrite = (_, __) => Detect();
            var others = chip.WakesAlready;
            chip.WakesAlready = () => detect || (others != null && others());
        }

        public uint ReadDoubleWord(long offset) => regs.Read(offset + start);
        public void WriteDoubleWord(long offset, uint value) => regs.Write(offset + start, value);

        public override void OnGPIO(int number, bool value)
        {
            base.OnGPIO(number, value);
            pins.Outside(first + number, value);
        }

        // a wire between two pins of the chip: gpio0 Wire 33 34 joins P1.01 and P1.02
        public void Wire(int a, int b) => pins.Wire(a, b);

        // "up", "down" or anything else for none: a resistor on the board
        public void Resistor(int number, string to) => pins.Resistor(first + number, to == "up" ? true : to == "down" ? false : (bool?)null);

        // every pin named ("P0.13 P1.02"), of any port: see NrfPins.States
        public NrfPins Pins => pins;

        public string States(string names) => pins.States(names.Split(' '));

        public double[] State(int number) => pins.State(first + number);

        // nothing outside drives the pin any more
        public void Float(int number)
        {
            pins.Outside(first + number, null);
        }

        private void Outputs(uint v)
        {
            var old = output.Value;
            output.Value = v;
            Settle(old ^ v);
        }

        private void Directions(uint v)
        {
            var old = direction.Value;
            direction.Value = v;
            for(var i = 0; i < 32; i++)
            {
                cnf[i].Value = (cnf[i].Value & ~1u) | (v >> i & 1);
            }
            Settle(old ^ v);
        }

        private void Settle(uint which)
        {
            for(var i = 0; which != 0; i++, which >>= 1)
            {
                if((which & 1) != 0)
                {
                    pins.Settle(first + i);
                }
            }
        }

        public bool IsOutput(int i) => (direction.Value >> i & 1) != 0;
        public bool Out(int i) => (output.Value >> i & 1) != 0;
        public bool? Pull(int i) => (cnf[i].Value >> 2 & 3) == 3 ? true : (cnf[i].Value >> 2 & 3) == 1 ? false : (bool?)null;

        // DRIVE: S0S1, H0S1, S0H1, H0H1, D0S1, D0H1, S0D1, H0D1; D: that level isn't driven
        public bool Drives(int i, bool level)
        {
            var d = cnf[i].Value >> 8 & 7;
            return level ? d < 6 : d != 4 && d != 5;
        }

        public void Show(int i, bool level)
        {
            if(Record && Connections[i].IsSet != level)
            {
                edges.Add($"{chip.Now / 1000} {i} {(level ? 1 : 0)}");
            }
            Connections[i].Set(level);
        }

        public bool Record { get; set; }        // every edge the chip makes on this port: "nanoseconds pin level"
        public void WriteEdges(string file) => System.IO.File.WriteAllLines(file, edges);

        private bool Hears(int i) => (cnf[i].Value & 2) == 0;

        public void Sense()
        {
            uint now = 0;
            for(var i = 0; i < 32; i++)
            {
                var s = cnf[i].Value >> 16 & 3;
                if(s >= 2 && Hears(i) && pins.Level(first + i) == (s == 2))
                {
                    now |= 1u << i;
                }
            }
            if(now != sensed)
            {
                latch.Value |= now & ~sensed;
                sensed = now;
                Detect();
            }
        }

        private void Detect()
        {
            var now = (ByLatch ? latch.Value : sensed) != 0;
            if(now && !detect)
            {
                detect = true;
                pins.Detected?.Invoke(first / 32);
            }
            detect = now;
        }

        private bool ByLatch => regs.Reg("DETECTMODE").Value != 0;

        // it keeps its settings through System OFF and the reset that ends it
        public override void Reset()
        {
            if(chip.Why == "OFF")
            {
                return;
            }
            regs.Reset();
            sensed = 0;
            detect = false;
            for(var i = 0; i < 32; i++)
            {
                pins.Settle(first + i);
                Connections[i].Unset();
            }
        }

        public long Size => 0x300;
        public NrfRegs Registers => regs;

        private readonly List<string> edges = new List<string>();
        private uint sensed;
        private bool detect;
        private readonly int first;
        private readonly long start;             // where the block's window begins in its registers
        private readonly NrfReg output, direction, latch;
        private readonly NrfReg[] cnf;
        private readonly NrfRegs regs;
        private readonly NrfChip chip;
        private readonly NrfPins pins;
    }
}
