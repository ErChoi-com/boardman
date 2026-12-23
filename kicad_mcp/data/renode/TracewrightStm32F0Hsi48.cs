//
// The 48 MHz oscillator of STM32F04x/F07x/F09x, which Renode's STM32F0_RCC leaves out: RCC_CR2 bits
// HSI48ON (16) and HSI48RDY (17). A USB driver switches it on and waits for it, for ever in some
// drivers. Everything else in the RCC stays Renode's.
//
// SPDX-License-Identifier: MIT
//
using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.Bus;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class TracewrightStm32F0Hsi48 : IPeripheral
    {
        public TracewrightStm32F0Hsi48(IMachine machine, IBusPeripheral rcc)
        {
            // the RCC is on the bus only once the whole platform file is loaded: wait for the first start
            machine.StateChanged += (_, state) =>
            {
                if(hooked || state.CurrentState != MachineStateChangedEventArgs.State.Started)
                {
                    return;
                }
                hooked = true;
                var cr2 = new Range(0x34, 4);
                var bus = machine.SystemBus;
                bus.SetHookBeforePeripheralWrite<uint>(rcc, (value, offset) => { on = (value & On) != 0; return value & ~(On | Ready); }, cr2);
                bus.SetHookAfterPeripheralRead<uint>(rcc, (value, offset) => (value & ~(On | Ready)) | (on ? On | Ready : 0), cr2);
            };
        }

        public void Reset()
        {
            on = false;
        }

        private bool hooked;
        private bool on;

        private const uint On = 1u << 16;
        private const uint Ready = 1u << 17;
    }
}
