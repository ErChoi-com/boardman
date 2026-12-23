//
// The EXTI of STM32 parts that keep the port select inside the EXTI and separate rising and falling pending
// registers: C0 (RM0490), G0 (RM0444), L5 (RM0438), U5 (RM0456), WBA (RM0493). Renode's STM32WBA_EXTI is the
// only class with this register map, and in Renode 1.17.1 it files every edge in FPR1, does not clear RPR1/FPR1
// on a write of 1, and drops IMR1 (modelgen/reports/gpio_exti.md); STM32F4_EXTI lacks EXTICR and IMR1 here.
//
// Written to those manuals, not to Renode's models:
//   - configurable line x (RTx/FTx exist): a rising edge with RTx set sets RPIFx, a falling edge with FTx set
//     sets FPIFx; writing 1 to SWIx sets RPIFx (SWIER reads 0). RPIFx/FPIFx are cleared by writing 1.
//     The pending bits are set whatever IMx says; the interrupt to the NVIC is IMx AND (RPIFx OR FPIFx).
//   - direct line x (no RTx): the interrupt is the input level AND IMx; it has no pending bit.
//   - lines 0..15 take their input from GPIO pin x of the port EXTICR selects (8 bits per line, EXTICR1-4).
//     Port k drives this block's local receiver k (gpioPortB [0-15] -> exti#1@[0-15]); peripherals drive the
//     other lines with plain wires (rtc AlarmIRQ -> exti@19).
//   - registers: RTSR1 0x00, FTSR1 0x04, SWIER1 0x08, RPR1 0x0C, FPR1 0x10, EXTICR1-4 0x60-0x6C, IMR1 0x80,
//     EMR1 0x84, as in every manual above. A second bank of 32 lines (RTSR2..FPR2, IMR2/EMR2) sits at offsets
//     that differ by family, so they are arguments; -1 when the part has none.
//
// Arguments, from the part's SVD: configurableLines1/2, the RT bits RTSR1/2 has; lines1/2, the IM bits
// IMR1/2 has; bank2Offset, RTSR2's offset (FTSR2, SWIER2, RPR2, FPR2 follow 4 bytes apart); mask2Offset,
// IMR2's offset (EMR2 at +4); mask1Reset/mask2Reset, IMR1/IMR2's reset values (C0: 0xFFF80000). Any other offset (SECCFGR, PRIVCFGR, LOCKR) is logged unhandled.
//
// Planted faults, for checking that the firmware check catches a wrong model (never set in a generated chip):
// faultPendingNotCleared, faultBothEdges (an edge sets RPIF whatever the edge and trigger), faultMaskIgnored.
//
using System.Collections.Generic;
using System.Collections.ObjectModel;

using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.Bus;

namespace Antmicro.Renode.Peripherals.IRQControllers
{
    public class TracewrightExtiG0 : IDoubleWordPeripheral, IKnownSize, IGPIOReceiver, ILocalGPIOReceiver, INumberedGPIOOutput
    {
        public TracewrightExtiG0(IMachine machine, uint configurableLines1, uint lines1, uint configurableLines2 = 0,
            uint lines2 = 0, int bank2Offset = -1, int mask2Offset = -1, uint mask1Reset = 0, uint mask2Reset = 0,
            bool faultPendingNotCleared = false,
            bool faultBothEdges = false, bool faultMaskIgnored = false)
        {
            configurable = new ulong[] { configurableLines1, configurableLines2 };
            exists = new ulong[] { lines1 | configurableLines1, lines2 | configurableLines2 };
            this.bank2Offset = bank2Offset;
            this.mask2Offset = mask2Offset;
            maskReset = new uint[] { mask1Reset & (uint)exists[0], mask2Reset & (uint)exists[1] };
            this.faultPendingNotCleared = faultPendingNotCleared;
            this.faultBothEdges = faultBothEdges;
            this.faultMaskIgnored = faultMaskIgnored;
            var outputs = new Dictionary<int, IGPIO>();
            for(var i = 0; i < 64; i++)
            {
                if(Exists(i))
                {
                    outputs[i] = new GPIO();
                }
            }
            Connections = new ReadOnlyDictionary<int, IGPIO>(outputs);
            Reset();
        }

        public IReadOnlyDictionary<int, IGPIO> Connections { get; }

        public long Size => 0x400;

        public void Reset()
        {
            rising = new uint[2];
            falling = new uint[2];
            pendingRising = new uint[2];
            pendingFalling = new uint[2];
            mask = (uint[])maskReset.Clone();     // the SVD's reset value: C0/G0 direct lines start unmasked
            eventMask = new uint[2];
            portOf = new byte[16];
            level = new bool[64];
            foreach(var r in receivers.Values)
            {
                r.Reset();               // a reset restarts the ports too: their pins read low until driven again
            }
            Update();
        }

        public IGPIOReceiver GetLocalReceiver(int port)
        {
            if(!receivers.TryGetValue(port, out var r))
            {
                r = new PortInput(this, port);
                receivers[port] = r;
            }
            return r;
        }

        // A peripheral's wire to line `line` (a GPIO port uses its local receiver instead).
        public void OnGPIO(int line, bool value)
        {
            if(!Exists(line))
            {
                this.Log(LogLevel.Warning, "Input on line {0}, which this part does not have", line);
                return;
            }
            Input(line, value);
        }

        public uint ReadDoubleWord(long offset)
        {
            int bank;
            switch(Register(offset, out bank))
            {
                case Reg.RTSR: return rising[bank];
                case Reg.FTSR: return falling[bank];
                case Reg.SWIER: return 0;
                case Reg.RPR: return pendingRising[bank];
                case Reg.FPR: return pendingFalling[bank];
                case Reg.IMR: return mask[bank];
                case Reg.EMR: return eventMask[bank];
                case Reg.EXTICR:
                {
                    var first = (int)(offset - 0x60);
                    return (uint)(portOf[first] | portOf[first + 1] << 8 | portOf[first + 2] << 16 | portOf[first + 3] << 24);
                }
            }
            this.Log(LogLevel.Warning, "Unhandled read from offset 0x{0:X}", offset);
            return 0;
        }

        public void WriteDoubleWord(long offset, uint value)
        {
            int bank;
            switch(Register(offset, out bank))
            {
                case Reg.RTSR: rising[bank] = value & (uint)configurable[bank]; break;
                case Reg.FTSR: falling[bank] = value & (uint)configurable[bank]; break;
                case Reg.SWIER: pendingRising[bank] |= value & (uint)configurable[bank]; break;
                case Reg.RPR: if(!faultPendingNotCleared) { pendingRising[bank] &= ~value; } break;
                case Reg.FPR: if(!faultPendingNotCleared) { pendingFalling[bank] &= ~value; } break;
                case Reg.IMR: mask[bank] = value & (uint)exists[bank]; break;
                case Reg.EMR: eventMask[bank] = value & (uint)exists[bank]; break;
                case Reg.EXTICR:
                {
                    var first = (int)(offset - 0x60);
                    for(var i = 0; i < 4; i++)
                    {
                        portOf[first + i] = (byte)(value >> (8 * i));
                        // the line now follows the newly selected port's pin; a change of selection is no edge
                        level[first + i] = receivers.TryGetValue(portOf[first + i], out var r) && r.State(first + i);
                    }
                    break;
                }
                default:
                    this.Log(LogLevel.Warning, "Unhandled write to offset 0x{0:X}, value 0x{1:X}", offset, value);
                    return;
            }
            Update();
        }

        private enum Reg { None, RTSR, FTSR, SWIER, RPR, FPR, IMR, EMR, EXTICR }

        private Reg Register(long offset, out int bank)
        {
            bank = 0;
            switch(offset)
            {
                case 0x00: return Reg.RTSR;
                case 0x04: return Reg.FTSR;
                case 0x08: return Reg.SWIER;
                case 0x0C: return Reg.RPR;
                case 0x10: return Reg.FPR;
                case 0x60: case 0x64: case 0x68: case 0x6C: return Reg.EXTICR;
                case 0x80: return Reg.IMR;
                case 0x84: return Reg.EMR;
            }
            bank = 1;
            if(bank2Offset >= 0 && offset >= bank2Offset && offset < bank2Offset + 0x14 && (offset - bank2Offset) % 4 == 0)
            {
                return new[] { Reg.RTSR, Reg.FTSR, Reg.SWIER, Reg.RPR, Reg.FPR }[(offset - bank2Offset) / 4];
            }
            if(mask2Offset >= 0 && offset == mask2Offset)
            {
                return Reg.IMR;
            }
            if(mask2Offset >= 0 && offset == mask2Offset + 4)
            {
                return Reg.EMR;
            }
            return Reg.None;
        }

        private bool Exists(int line) => line >= 0 && line < 64 && (exists[line / 32] >> (line % 32) & 1) != 0;

        private bool Configurable(int line) => (configurable[line / 32] >> (line % 32) & 1) != 0;

        private void Input(int line, bool value)
        {
            var was = level[line];
            level[line] = value;
            if(Configurable(line) && was != value)
            {
                var bank = line / 32;
                var bit = 1u << (line % 32);
                if(faultBothEdges)
                {
                    pendingRising[bank] |= bit;
                }
                else if(value && (rising[bank] & bit) != 0)
                {
                    pendingRising[bank] |= bit;
                }
                else if(!value && (falling[bank] & bit) != 0)
                {
                    pendingFalling[bank] |= bit;
                }
            }
            Update();
        }

        private void Update()
        {
            foreach(var kv in Connections)
            {
                var line = kv.Key;
                var bank = line / 32;
                var bit = 1u << (line % 32);
                var masked = faultMaskIgnored || (mask[bank] & bit) != 0;
                var active = Configurable(line) ? ((pendingRising[bank] | pendingFalling[bank]) & bit) != 0 : level[line];
                kv.Value.Set(masked && active);
            }
        }

        private class PortInput : IGPIOReceiver
        {
            public PortInput(TracewrightExtiG0 parent, int port)
            {
                this.parent = parent;
                this.port = port;
            }

            public void OnGPIO(int pin, bool value)
            {
                if(pin < 0 || pin >= 16)
                {
                    parent.Log(LogLevel.Warning, "GPIO port {0} pin {1}: only pins 0-15 reach the EXTI", port, pin);
                    return;
                }
                state[pin] = value;
                if(parent.portOf[pin] == port)
                {
                    parent.Input(pin, value);
                }
            }

            public bool State(int pin) => state[pin];

            public void Reset()
            {
                for(var i = 0; i < state.Length; i++)
                {
                    state[i] = false;
                }
            }

            private readonly bool[] state = new bool[16];
            private readonly TracewrightExtiG0 parent;
            private readonly int port;
        }

        private readonly ulong[] configurable;
        private readonly ulong[] exists;
        private readonly int bank2Offset;
        private readonly int mask2Offset;
        private readonly uint[] maskReset;
        private readonly bool faultPendingNotCleared;
        private readonly bool faultBothEdges;
        private readonly bool faultMaskIgnored;
        private readonly Dictionary<int, PortInput> receivers = new Dictionary<int, PortInput>();
        private uint[] rising, falling, pendingRising, pendingFalling, mask, eventMask;
        private byte[] portOf;
        private bool[] level;
    }
}
