//
// CCM of Nordic's nRF54L chips.
//
using System;
using System.Linq;

using Antmicro.Renode.Core;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public sealed class Nrf54Ccm : NrfFunction
    {
        public Nrf54Ccm(IMachine machine, string data, string block) : base(machine, data, block)
        {
            regs.On("START", () =>
            {
                var mine = ++run;
                NrfJobs.Soon(regs, () =>
                {
                    if(mine != run)
                    {
                        return;
                    }
                    var error = Work(out var bytes);
                    regs.Reg("ERRORSTATUS").Value = (uint)Math.Max(error, 0);
                    // the result is in memory at once, as the radio may send its beginning while the end is still being worked on
                    regs.After((ulong)(regs.Option("block_us", 0.5) * (2 + (bytes + 15) / 16) * NrfChip.Us), () =>
                    {
                        if(mine == run)
                        {
                            regs.Event(error == 0 ? "END" : "ERROR");
                        }
                    });
                });
            });
            regs.On("STOP", () => run++, 1);
            regs.On("RATEOVERRIDE", () => { });
        }

        public override void Enable(bool on)
        {
            run++;
        }

        private int Work(out int bytes)
        {
            bytes = 0;
            regs.Reg("MACSTATUS").Value = 0;
            var from = new NrfJobs(machine, regs.Reg("IN.PTR").Value);
            var to = new NrfJobs(machine, regs.Reg("OUT.PTR").Value);
            var la = from.Field(2);
            var lm = la == null ? null : from.Field(2);
            if(lm == null)
            {
                return 1;
            }
            var a = from.Field(la[0] | la[1] << 8);
            var n = bytes = lm[0] | lm[1] << 8;
            var m = a == null ? null : from.Field(n);
            if(m == null)
            {
                return 1;
            }
            var code = (int)regs.Field("MODE", "MACLEN").Value;
            var mac = code == 0 ? 0 : 2 + 2 * code;
            var encrypt = regs.Field("MODE", "MODE").Value == 0;
            var ble = regs.Field("MODE", "PROTOCOL").Value == 0;
            var o = new byte[0];
            var error = 0;
            if(n != 0 || !ble && a.Length != 0)                      // an empty Bluetooth packet stays as it is
            {
                if(!encrypt && n < mac + (ble ? 1 : 0))
                {
                    return ble ? 0 : -1;
                }
                var check = a.ToArray();
                if(check.Length > 0)
                {
                    check[0] &= (byte)regs.Reg("ADATAMASK").Value;
                }
                o = NrfCipher.Ccm(NrfCipher.Backwards(regs, "KEY.VALUE", 16), NrfCipher.Backwards(regs, "NONCE.VALUE", 13), check, m, mac, encrypt, out var good);
                regs.Reg("MACSTATUS").Value = !encrypt && good ? 1u : 0;
            }
            else if(!encrypt)
            {
                error = -1;
            }
            return to.Write(la) && to.Write(new[] { (byte)o.Length, (byte)(o.Length >> 8) }) && (a.Length == 0 || to.Write(a)) && (o.Length == 0 || to.Write(o)) ? error : 2;
        }

        private int run;
    }
}
