//
// The address that CCM and AAR share on Nordic's nRF54L chips: whichever is switched on answers there.
//
using System;

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // CCM and AAR have one address; ENABLE says which of them is there.
    public class BoardmanNrf54CcmAar : NrfShared
    {
        public BoardmanNrf54CcmAar(IMachine machine, string data, string ccm, string aar) : this(machine, data, ccm, new Nrf54Ccm(machine, data, ccm), new Nrf54Aar(machine, data, aar))
        {
        }

        private BoardmanNrf54CcmAar(IMachine machine, string data, string block, NrfFunction ccm, NrfFunction aar) : base(machine, data, block, (2, ccm), (3, aar))
        {
            IRQ = new GPIO();
            ccm.Out = aar.Out = () => IRQ.Set(ccm.Line.IsSet || aar.Line.IsSet);
        }

        public GPIO IRQ { get; }
    }
}
