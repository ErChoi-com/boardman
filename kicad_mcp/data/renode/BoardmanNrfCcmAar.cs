//
// The address that CCM and AAR share on Nordic's nRF51 and nRF52 chips: whichever is switched on answers there.
//
using System;

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class BoardmanNrfCcmAar : NrfShared
    {
        public BoardmanNrfCcmAar(IMachine machine, string data) : this(machine, data, new NrfCcm(machine, data), new NrfAar(machine, data))
        {
        }

        private BoardmanNrfCcmAar(IMachine machine, string data, NrfCcm ccm, NrfAar aar) : base(machine, data, "CCM", (2, ccm), (3, aar))
        {
            IRQ = new GPIO();
            ccm.Out = aar.Out = () => IRQ.Set(ccm.Line.IsSet || aar.Line.IsSet);
        }

        public GPIO IRQ { get; }
    }
}
