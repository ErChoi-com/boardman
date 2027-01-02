//
// The address that I2C and SPI share on Nordic's chips: whichever is switched on answers there.
//
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Core.Structure;
using Antmicro.Renode.Peripherals.Miscellaneous;
using Antmicro.Renode.Peripherals.SPI;
using Antmicro.Renode.Utilities;
using Newtonsoft.Json.Linq;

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
