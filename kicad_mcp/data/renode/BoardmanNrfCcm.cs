//
// CCM of Nordic's nRF51 and nRF52 chips: encrypts and checks a packet, also while the radio takes it in.
//
using System;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.Bus;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public sealed class NrfCcm : NrfFunction
    {
        public NrfCcm(IMachine machine, string data) : base(machine, data, "CCM")
        {
            regs.On("KSGEN", () =>
            {
                var mine = ++run;
                // the result of a sending job is in memory at once, as the radio may read it while the key stream still runs on a real chip
                var both = (regs.Reg("SHORTS").Value & 1) != 0;
                if(both && !Decrypts)
                {
                    Encrypt();
                }
                regs.After(regs.OptionPs("keystream_us", 50), () =>
                {
                    if(mine == run)
                    {
                        already = both && !Decrypts;
                        regs.Event("ENDKSGEN");
                        already = false;
                    }
                });
            });
            regs.On("CRYPT", Crypt);
            regs.On("STOP", () => run++, 1);
            regs.On("RATEOVERRIDE", () => { });
        }

        public override void Enable(bool on)
        {
            run++;
        }

        private bool Decrypts => regs.Field("MODE", "MODE").Value == 1;

        private void Crypt()
        {
            var mine = ++run;
            Action done = () =>
            {
                if(mine == run)
                {
                    regs.Event("ENDCRYPT");
                }
            };
            if(!Decrypts)
            {
                if(!already)
                {
                    Encrypt();
                }
                regs.After(PacketTime(machine.SystemBus.ReadByte(regs.Reg("INPTR").Value + 1u) + 4u), done);
                return;
            }
            var radio = BoardmanNrfRadio.Of(chip);
            if(radio != null && radio.Fills(regs.Reg("INPTR").Value))
            {
                radio.PacketDone = () =>
                {
                    radio.PacketDone = null;
                    if(mine == run)
                    {
                        Decrypt();
                        regs.Event("ENDCRYPT");
                    }
                };
                return;
            }
            regs.After(PacketTime(machine.SystemBus.ReadByte(regs.Reg("INPTR").Value + 1u)), () =>
            {
                if(mine == run)
                {
                    Decrypt();
                    done();
                }
            });
        }

        // no longer than the packet takes on the air at the chosen rate
        private ulong PacketTime(uint bytes)
        {
            var rate = regs.Field("MODE", "DATARATE").Value;
            return (ulong)((bytes + 2) * 8 * (rate == 1 ? 0.5 : rate == 2 ? 8 : rate == 3 ? 2 : 1) * NrfChip.Us);
        }

        private int Most => regs.Field("MODE", "LENGTH").On ? (int)regs.Reg("MAXPACKETSIZE").Value : 27;

        private (byte[] Key, byte[] Nonce) Job()
        {
            var c = machine.SystemBus.ReadBytes(regs.Reg("CNFPTR").Value, 33);
            var nonce = new byte[13];
            Array.Copy(c, 16, nonce, 0, 5);
            nonce[4] = (byte)((nonce[4] & 0x7F) | (c[24] & 1) << 7);
            Array.Copy(c, 25, nonce, 5, 8);
            return (c.Take(16).ToArray(), nonce);
        }

        private byte Header(byte b) => (byte)(b & (regs.Has("HEADERMASK") ? regs.Reg("HEADERMASK").Value : 0xE3));

        private void Encrypt()
        {
            var bus = machine.SystemBus;
            ulong from = regs.Reg("INPTR").Value, to = regs.Reg("OUTPTR").Value;
            var head = bus.ReadBytes(from, 3);
            var n = Math.Min((int)head[1], Most);
            if(n == 0)
            {
                bus.WriteBytes(head, to);
                return;
            }
            var (key, nonce) = Job();
            var plain = bus.ReadBytes(from + 3, n);
            var mic = Mic(key, nonce, Header(head[0]), plain);
            var body = CounterMode(key, nonce, plain);
            bus.WriteBytes(new[] { head[0], (byte)(n + 4), head[2] }.Concat(body).Concat(mic).ToArray(), to);
        }

        private void Decrypt()
        {
            var bus = machine.SystemBus;
            ulong from = regs.Reg("INPTR").Value, to = regs.Reg("OUTPTR").Value;
            var head = bus.ReadBytes(from, 3);
            var status = regs.Reg("MICSTATUS");
            if(head[1] == 0)
            {
                bus.WriteBytes(head, to);
                status.Value = 1;
                return;
            }
            var n = Math.Min(head[1] - 4, Most);
            status.Value = 0;
            if(n <= 0)
            {
                bus.WriteBytes(new byte[] { head[0], 0, head[2] }, to);
                return;
            }
            var (key, nonce) = Job();
            var data = bus.ReadBytes(from + 3, n + 4);
            var plain = CounterMode(key, nonce, data.Take(n).ToArray());
            status.Value = Mic(key, nonce, Header(head[0]), plain).SequenceEqual(data.Skip(n)) ? 1u : 0;
            bus.WriteBytes(new[] { head[0], (byte)n, head[2] }.Concat(plain).ToArray(), to);
        }

        // AES-CCM as the Bluetooth specification has it (Vol 6 Part E): 4 bytes of MIC, a 2-byte length, one byte of header that is only checked
        private static byte[] CounterMode(byte[] key, byte[] nonce, byte[] data)
        {
            var o = new byte[data.Length];
            for(var i = 0; i < data.Length; i += 16)
            {
                var s = NrfAes.Block(key, Counter(1, nonce, i / 16 + 1));
                for(var j = i; j < Math.Min(data.Length, i + 16); j++)
                {
                    o[j] = (byte)(data[j] ^ s[j - i]);
                }
            }
            return o;
        }

        private static byte[] Mic(byte[] key, byte[] nonce, byte header, byte[] plain)
        {
            var x = NrfAes.Block(key, Counter(0x49, nonce, plain.Length));
            x[1] ^= 1;
            x[2] ^= header;
            x = NrfAes.Block(key, x);
            for(var i = 0; i < plain.Length; i += 16)
            {
                for(var j = i; j < Math.Min(i + 16, plain.Length); j++)
                {
                    x[j - i] ^= plain[j];
                }
                x = NrfAes.Block(key, x);
            }
            var s = NrfAes.Block(key, Counter(1, nonce, 0));
            return Enumerable.Range(0, 4).Select(i => (byte)(x[i] ^ s[i])).ToArray();
        }

        private static byte[] Counter(byte flags, byte[] nonce, int n)
        {
            return new[] { flags }.Concat(nonce).Concat(new[] { (byte)(n >> 8), (byte)n }).ToArray();
        }

        private int run;
        private bool already;
    }
}
