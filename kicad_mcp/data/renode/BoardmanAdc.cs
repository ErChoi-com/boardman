//
// One STM32 ADC built from sections, configured per chip by a recipe (modelgen/adc/PLAN.md).
//
// The recipe (JSON, path given as the 'recipe' argument) names every register of the block with its offset and
// reset value, every field the sections use (role -> register, first bit, width), and for each section the
// version the chip has. This file holds the sections; it holds no chip and no family. A section version is
// written to the reference manuals cited in the recipe; what a recipe marks "not known" is logged when used.
//
// Sections and their versions (the names are the recipe's):
//   power        none            nothing to do before enabling
//                adon_wakeup     the first ADON=1 wakes the ADC; a later ADON=1 while on starts a conversion (F1)
//                regulator       ADVREGEN must be set before calibration or enable
//                deeppwd_regulator  DEEPPWD (set at reset) must be cleared, then ADVREGEN set; where the chip has
//                                LDORDY, it says when the regulator is up
//   calibration  none
//                rstcal_cal      RSTCAL, then CAL; both set by software and cleared by hardware when done (F1)
//                adcal           ADCAL set while disabled, cleared by hardware when done; optional EOCAL flag;
//                                optional calibration factor field, writable as 'factor_writable' says, or a table
//                                of them read through an index field ('factor_table')
//   enable       adon            ADON=1 is on (with power: adon_wakeup above); ADON=0 is off
//                adon_adons      ADON as above, and the read-only flag ADONS follows it once the ADC is on or off (L1)
//                aden_adrdy      ADEN=1 sets ADRDY once on; ADDIS=1 turns off, cleared by hardware when off
//   start        swstart         SWSTART starts the regular group (cleared by hardware when it starts); 'requires'
//                                lists field values that must hold for it to count
//                adstart         ADSTART starts; cleared by hardware at the end of the group unless continuous
//   channels     sqr             a sequence: L (count-1) and SQ1.. slots; with 'write_stops', writing one of its
//                                registers stops the conversions, and RCNR is 1 until the new sequence is taken (L1)
//                chselr_mask     a channel mask, converted lowest first (highest first with SCANDIR=1)
//                chselr_mask_or_seq  CHSELRMOD=0: the mask; =1: up to 8 slots of 4 bits, 0xF ends the list;
//                                a write to CHSELR sets CCRDY
//   flags        each flag (EOC, EOS, OVR, STRT, ADRDY, EOCAL, CCRDY, ...): its field and how software clears it
//                (write0, write1, read_dr); EOC 'when': each conversion, or the end of the group ('eocs' picks
//                per the EOCS field)
//   overrun      'when': always | dma_or_eocs (F4: only when DMA=1 or EOCS=1) | never; 'keep': what DR holds,
//                old | new | ovrmod (OVRMOD=0 old, 1 new) | not_known (new is kept and a warning logged);
//                'on': eoc_set (a conversion ends while EOC is set) | dr_unread (DR not yet read);
//                'stops': the conversion in progress is aborted; 'blocks': dma (DMA requests stop until OVR is
//                cleared) | dma_and_starts (starts are ignored too) | no. With keep=ovrmod and OVRMOD=0, results are
//                discarded while OVR stays set
//   data         DR, resolution (a field and its values, or fixed), ALIGN or a left shift ('left_shift'), and 'fifo':
//                how many results DR holds while OVRMOD=0; a read of DR takes the oldest and clears EOC, whatever is left
//   offset       none | not_modelled | subtract | subtract_or_add: up to four channels' results are changed by OFFSETy
//   wait         none | until_read: with 'field' at 'value', the next conversion waits until DR is read or EOC cleared
//   dma          the enable field; a DMA request per conversion through dmaPeripheral/dmaChannel (Renode's IDMA)
//                and on the DMARequest GPIO
//   interrupts   pairs of flag and enable field; IRQ = any flag set with its enable set
//   stop         adon_off (ADON=0) | adstp (ADSTP stops, cleared by hardware when stopped)
//
// What the recipe lists under not_modelled (the injected group, oversampling, ...) is logged when software sets it.
//
// Planted faults, for checking that the tests catch a wrong model (never set in a generated chip):
// faultFlagNotCleared (EOC stays set), faultCalibrationNeverEnds, faultWrongChannelOrder, faultConvertWhileOff.
//
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.DMA;
using Antmicro.Renode.Time;
using Newtonsoft.Json.Linq;

namespace Antmicro.Renode.Peripherals.Analog
{
    public class BoardmanAdc : IDoubleWordPeripheral, IWordPeripheral, IBytePeripheral, IKnownSize
    {
        public BoardmanAdc(IMachine machine, string recipe, double referenceVoltage = 3.3, IDMA dmaPeripheral = null,
            int dmaChannel = 0, bool faultFlagNotCleared = false, bool faultCalibrationNeverEnds = false,
            bool faultWrongChannelOrder = false, bool faultConvertWhileOff = false, uint calibrationFactor = 0x40,
            ulong conversionMicroseconds = 20, double adcClockHz = 4000000, ulong stepMicroseconds = 1)
        {
            this.stepMicroseconds = stepMicroseconds;
            this.adcClockHz = adcClockHz;
            this.conversionMicroseconds = conversionMicroseconds;
            this.calibrationFactor = calibrationFactor;
            this.machine = machine;
            this.referenceVoltage = referenceVoltage;
            this.dma = dmaPeripheral;
            this.dmaChannel = dmaChannel;
            this.faultFlagNotCleared = faultFlagNotCleared;
            this.faultCalibrationNeverEnds = faultCalibrationNeverEnds;
            this.faultWrongChannelOrder = faultWrongChannelOrder;
            this.faultConvertWhileOff = faultConvertWhileOff;
            r = JObject.Parse(File.ReadAllText(recipe));
            Size = Num(r["size"], 0x400);
            foreach(var p in (JObject)r["registers"])
            {
                var off = Num(p.Value["offset"], 0);
                regName[off] = regName.ContainsKey(off) ? regName[off] : p.Key;   // the first of an alias pair
                regOffset[p.Key] = off;
                resetValue[off] = (uint)Num(p.Value["reset"], 0);
            }
            foreach(var p in (JObject)r["fields"])
            {
                var a = (JArray)p.Value;
                fields[p.Key] = Tuple.Create((string)a[0], (int)a[1], a.Count > 2 ? (int)a[2] : 1);
            }
            sections = (JObject)r["sections"];
            notModelled = (r["not_modelled"] as JObject)?.Properties().Where(p => IsField(p.Name))
                .ToDictionary(p => p.Name, p => (string)p.Value) ?? new Dictionary<string, string>();
            foreach(var p in (sections["calibration"]?["factor_table"]?["values"] as JObject)?.Properties()
                ?? Enumerable.Empty<JProperty>())
            {
                factorTable[uint.Parse(p.Name)] = (uint)Num(p.Value, 0);
            }
            IRQ = new GPIO();
            DMARequest = new GPIO();
            DMARequest2 = new GPIO();
            Reset();
        }

        public void Reset()
        {
            values.Clear();
            foreach(var p in resetValue)
            {
                values[p.Key] = p.Value;
            }
            powered = false;
            channelConfigPending = false;
            calibrationEnd = double.MinValue / 2;
            StopConverting();
            pendingData = false;
            results.Clear();
            UpdateIrq();
        }

        // Test and harness interface: the voltage on a channel, in volts.
        public void SetChannelVolts(int channel, double volts)
        {
            channelVolts[channel] = volts;
        }

        public uint ReadDoubleWord(long offset)
        {
            var v = values.TryGetValue(offset, out var x) ? x : 0u;
            if(!regName.ContainsKey(offset))
            {
                this.Log(LogLevel.Warning, "Read of offset 0x{0:X}, which the recipe does not name", offset);
                return 0;
            }
            if(FactorTableAt(offset))
            {
                return FactorFromTable();
            }
            if(IsField("DR_DATA") && offset == RegOf("DR_DATA"))
            {
                if(results.Count > 0)
                {
                    results.Dequeue();
                    if(results.Count > 0) values[offset] = results.Peek();      // else DR keeps what it showed
                }
                foreach(var f in FlagsClearedBy("read_dr"))
                {
                    if(!(faultFlagNotCleared && f == "EOC"))
                    {
                        Set(f, 0);
                    }
                }
                DataTreated();
                UpdateIrq();
            }
            return v;
        }

        // 16- and 8-bit reads: ST's HAL reads DR by half-word DMA (stm32g4xx_hal_adc.c with
        // DMA_PDATAALIGN_HALFWORD), which works on the chip; the reference manuals do not state the access width.
        // A read has the side effects of the 32-bit read of its register. A narrow write is not known: logged, ignored.
        public ushort ReadWord(long offset)
        {
            return (ushort)(ReadDoubleWord(offset & ~3L) >> (int)(8 * (offset & 2)));
        }

        public byte ReadByte(long offset)
        {
            return (byte)(ReadDoubleWord(offset & ~3L) >> (int)(8 * (offset & 3)));
        }

        public void WriteWord(long offset, ushort value)
        {
            this.Log(LogLevel.Warning, "16-bit write 0x{0:X} to 0x{1:X}: not known from the manual, ignored", value, offset);
        }

        public void WriteByte(long offset, byte value)
        {
            this.Log(LogLevel.Warning, "8-bit write 0x{0:X} to 0x{1:X}: not known from the manual, ignored", value, offset);
        }

        public void WriteDoubleWord(long offset, uint value)
        {
            if(!regName.ContainsKey(offset))
            {
                this.Log(LogLevel.Warning, "Write 0x{0:X} to offset 0x{1:X}, which the recipe does not name", value, offset);
                return;
            }
            var old = values.TryGetValue(offset, out var x) ? x : 0u;
            var keep = 0u;      // bits software cannot change by this write: flags and hardware-cleared commands
            var neu = value;
            foreach(var f in FlagFields())
            {
                if(RegOf(f) != offset)
                {
                    continue;
                }
                var m = Mask(f);
                var how = Clear(f);
                keep |= m;
                var was = old & m;
                if(how == "write0")
                {
                    neu = (neu & ~m) | (was & value);                  // a 0 clears, a 1 keeps
                }
                else if(how == "write1")
                {
                    neu = (neu & ~m) | (was & ~value);                 // a 1 clears
                }
                else
                {
                    neu = (neu & ~m) | was;
                }
                if(faultFlagNotCleared && f == "EOC")
                {
                    neu |= was;
                }
            }
            foreach(var f in CommandFields())
            {
                if(RegOf(f) == offset)
                {
                    neu |= old & Mask(f);                      // set by software, cleared by hardware: a 0 does nothing
                }
            }
            if(Section("calibration") == "adcal" && IsField("CALFACT") && RegOf("CALFACT") == offset)
            {
                var ok = Str(sections["calibration"]?["factor_writable"]) ?? "always";
                var on = Enabled();
                if((ok == "enabled_only" && !on) || (ok == "disabled_only" && on))
                {
                    neu = (neu & ~Mask("CALFACT")) | (old & Mask("CALFACT"));
                }
            }
            values[offset] = neu;
            foreach(var f in notModelled.Keys)
            {
                if(RegOf(f) == offset && (neu & Mask(f)) != 0 && (old & Mask(f)) == 0)
                {
                    Log($"{f} set: {notModelled[f]} is not modelled");
                }
            }
            if(IsField("EOC") && RegOf("EOC") == offset && (old & Mask("EOC")) != 0 && (neu & Mask("EOC")) == 0)
            {
                DataTreated();
            }
            if(SequenceRegister(offset))
            {
                if(!converting) position = 0;                   // a discontinuous sequence starts over
                if(Str(sections["channels"]["write_stops"]) == "yes")
                {
                    StopConverting();
                    RegularNotReady();
                }
            }
            if(IsField("RCNR") && IsField("OVR") && RegOf("OVR") == offset && (old & Mask("OVR")) != 0 && (neu & Mask("OVR")) == 0)
            {
                RegularNotReady();
            }
            Commands(offset, old, neu, value);
            if(Section("channels") == "chselr_mask_or_seq" && IsField("CCRDY"))
            {
                var changed = (IsField("CHSELR") && offset == RegOf("CHSELR"))
                    || (IsField("CHSELRMOD") && offset == RegOf("CHSELRMOD") && ((old ^ neu) & Mask("CHSELRMOD")) != 0)
                    || (IsField("SCANDIR") && offset == RegOf("SCANDIR") && ((old ^ neu) & Mask("SCANDIR")) != 0);
                if(changed)
                {
                    channelConfigPending = true;                // applied a moment later: CCRDY, then ADSTART counts
                    Later(() => { channelConfigPending = false; Set("CCRDY", 1); UpdateIrq(); });
                }
            }
            UpdateIrq();
        }

        public long Size { get; }
        public GPIO IRQ { get; }
        public GPIO DMARequest { get; }
        public GPIO DMARequest2 { get; }        // a second DMA input the same request reaches (F4: streams 0 and 4)

        private void Commands(long offset, uint old, uint neu, uint written)
        {
            bool Rose(string f) => IsField(f) && RegOf(f) == offset && ((written & Mask(f)) != 0);

            // power
            if(Section("power") == "deeppwd_regulator" && Rose("DEEPPWD"))
            {
                Set("ADVREGEN", 0);                             // writing DEEPPWD = 1 clears ADVREGEN
                Set("LDORDY", 0);
            }
            else if(Section("power") == "deeppwd_regulator" && Get("DEEPPWD") == 1 && Get("ADVREGEN") == 1)
            {
                Log("ADVREGEN set while DEEPPWD is still set: the regulator does not start (deep power-down)");
            }
            else if(IsField("LDORDY") && RegOf("ADVREGEN") == offset && ((old ^ neu) & Mask("ADVREGEN")) != 0)
            {
                if(Get("ADVREGEN") == 0) Set("LDORDY", 0);
                else Later(() => { if(RegulatorSwitchedOn()) Set("LDORDY", 1); UpdateIrq(); });
            }
            // calibration
            var cal = Section("calibration");
            if(cal == "rstcal_cal")
            {
                if(Rose("RSTCAL"))
                {
                    Later(() => { if(!faultCalibrationNeverEnds) Set("RSTCAL", 0); });
                }
                if(Rose("CAL"))
                {
                    if(!powered) { Log("CAL set while the ADC is off: the manual has calibration started with ADON=1"); }
                    Later(() => { if(!faultCalibrationNeverEnds) { Set("CAL", 0); CalibrationDone(); } });
                }
            }
            else if(cal == "adcal" && Rose("ADCAL"))
            {
                if(Enabled() || !RegulatorOn() || AutoOff())
                {
                    Log(Enabled() ? "ADCAL set while enabled: ignored" : AutoOff() ? "ADCAL set with AUTOFF=1: ignored" : "ADCAL set with the regulator off: ignored");
                    Set("ADCAL", 0);
                }
                else
                {
                    Later(() =>
                    {
                        if(faultCalibrationNeverEnds) return;
                        Set("ADCAL", 0);
                        CalibrationDone();
                        if(IsField("EOCAL")) Set("EOCAL", 1);
                        UpdateIrq();
                    });
                }
            }
            // enable
            var en = Section("enable");
            if(en == "adon_adons" && RegOf("ADON") == offset && ((old ^ neu) & Mask("ADON")) != 0)
            {
                var on = Get("ADON") == 1;
                if((Get("ADONS") == 1) == on)
                {
                    Log($"ADON written {(on ? 1 : 0)} while ADONS is still {Get("ADONS")}: the manual forbids it");
                }
                powered = false;                                // ready only once ADONS says so; off at once
                StopConverting();
                Later(() =>
                {
                    if((Get("ADON") == 1) != on) return;        // written again since
                    powered = on;
                    Set("ADONS", on ? 1u : 0u);
                });
            }
            else if(en == "adon" && IsField("ADON") && RegOf("ADON") == offset)
            {
                var on = (neu & Mask("ADON")) != 0;
                var wasOn = (old & Mask("ADON")) != 0;
                var others = (old ^ neu) & ~Mask("ADON");
                foreach(var f in CommandFields()) if(RegOf(f) == offset) others &= ~Mask(f);
                if(on && wasOn && Section("power") == "adon_wakeup" && powered && Rose("ADON"))
                {
                    if(others == 0) StartGroup();               // ADON written 1 again, nothing else changed
                    else Log("ADON written 1 again with other bits changed: no conversion");
                }
                powered = on;
                if(!on) { StopConverting(); }
            }
            else if(en == "aden_adrdy")
            {
                if(Rose("ADEN"))
                {
                    if(!RegulatorOn()) { Log("ADEN set with the regulator off: ignored"); Set("ADEN", 0); }
                    else if(cal == "adcal" && Get("ADCAL") == 1) { Log("ADEN set during calibration: ignored"); Set("ADEN", 0); }
                    else if(cal == "adcal" && Now() - calibrationEnd < AdenBlockedMicroseconds())
                    {
                        Log("ADEN set within the ADC clock cycles after calibration in which it is ignored");
                        Set("ADEN", 0);
                    }
                    else
                    {
                        Later(() => { powered = true; if(IsField("ADRDY") && !AutoOff()) Set("ADRDY", 1); UpdateIrq(); });
                    }
                }
                if(Rose("ADDIS") && powered)
                {
                    Later(() => { powered = false; StopConverting(); Set("ADEN", 0); Set("ADDIS", 0); if(IsField("ADSTART")) Set("ADSTART", 0); UpdateIrq(); });
                }
                else if(Rose("ADDIS"))
                {
                    Set("ADDIS", 0);
                }
            }
            // start
            var st = Section("start");
            if(st == "swstart" && Rose("SWSTART"))
            {
                Set("SWSTART", 0);
                if(StartAllowed()) StartGroup();
            }
            if(st == "adstart" && Rose("ADSTART") && (old & Mask("ADSTART")) == 0)      // set already: no effect
            {
                if(IsField("EXTEN") && Get("EXTEN") != 0) Log("ADSTART: waiting for a hardware trigger, which is not modelled");
                else StartGroup();
            }
            // stop
            if(Section("stop") == "adstp" && Rose("ADSTP"))
            {
                Later(() => { StopConverting(); Set("ADSTP", 0); if(IsField("ADSTART")) Set("ADSTART", 0); UpdateIrq(); });
            }
        }

        // The factor the model's calibration produces (calibrationFactor); written to CALFACT when the recipe gives
        // it, and to DR's low bits when the section says the manual puts it there (factor_in_dr).
        private void CalibrationDone()
        {
            calibrationEnd = Now();
            if(IsField("CALFACT")) Set("CALFACT", calibrationFactor);
            if(Str(sections["calibration"]?["factor_in_dr"]) == "yes")
            {
                var dr = RegOf("DR_DATA");
                values[dr] = (values[dr] & ~Mask("DR_DATA")) | (calibrationFactor & Mask("DR_DATA"));
            }
        }

        // The time now, brought up to the CPU's current instruction (the time source alone moves only at sync points).
        private double Now()
        {
            if(machine.SystemBus.TryGetCurrentCPU(out var cpu))
            {
                cpu.SyncTime();
            }
            return machine.LocalTimeSource.ElapsedVirtualTime.TotalMicroseconds;
        }

        // calibration.aden_ignored_after_clocks ADC clock cycles; the clock is adcClockHz (a stated limit: the
        // model does not follow the RCC or prescaler setting).
        private double AdenBlockedMicroseconds()
        {
            var n = sections["calibration"]?["aden_ignored_after_clocks"];
            return n == null ? 0 : (int)n * 1e6 / adcClockHz;
        }

        private void StartGroup()
        {
            if(channelConfigPending)
            {
                Log("ADSTART ignored: the new channel configuration is not applied yet (CCRDY)");
                Set("ADSTART", 0);
                return;
            }
            if(!powered && !faultConvertWhileOff)
            {
                Log("conversion start while the ADC is off: ignored");
                if(Section("start") == "adstart") Set("ADSTART", 0);
                return;
            }
            if(IsField("RCNR") && Get("RCNR") == 1)
            {
                Log("conversion start while RCNR = 1 (the new sequence is not taken yet): ignored");
                return;
            }
            if(Blocked())
            {
                Log("conversion start ignored: overrun flag set");
                if(Section("start") == "adstart") Set("ADSTART", 0);
                return;
            }
            sequence = Sequence();
            if(sequence.Count == 0)
            {
                Log("conversion start with no channel selected: ignored");
                return;
            }
            if(!Discontinuous() || position >= sequence.Count)
            {
                position = 0;                                   // else: the next part of a discontinuous sequence
            }
            leftInPart = IsField("DISCNUM") ? (int)Get("DISCNUM") + 1 : 1;
            held = false;
            converting = true;
            StartConversion();
        }

        // Each conversion takes conversionMicroseconds of virtual time. The model does not work the time out from
        // the ADC clock and the sampling time: that is a stated limit.
        private void StartConversion()
        {
            if(position == 0 && IsField("STRT")) Set("STRT", 1);
            var mine = ++run;
            machine.ScheduleAction(TimeInterval.FromMicroseconds(conversionMicroseconds), _ =>
            {
                if(mine == run) ConvertOne();                   // else stopped or started anew since
            });
        }

        // The next conversion of a running group: now, or once the last result is dealt with (section wait).
        private void NextConversion()
        {
            held = pendingData && Waits();
            if(!held) StartConversion();
        }

        // DR was read, or EOC cleared.
        private void DataTreated()
        {
            pendingData = false;
            if(held && converting)
            {
                held = false;
                StartConversion();
            }
        }

        private void StopConverting()
        {
            converting = false;
            held = false;
            sequence = null;
            position = 0;
            run++;
        }

        // RCNR is 1 from a write to the sequence, or the clearing of OVR, until the ADC has taken it.
        private void RegularNotReady()
        {
            if(!IsField("RCNR")) return;
            Set("RCNR", 1);
            var mine = ++notReadyRun;
            Later(() => { if(mine == notReadyRun) Set("RCNR", 0); });
        }

        private void ConvertOne()
        {
            if(!converting || sequence == null)
            {
                return;
            }
            var ch = sequence[position];
            var bits = Resolution();
            var volts = channelVolts.TryGetValue(ch, out var v) ? v : 0.0;
            var raw = (uint)Math.Max(0, Math.Min((1 << bits) - 1, Math.Round(volts / referenceVoltage * ((1 << bits) - 1))));
            var aligned = Format(ch, raw, bits);
            var drOff = RegOf("DR_DATA");
            var ov = sections["overrun"];
            var on = Str(ov?["on"]) ?? "dr_unread";
            var depth = FifoDepth();
            var overrun = OverrunCounts() && (depth > 0 ? results.Count == depth
                : on == "eoc_set" ? Get("EOC") == 1 : pendingData);
            if(overrun)
            {
                Set("OVR", 1);
                if(Str(ov?["keep"]) == "not_known") Log("overrun: the manual does not say what DR holds; the model keeps the new data");
            }
            var keep = Str(ov?["keep"]);
            var ovrSet = IsField("OVR") && Get("OVR") == 1;
            var discard = (overrun && keep == "old") || (ovrSet && keep == "ovrmod" && Get("OVRMOD") == 0);
            if(depth == 0)
            {
                results.Clear();
            }
            else if(!discard)
            {
                results.Enqueue(aligned & Mask("DR_DATA"));
                values[drOff] = results.Peek();
            }
            if(!discard && depth == 0)
            {
                values[drOff] = (values[drOff] & ~Mask("DR_DATA")) | (aligned & Mask("DR_DATA"));
            }
            if(overrun && Str(ov?["stops"]) == "yes")
            {
                converting = false;
            }
            pendingData = true;
            var last = position == sequence.Count - 1;
            var eocWhen = Str(sections["flags"]?["EOC"]?["when"]) ?? "each";
            if(eocWhen == "eocs") eocWhen = IsField("EOCS") && Get("EOCS") == 1 ? "each" : "end_of_group";
            if(eocWhen == "each" || last) Set("EOC", 1);
            if(last && IsField("EOS")) Set("EOS", 1);
            if(DmaOn() && !DmaBlocked())
            {
                // The DMA reads DR over the bus, which clears what a read of DR clears; a DMA that is not
                // set up reads nothing, so the data stays unread and the next conversion can overrun.
                DMARequest.Set(); DMARequest.Unset();
                DMARequest2.Set(); DMARequest2.Unset();
                if(dma != null && dmaChannel > 0) dma.RequestTransfer(dmaChannel);
            }
            UpdateIrq();
            if(!converting) return;
            if(!last)
            {
                position++;
                if(Discontinuous() && --leftInPart == 0)
                {
                    converting = false;
                    if(Section("start") == "adstart") Set("ADSTART", 0);
                    return;
                }
                NextConversion();
                return;
            }
            position = 0;
            if(IsField("CONT") && Get("CONT") == 1)
            {
                NextConversion();
                return;
            }
            converting = false;
            if(Section("start") == "adstart") Set("ADSTART", 0);
            if(IsField("STRT") && Str(sections["flags"]?["STRT"]?["cleared_at_end"]) == "yes") Set("STRT", 0);
        }

        // The result as DR shows it: the channel's offset, then the alignment.
        private uint Format(int channel, uint raw, int bits)
        {
            var left = IsField("ALIGN") && Get("ALIGN") == 1;
            var byteAlign6 = bits == 6 && Str(sections["data"]?["align6"]) == "byte";
            var y = OffsetFor(channel);
            long value = raw;
            var signed = false;
            if(y != 0)
            {
                var add = IsField($"OFFSETPOS{y}") && Get($"OFFSETPOS{y}") == 1;
                var saturate = IsField($"SATEN{y}") && Get($"SATEN{y}") == 1;
                var width = fields[$"OFFSET{y}"].Item3;         // the offset applies to the result as left-aligned in this width
                value = ((long)raw << (width - bits)) + (add ? 1 : -1) * (long)Get($"OFFSET{y}");
                if(saturate) value = Math.Max(0, Math.Min((1L << width) - 1, value));
                value >>= width - bits;
                signed = !saturate;
            }
            if(left)
            {
                value <<= (byteAlign6 ? 2 : 16 - bits) - (signed ? 1 : 0);      // a signed result keeps its sign bit
            }
            var shift = (string)sections["data"]?["left_shift"];
            if(shift != null) value <<= (int)Get(shift);
            return (uint)value;
        }

        // The offset register that is on for this channel, 1 to 4, the lowest first; 0 for none.
        private int OffsetFor(int channel)
        {
            var version = Section("offset");
            if(version != "subtract" && version != "subtract_or_add") return 0;
            return Enumerable.Range(1, 4).FirstOrDefault(y => IsField($"OFFSET{y}_EN") && Get($"OFFSET{y}_EN") == 1
                && Get($"OFFSET{y}_CH") == channel);
        }

        private int FifoDepth()
        {
            var depth = sections["data"]?["fifo"];
            return depth == null || Get("OVRMOD") == 1 ? 0 : (int)depth;
        }

        private bool Waits()
        {
            return Section("wait") == "until_read" && Get((string)sections["wait"]["field"]) == (uint)Num(sections["wait"]["value"], 1);
        }

        // A register that holds the sequence: L and the slots, or CHSELR.
        private bool SequenceRegister(long offset)
        {
            if(Section("channels") != "sqr") return IsField("CHSELR") && RegOf("CHSELR") == offset;
            return RegOf("L") == offset || ((JArray)sections["channels"]["slots"]).Any(x => RegOf((string)x) == offset);
        }

        private bool FactorTableAt(long offset)
        {
            var register = Str(sections["calibration"]?["factor_table"]?["register"]);
            return register != null && regOffset[register] == offset;
        }

        // The calibration factor the index selects. Readable only while enabled and with the capture bit set.
        private uint FactorFromTable()
        {
            var table = sections["calibration"]["factor_table"];
            if(!Enabled() || Get((string)table["capture"]) == 0)
            {
                Log("calibration factor read while disabled or without its capture bit: reads 0");
                return 0;
            }
            if(factorTable.TryGetValue(Get((string)table["index"]), out var v)) return v;
            Log($"calibration factor {Get((string)table["index"])}: not known from the manual, reads 0");
            return 0;
        }

        private List<int> Sequence()
        {
            var ch = Section("channels");
            var list = new List<int>();
            if(ch == "sqr")
            {
                var scan = !IsField("SCAN") || Get("SCAN") == 1;
                var n = scan ? (int)Get("L") + 1 : 1;
                var slots = (JArray)sections["channels"]["slots"];
                for(var i = 0; i < n && i < slots.Count; i++) list.Add((int)Get((string)slots[i]));
            }
            else if(ch == "chselr_mask" || (ch == "chselr_mask_or_seq" && Get("CHSELRMOD") == 0))
            {
                var mask = Get("CHSELR");
                for(var i = 0; i < 32; i++) if((mask & (1u << i)) != 0) list.Add(i);
                if(IsField("SCANDIR") && Get("SCANDIR") == 1) list.Reverse();
            }
            else if(ch == "chselr_mask_or_seq")
            {
                var reg = values[RegOf("CHSELR")];
                for(var i = 0; i < 8; i++)
                {
                    var c = (int)((reg >> (4 * i)) & 0xF);
                    if(c == 0xF) break;
                    list.Add(c);
                }
            }
            else
            {
                Log($"channels section '{ch}' is not known");
            }
            if(faultWrongChannelOrder) list.Reverse();
            return list;
        }

        private int Resolution()
        {
            var res = sections["data"]?["resolution"];
            if(res == null) return 12;
            if(res.Type == JTokenType.Integer) return (int)res;
            var field = (string)res["field"];
            var map = (JObject)res["values"];
            var key = Get(field).ToString();
            return map[key] != null ? (int)map[key] : 12;
        }

        private bool OverrunCounts()
        {
            var when = Str(sections["overrun"]?["when"]) ?? "always";
            if(when == "never") return false;
            if(when == "dma_or_eocs") return DmaOn() || (IsField("EOCS") && Get("EOCS") == 1);
            return true;
        }

        // start.requires: {field: value} that must hold for a software start to count (F1: EXTSEL=7, EXTTRIG=1)
        private bool StartAllowed()
        {
            var req = sections["start"]?["requires"] as JObject;
            if(req == null) return true;
            foreach(var p in req)
            {
                if(!IsField(p.Key) || Get(p.Key) != (uint)Num(p.Value, 0))
                {
                    Log($"software start ignored: {p.Key} is not {p.Value}");
                    return false;
                }
            }
            return true;
        }

        private bool Blocked() => Str(sections["overrun"]?["blocks"]) == "dma_and_starts" && IsField("OVR") && Get("OVR") == 1;
        private bool DmaBlocked() => (Str(sections["overrun"]?["blocks"]) ?? "no") != "no" && IsField("OVR") && Get("OVR") == 1;

        private bool DmaOn() => IsField("DMA_EN") && Get("DMA_EN") == 1;
        private bool Discontinuous() => IsField("DISCEN") && Get("DISCEN") == 1;
        private bool AutoOff() => IsField("AUTOFF") && Get("AUTOFF") == 1;

        private bool Enabled()
        {
            return Section("enable") != "aden_adrdy" ? powered : (IsField("ADEN") && Get("ADEN") == 1) || powered;
        }

        private bool RegulatorOn()
        {
            var p = Section("power");
            if(p == "regulator") return Get("ADVREGEN") == 1;
            if(p == "deeppwd_regulator") return RegulatorSwitchedOn() && (!IsField("LDORDY") || Get("LDORDY") == 1);
            return true;
        }

        private bool RegulatorSwitchedOn() => Get("ADVREGEN") == 1 && Get("DEEPPWD") == 0;

        private void UpdateIrq()
        {
            var any = false;
            var irqs = sections["interrupts"] as JObject;
            if(irqs != null)
            {
                foreach(var p in irqs)
                {
                    if(IsField(p.Key) && IsField((string)p.Value) && Get(p.Key) == 1 && Get((string)p.Value) == 1) any = true;
                }
            }
            IRQ.Set(any);
        }

        // Bits that software sets and hardware clears, by section version.
        private IEnumerable<string> CommandFields()
        {
            var l = new List<string>();
            if(Section("calibration") == "rstcal_cal") l.AddRange(new[] { "RSTCAL", "CAL" });
            if(Section("calibration") == "adcal") l.Add("ADCAL");
            if(Section("enable") == "aden_adrdy") l.AddRange(new[] { "ADEN", "ADDIS" });
            if(Section("start") == "adstart") l.Add("ADSTART");
            if(Section("start") == "swstart") l.Add("SWSTART");
            if(Section("stop") == "adstp") l.Add("ADSTP");
            return l.Where(IsField);
        }

        private IEnumerable<string> FlagFields()
        {
            var fl = sections["flags"] as JObject;
            return fl == null ? Enumerable.Empty<string>() : fl.Properties().Select(p => p.Name).Where(IsField);
        }

        private IEnumerable<string> FlagsClearedBy(string how)
        {
            var fl = sections["flags"] as JObject;
            if(fl == null) yield break;
            foreach(var p in fl.Properties())
            {
                var c = p.Value["clear"];
                if(c != null && c.Type == JTokenType.Array && c.Any(x => (string)x == how)) yield return p.Name;
                else if(c != null && (string)c == how) yield return p.Name;
            }
        }

        private string Clear(string flag)
        {
            var c = sections["flags"]?[flag]?["clear"];
            if(c == null) return "hardware";
            if(c.Type == JTokenType.Array) return c.Select(x => (string)x).FirstOrDefault(x => x == "write0" || x == "write1") ?? "hardware";
            return (string)c;
        }

        // What the manual says hardware does "when done" (calibration, ready, stop) happens stepMicroseconds later
        // in virtual time: a fixed delay, not the chip's (a stated limit). Not at the next sync point, which can be
        // a whole quantum (100 us) away and makes drivers with millisecond timeouts give up.
        private void Later(Action a)
        {
            machine.ScheduleAction(TimeInterval.FromMicroseconds(stepMicroseconds), _ => a());
        }

        private string Section(string s)
        {
            var t = sections[s];
            if(t == null) return null;
            return t.Type == JTokenType.String ? (string)t : Str(t["version"]);
        }

        private bool IsField(string f) => f != null && fields.ContainsKey(f);
        private long RegOf(string f) => regOffset[fields[f].Item1];
        private uint Mask(string f) => (uint)((((1UL << fields[f].Item3) - 1)) << fields[f].Item2);

        private uint Get(string f)
        {
            if(!IsField(f)) return 0;
            var off = RegOf(f);
            var v = values.TryGetValue(off, out var x) ? x : 0u;
            return (v & Mask(f)) >> fields[f].Item2;
        }

        private void Set(string f, uint v)
        {
            if(!IsField(f)) return;
            var off = RegOf(f);
            var old = values.TryGetValue(off, out var x) ? x : 0u;
            values[off] = (old & ~Mask(f)) | ((v << fields[f].Item2) & Mask(f));
        }

        private void Log(string what)
        {
            this.Log(LogLevel.Warning, what);
        }

        private static string Str(JToken t) => t == null || t.Type == JTokenType.Null ? null : (string)t;

        private static long Num(JToken t, long dflt)
        {
            if(t == null) return dflt;
            if(t.Type == JTokenType.Integer) return (long)t;
            var s = (string)t;
            return s.StartsWith("0x") ? Convert.ToInt64(s.Substring(2), 16) : long.Parse(s);
        }

        private readonly IMachine machine;
        private readonly double referenceVoltage;
        private readonly uint calibrationFactor;
        private readonly ulong conversionMicroseconds;
        private readonly double adcClockHz;
        private readonly ulong stepMicroseconds;
        private double calibrationEnd = double.MinValue / 2;
        private bool channelConfigPending;
        private readonly IDMA dma;
        private readonly int dmaChannel;
        private readonly bool faultFlagNotCleared, faultCalibrationNeverEnds, faultWrongChannelOrder, faultConvertWhileOff;
        private readonly JObject r;
        private readonly JObject sections;
        private readonly Dictionary<long, string> regName = new Dictionary<long, string>();
        private readonly Dictionary<string, long> regOffset = new Dictionary<string, long>();
        private readonly Dictionary<long, uint> resetValue = new Dictionary<long, uint>();
        private readonly Dictionary<long, uint> values = new Dictionary<long, uint>();
        private readonly Dictionary<string, Tuple<string, int, int>> fields = new Dictionary<string, Tuple<string, int, int>>();
        private readonly Dictionary<int, double> channelVolts = new Dictionary<int, double>();
        private readonly Dictionary<string, string> notModelled;
        private readonly Dictionary<uint, uint> factorTable = new Dictionary<uint, uint>();
        private readonly Queue<uint> results = new Queue<uint>();    // DR's FIFO, the oldest first
        private bool powered, converting, pendingData;
        private bool held;              // the next conversion waits for the last result to be dealt with
        private List<int> sequence;
        private int position;           // the next conversion's place in the sequence
        private int leftInPart;         // conversions left before a discontinuous group pauses
        private int run, notReadyRun;   // a scheduled end counts only for the latest start
    }
}
