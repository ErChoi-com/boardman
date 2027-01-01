//
// The clocks of an STM32 as its program sets them: on each write to the RCC it works out the core's clock and the timers', and gives them to
// SysTick, to each timer and, as instructions a second, to the processor. Renode's chip files give all of these one fixed rate instead.
//
// The clock tree is data: `tree` is the path of the chip's description (kicad_mcp/data/renode/chips/<chip>.json), whose "clocks" names each
// clock. A name's value is a number; a product of others, left to right ("PLLIN*PLLN/PLLP"); a field of the RCC ({"at": [offset, first
// bit, width], and "values": what each code stands for, or "plus": what is added to it}); or a choice ({"by": a field, "of": names}).
// HSE is the crystal's or the outside clock's frequency. SYSCLK, HCLK, TIMER1 and TIMER2 (the timers below `apb2_from` and from it on)
// have to be there.
//
// said, saidTimer1, saidTimer2: the core's clock and the timers' by the program's pin file, in Hz; they hold until the program sets its
// clock itself, the first also where the crystal's frequency isn't known. hse 0: not known. cyclesPerInstruction: how many clocks an instruction takes, on average (0: the processor's
// speed stays as it is).
//
// SPDX-License-Identifier: MIT
//
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.CPU;
using Antmicro.Renode.Peripherals.IRQControllers;
using Newtonsoft.Json.Linq;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class BoardmanClocks : IPeripheral
    {
        public BoardmanClocks(IMachine machine, IBusPeripheral rcc, NVIC nvic, ICPU cpu, string tree, ulong hse = 0, ulong said = 0,
            ulong saidTimer1 = 0, ulong saidTimer2 = 0, double cyclesPerInstruction = 0)
        {
            this.machine = machine;
            this.rcc = (IDoubleWordPeripheral)rcc;
            this.nvic = nvic;
            this.cpu = cpu as BaseCPU;
            this.hse = hse;
            this.said = said;
            this.saidTimer1 = saidTimer1;
            this.saidTimer2 = saidTimer2;
            CyclesPerInstruction = cyclesPerInstruction;
            clocks = (JObject)JObject.Parse(File.ReadAllText(tree))["clocks"];
            apb2From = Convert.ToUInt64((string)clocks["apb2_from"], 16);
            // the RCC and the timers are on the bus only once the whole platform file is loaded: wait for the first start
            machine.StateChanged += (_, state) =>
            {
                if(timers != null || state.CurrentState != MachineStateChangedEventArgs.State.Started)
                {
                    return;
                }
                timers = machine.GetPeripheralsOfType<IHasFrequency>().Where(t => t is IBusPeripheral && machine.GetLocalName((IPeripheral)t).StartsWith("timer"))
                    .ToDictionary(t => t, t => machine.SystemBus.GetRegistrationPoints((IBusPeripheral)t).First().Range.StartAddress >= apb2From);
                machine.SystemBus.SetHookBeforePeripheralWrite<uint>(rcc, (value, offset) =>
                {
                    written[offset] = value;        // Renode's RCCs don't give back every field
                    Follow();
                    return value;
                });
                Follow();
            };
        }

        public void Reset()
        {
            first = null;
            written.Clear();
            if(timers != null)
            {
                machine.LocalTimeSource.ExecuteInNearestSyncedState(_ => Follow());
            }
        }

        public double CyclesPerInstruction { get; set; }

        // The core's clock in Hz as the registers have it, 0 where it comes from a crystal of unknown frequency; where it comes from; the Hz simulated.
        public string Told => $"{computed};{Origin()};{core}";

        private void Follow()
        {
            var now = Settings();
            first = first ?? now;
            unknown = false;
            double hclk, slow, fast;
            used.Clear();
            try
            {
                var sysclk = Value("SYSCLK");
                hclk = Value("HCLK");
                slow = Value("TIMER1") / hclk;
                fast = Value("TIMER2") / hclk;
                unknown = double.IsNaN(hclk);
                computed = unknown ? 0 : (ulong)Math.Round(hclk);
                if(unknown || double.IsNaN(slow))
                {
                    // the ratios hold for any frequency of the crystal
                    Assume(() => { var h = Value("HCLK"); slow = Value("TIMER1") / h; fast = Value("TIMER2") / h; hclk = h; });
                }
            }
            catch(DivideByZeroException)
            {
                return;                     // half set up
            }
            slow *= hclk;
            fast *= hclk;
            if(said > 0 && now == first)
            {
                hclk = said;
                slow = saidTimer1 > 0 ? saidTimer1 : slow;
                fast = saidTimer2 > 0 ? saidTimer2 : fast;
            }
            else if(said > 0 && unknown)
            {
                slow *= said / hclk;
                fast *= said / hclk;
                hclk = said;
            }
            core = (ulong)Math.Round(hclk);
            if(core == 0)
            {
                return;
            }
            nvic.Frequency = core;
            foreach(var t in timers)
            {
                t.Key.Frequency = (ulong)Math.Round(t.Value ? fast : slow);
            }
            if(CyclesPerInstruction > 0 && cpu != null)
            {
                cpu.PerformanceInMips = (uint)Math.Max(1, Math.Round(hclk / 1e6 / CyclesPerInstruction));
            }
        }

        private void Assume(Action work)
        {
            var was = hse;
            hse = (ulong)clocks["hse_usual"];
            work();
            hse = was;
        }

        private string Settings() => string.Join(",", Fields(clocks).Select(f => Field(f)));

        private static IEnumerable<JObject> Fields(JObject all) => all.Properties().Select(p => p.Value as JObject).Where(o => o?["at"] != null);

        private uint Field(JObject f)
        {
            var at = (JArray)f["at"];
            var offset = (long)at[0];
            var value = written.TryGetValue(offset, out var v) ? v : rcc.ReadDoubleWord(offset);
            return value >> (int)at[1] & (1u << (int)at[2]) - 1;
        }

        private double Value(string name)
        {
            if(name == "HSE")
            {
                used.Add(name);
                return hse == 0 ? double.NaN : hse;
            }
            if(double.TryParse(name, out var number))
            {
                return number;
            }
            var said = clocks[name] ?? throw new KeyNotFoundException($"the clock tree has no {name}");
            switch(said.Type)
            {
            case JTokenType.Integer:
            case JTokenType.Float:
                used.Add(name);
                return (double)said;
            case JTokenType.String:
                return Product((string)said);
            }
            if(said["at"] != null)
            {
                var code = Field((JObject)said);
                return said["values"] != null ? (double)said["values"][(int)Math.Min(code, said["values"].Count() - 1)] : code + (double)(said["plus"] ?? 0);
            }
            return Product((string)said["of"][(int)Math.Min(Field((JObject)clocks[(string)said["by"]]), said["of"].Count() - 1)]);
        }

        private double Product(string text)
        {
            var result = 1.0;
            var divide = false;
            var start = 0;
            for(var i = 0; i <= text.Length; i++)
            {
                if(i < text.Length && text[i] != '*' && text[i] != '/')
                {
                    continue;
                }
                var v = Value(text.Substring(start, i - start));
                if(divide && v == 0)
                {
                    throw new DivideByZeroException();
                }
                result = divide ? result / v : result * v;
                divide = i < text.Length && text[i] == '/';
                start = i + 1;
            }
            return result;
        }

        private string Origin()
        {
            var by = clocks["SYSCLK"];
            var source = (string)by["of"][(int)Math.Min(Field((JObject)clocks[(string)by["by"]]), by["of"].Count() - 1)];
            used.Clear();
            Value("SYSCLK");
            var from = used.LastOrDefault();
            return from == null || from == source ? source : $"{source} from {from}";
        }

        private ulong core, computed, hse;
        private string first;
        private bool unknown;
        private readonly Dictionary<long, uint> written = new Dictionary<long, uint>();
        private Dictionary<IHasFrequency, bool> timers;
        private readonly List<string> used = new List<string>();
        private readonly ulong said, saidTimer1, saidTimer2, apb2From;
        private readonly JObject clocks;
        private readonly IMachine machine;
        private readonly IDoubleWordPeripheral rcc;
        private readonly NVIC nvic;
        private readonly BaseCPU cpu;
    }
}
