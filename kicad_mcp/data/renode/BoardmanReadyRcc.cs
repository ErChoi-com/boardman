//
// An STM32 RCC for chips Renode has no RCC class for (STM32L1, and others whose register layout matches none):
// registers that hold what firmware writes, from the SVD's reset values, with the two behaviours a clock setup
// waits on. An oscillator or PLL's ready flag follows its enable bit (CR.HSION -> CR.HSIRDY: the SVD's fields
// X..ON and X..RDY in one register), and the system clock switch status follows the switch (CFGR.SW -> SWS).
// Without them HAL_RCC_OscConfig and HAL_RCC_ClockConfig wait on the flags until their timeout, and code
// without a timeout waits for ever. Clocks are not modelled: no frequency changes anything else.
// The arguments come from the SVD (gen/readyrcc.py, called from svdrepl.generate):
//   resets:   "offset=value;..."                      reset value of each register
//   follows:  "offset:onBit>readyBit;..."             ready bit follows the enable bit, read-only
//   switches: "offset:swBit:width>swsBit;..."         status field follows the switch field, read-only
//   zeros:    "offset=mask;..."                       bits that read 0 (they only clear others)
//   resetFlags: "offset:power:pin:software:watchdog:clear", a register and its bits' numbers: what caused the last reset. Power and pin
//             are set at the start; a reset the program asks for (SYSRESETREQ) sets software and pin, any other watchdog and pin, as
//             the independent watchdog is the one other thing that resets a simulated chip. A 1 written to `clear` clears them.
//
// SPDX-License-Identifier: MIT
//
using System;
using System.Collections.Generic;
using System.Globalization;

using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.IRQControllers;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    [AllowedTranslations(AllowedTranslation.ByteToDoubleWord | AllowedTranslation.WordToDoubleWord)]
    public class BoardmanReadyRcc : IDoubleWordPeripheral, IKnownSize
    {
        public BoardmanReadyRcc(IMachine machine, long size = 0x400, string resets = "", string follows = "",
            string switches = "", string zeros = "", string resetFlags = "", NVIC nvic = null)
        {
            this.nvic = nvic;
            foreach(var item in Items(zeros))
            {
                var kv = item.Split('=');
                zeroBits[Number(kv[0])] = (uint)Number(kv[1]);
            }
            if(resetFlags != "")
            {
                var at = resetFlags.Split(':');
                flagsAt = Number(at[0]);
                flagBits = Array.ConvertAll(at, p => (int)Number(p));
            }
            Size = size;
            foreach(var item in Items(resets))
            {
                var kv = item.Split('=');
                resetValues[Number(kv[0])] = (uint)Number(kv[1]);
            }
            foreach(var item in Items(follows))
            {
                var at = item.Split(':');
                var bits = at[1].Split('>');
                Rule(Number(at[0])).Add(Tuple.Create((int)Number(bits[0]), 1, (int)Number(bits[1])));
            }
            foreach(var item in Items(switches))
            {
                var at = item.Split(':');
                var rest = at[2].Split('>');
                Rule(Number(at[0])).Add(Tuple.Create((int)Number(at[1]), (int)Number(rest[0]), (int)Number(rest[1])));
            }
            Reset();
        }

        public long Size { get; }

        public void Reset()
        {
            var kept = values != null && flagBits != null && values.TryGetValue(flagsAt, out var before) ? before : 0;
            values = new Dictionary<long, uint>(resetValues);
            if(flagBits == null)
            {
                return;
            }
            var all = 1u << flagBits[1] | 1u << flagBits[2] | 1u << flagBits[3] | 1u << flagBits[4];
            values.TryGetValue(flagsAt, out var fresh);
            var software = nvic != null && nvic.SysResetReq;
            // the platform is reset once before it first runs
            values[flagsAt] = fresh & ~all | (used ? kept & all | 1u << flagBits[2] | 1u << flagBits[software ? 3 : 4] : 1u << flagBits[1] | 1u << flagBits[2]);
            if(software) nvic.SysResetReq = false;
        }

        public uint ReadDoubleWord(long offset)
        {
            used = true;
            values.TryGetValue(offset, out var value);
            if(zeroBits.TryGetValue(offset, out var zero)) value &= ~zero;
            if(rules.TryGetValue(offset, out var list))
            {
                foreach(var r in list)       // (source bit, width, target bit): target = source
                {
                    var m = Mask(r.Item2);
                    value = (value & ~(m << r.Item3)) | (((value >> r.Item1) & m) << r.Item3);
                }
            }
            return value;
        }

        public void WriteDoubleWord(long offset, uint value)
        {
            values.TryGetValue(offset, out var old);
            if(rules.TryGetValue(offset, out var list))
            {
                foreach(var r in list)       // the followed bits are the hardware's: a write leaves them
                {
                    var m = Mask(r.Item2) << r.Item3;
                    value = (value & ~m) | (old & m);
                }
            }
            used = true;
            if(flagBits != null && offset == flagsAt)
            {
                var all = 1u << flagBits[1] | 1u << flagBits[2] | 1u << flagBits[3] | 1u << flagBits[4];
                value = value & ~all | ((value & 1u << flagBits[5]) != 0 ? 0 : old & all);
            }
            values[offset] = value;
        }

        private List<Tuple<int, int, int>> Rule(long offset)
        {
            if(!rules.TryGetValue(offset, out var list))
            {
                rules[offset] = list = new List<Tuple<int, int, int>>();
            }
            return list;
        }

        private static uint Mask(int width) => width >= 32 ? 0xFFFFFFFFu : (1u << width) - 1;

        private static IEnumerable<string> Items(string s) =>
            (s ?? "").Split(new[] { ';' }, StringSplitOptions.RemoveEmptyEntries);

        private static long Number(string s)
        {
            s = s.Trim();
            return s.StartsWith("0x", StringComparison.OrdinalIgnoreCase)
                ? long.Parse(s.Substring(2), NumberStyles.HexNumber) : long.Parse(s);
        }

        private Dictionary<long, uint> values;
        private bool used;              // since the machine was made, by the program
        private readonly NVIC nvic;
        private readonly long flagsAt;
        private readonly int[] flagBits;
        private readonly Dictionary<long, uint> zeroBits = new Dictionary<long, uint>();
        private readonly Dictionary<long, uint> resetValues = new Dictionary<long, uint>();
        private readonly Dictionary<long, List<Tuple<int, int, int>>> rules = new Dictionary<long, List<Tuple<int, int, int>>>();
    }
}
