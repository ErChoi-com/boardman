// Gives a peripheral of Renode's the register bits that its model forgets: what the program wrote there reads back.
// Registers and bits: "0x4=0x07000000;...".
using System;
using System.Collections.Generic;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.Bus;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class BoardmanKept : IPeripheral
    {
        public BoardmanKept(IMachine machine, IBusPeripheral of, string bits)
        {
            var kept = bits.Split(';').Select(x => x.Split('=')).ToDictionary(x => Convert.ToInt64(x[0], 16), x => Convert.ToUInt32(x[1], 16));
            machine.StateChanged += (_, state) =>       // the peripheral is on the bus once the whole platform file is loaded
            {
                if(hooked || state.CurrentState != MachineStateChangedEventArgs.State.Started)
                {
                    return;
                }
                hooked = true;
                machine.SystemBus.SetHookBeforePeripheralWrite<uint>(of, (value, offset) =>
                {
                    written[offset] = value;
                    return value;
                });
                machine.SystemBus.SetHookAfterPeripheralRead<uint>(of, (value, offset) =>
                    kept.TryGetValue(offset, out var mask) && written.TryGetValue(offset, out var was) ? value & ~mask | was & mask : value);
            };
        }

        public void Reset()
        {
            written.Clear();
        }

        private readonly Dictionary<long, uint> written = new Dictionary<long, uint>();
        private bool hooked;
    }
}
