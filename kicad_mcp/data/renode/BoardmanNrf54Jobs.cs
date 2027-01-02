//
// The job lists that the encryption blocks of Nordic's nRF54L chips work along, and CCM for a job.
//
using System;
using System.Collections.Generic;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.Bus;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    // A list of jobs, each a pointer, a length of 24 bits and a mark, up to a pointer of 0.
    public sealed class NrfJobs
    {
        public NrfJobs(IMachine machine, uint list)
        {
            bus = machine.SystemBus;
            next = list;
        }

        // A block reads its list a moment after START. Programs rely on that: a compiler may put the last words of a list after the store that starts the block.
        public static void Soon(NrfRegs regs, Action run) => regs.After(regs.OptionPs("fetch_us", 0.25), run);

        // some bytes out of the list, over the jobs' borders
        public byte[] Take(int n)
        {
            var o = new List<byte>();
            while(o.Count < n)
            {
                if(left == 0 && !Job())
                {
                    return null;
                }
                var some = Math.Min(left, n - o.Count);
                o.AddRange(bus.ReadBytes(at, some));
                at += (uint)some;
                left -= some;
            }
            return o.ToArray();
        }

        // into the next job or jobs; false when they end before the data
        public bool Write(byte[] data, bool fresh = true)
        {
            if(fresh)
            {
                left = 0;
            }
            var done = 0;
            while(done < data.Length)
            {
                if(left == 0 && !Job())
                {
                    return false;
                }
                var some = Math.Min(left, data.Length - done);
                bus.WriteBytes(data.Skip(done).Take(some).ToArray(), at);
                at += (uint)some;
                left -= some;
                done += some;
            }
            return true;
        }

        // all of one field: the jobs up to where the mark changes
        public byte[] Field(int n)
        {
            left = 0;
            return n == 0 ? new byte[0] : Take(n);
        }

        private bool Job()
        {
            do
            {
                at = bus.ReadDoubleWord(next);
                if(at == 0)
                {
                    return false;
                }
                left = (int)(bus.ReadDoubleWord(next + 4) & 0xFFFFFF);
                next += 8;
            }
            while(left == 0);
            return true;
        }

        private uint next, at;
        private int left;
        private readonly IBusController bus;
    }

    public static class NrfCipher
    {
        // The key and nonce registers hold the last byte first.
        public static byte[] Backwards(NrfRegs regs, string name, int bytes)
        {
            return Enumerable.Range(0, bytes).Select(i => (byte)(regs.Reg($"{name}{i / 4}").Value >> i % 4 * 8)).Reverse().ToArray();
        }

        // RFC 3610 with a length of two bytes
        public static byte[] Ccm(byte[] key, byte[] nonce, byte[] a, byte[] m, int mac, bool encrypt, out bool good)
        {
            var body = encrypt ? m : m.Take(m.Length - mac).ToArray();
            var other = new byte[body.Length];
            for(var i = 0; i < body.Length; i += 16)
            {
                var s = NrfAes.Block(key, Counter(1, nonce, i / 16 + 1));
                for(var j = i; j < Math.Min(body.Length, i + 16); j++)
                {
                    other[j] = (byte)(body[j] ^ s[j - i]);
                }
            }
            var plain = encrypt ? body : other;
            var flags = (byte)((a.Length > 0 ? 0x40 : 0) | (mac > 0 ? (mac - 2) / 2 << 3 : 0) | 1);
            var x = NrfAes.Block(key, Counter(flags, nonce, plain.Length));
            var lead = a.Length == 0 ? new byte[0] : new[] { (byte)(a.Length >> 8), (byte)a.Length }.Concat(a).ToArray();
            foreach(var part in new[] { lead, plain })
            {
                for(var i = 0; i < part.Length; i += 16)
                {
                    for(var j = i; j < Math.Min(i + 16, part.Length); j++)
                    {
                        x[j - i] ^= part[j];
                    }
                    x = NrfAes.Block(key, x);
                }
            }
            var s0 = NrfAes.Block(key, Counter(1, nonce, 0));
            var tag = Enumerable.Range(0, mac).Select(i => (byte)(x[i] ^ s0[i])).ToArray();
            good = encrypt || tag.SequenceEqual(m.Skip(body.Length));
            return encrypt ? other.Concat(tag).ToArray() : other;
        }

        private static byte[] Counter(byte flags, byte[] nonce, int n)
        {
            return new[] { flags }.Concat(nonce).Concat(new[] { (byte)(n >> 8), (byte)n }).ToArray();
        }
    }
}
