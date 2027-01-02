//
// FICR of Nordic's chips: what the factory wrote into each one.
//
using System;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;
using Newtonsoft.Json.Linq;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // Factory data: read-only words. Each simulated chip has its own device address, as real ones do.
    public class BoardmanNrfFicr : NrfBlock
    {
        public BoardmanNrfFicr(IMachine machine, string data, string block = "FICR", ulong deviceAddress = 0) : base(machine, data, block, false)
        {
            foreach(var v in (regs.Options["values"] as JObject)?.Properties() ?? Enumerable.Empty<JProperty>())
            {
                regs.Reg(v.Name).Reset = regs.Reg(v.Name).Value = (uint)(ulong)v.Value;
            }
            if(deviceAddress == 0)
            {
                deviceAddress = 0xC0B0A2D00000 + (ulong)(++made);
            }
            DeviceAddress = deviceAddress;
        }

        // words that Nordic's start-up code reads and the manual doesn't list: the chip's config has them by address
        public override uint ReadDoubleWord(long offset)
        {
            var hidden = regs.Options["unlisted"]?["0x" + offset.ToString("X")];
            return hidden != null ? (uint)hidden : base.ReadDoubleWord(offset);
        }

        public override void WriteDoubleWord(long offset, uint value)
        {
            this.Log(LogLevel.Warning, "FICR can't be written");
        }

        public ulong DeviceAddress
        {
            get => regs.Reg(Low).Value | (ulong)regs.Reg(High).Value << 32;
            set
            {
                regs.Reg(Low).Reset = regs.Reg(Low).Value = (uint)value;
                regs.Reg(High).Reset = regs.Reg(High).Value = (uint)(value >> 32);
            }
        }

        private string Low => regs.Has("DEVICEADDR0") ? "DEVICEADDR0" : "BLE.ADDR0";
        private string High => regs.Has("DEVICEADDR1") ? "DEVICEADDR1" : "BLE.ADDR1";
        private static int made;
    }
}
