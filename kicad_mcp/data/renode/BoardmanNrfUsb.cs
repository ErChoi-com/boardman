//
// USBD of the nRF52820, nRF52833, nRF52840 and nRF5340: a full-speed device controller with one 64-byte buffer a direction for endpoints 0 to 7 and EasyDMA between
// them and RAM. Product specification nRF52840 v1.11, chapter USBD. Isochronous endpoints aren't modelled.
//
using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.Miscellaneous;
using Antmicro.Renode.Utilities;
using Newtonsoft.Json.Linq;

namespace Antmicro.Renode.Peripherals.USB
{
    public class BoardmanNrfUsbd : NrfBlock, IBoardmanUsbDevice
    {
        public BoardmanNrfUsbd(IMachine machine, string data, string block = "USBD") : base(machine, data, block)
        {
            this.machine = machine;
            regs.Reg("ENABLE").OnWrite = (old, v) =>
            {
                if(old == v)
                {
                    return;
                }
                Forget();
                if(v != 0)
                {
                    regs.After(regs.OptionPs("ready_us", 30), () => Cause("READY"));
                }
            };
            var cause = regs.Reg("EVENTCAUSE");
            cause.OnWrite = (old, v) => cause.Value = old & ~v;
            var data_ = regs.Reg("EPDATASTATUS");
            data_.OnWrite = (old, v) => data_.Value = old & ~v;
            var dma = regs.Reg("EPSTATUS");
            dma.OnWrite = (old, v) => dma.Value = old & ~v;
            for(var i = 0; i < 8; i++)
            {
                var n = i;
                regs.On($"STARTEPIN{n}", () => Dma(true, n));
                regs.On($"STARTEPOUT{n}", () => Dma(false, n));
                if(n > 0)
                {
                    regs.Reg($"SIZE.EPOUT{n}").OnWrite = (old, _) =>
                    {
                        regs.Reg($"SIZE.EPOUT{n}").Value = old;
                        accept[n] = true;                        // any write: ready for the next packet
                    };
                }
            }
            regs.On("EP0RCVOUT", () => receive = true);
            regs.On("EP0STATUS", () => status = true);
            regs.On("EP0STALL", () => stall = true);
            var toggle = regs.Reg("DTOGGLE");
            toggle.OnWrite = (_, v) =>
            {
                chosen = ((int)(v & 7), (v & 0x80) != 0);
                var value = v >> 8 & 3;
                if(value != 0)
                {
                    (chosen.In ? inToggle : outToggle)[chosen.N] = value == 2;
                }
            };
            toggle.OnRead = () => (uint)chosen.N | (chosen.In ? 0x80u : 0) | ((chosen.In ? inToggle : outToggle)[chosen.N] ? 0x200u : 0x100u);
            regs.Reg("EPSTALL").OnWrite = (_, v) =>
            {
                var halt = (v & 0x100) != 0 ? 1u : 0;
                regs.Reg(((v & 0x80) != 0 ? "HALTED.EPIN" : "HALTED.EPOUT") + (v & 7)).Value = halt;
            };
            regs.Reg("LOWPOWER").OnWrite = (old, v) =>
            {
                if(old != 0 && v == 0)
                {
                    regs.After(regs.OptionPs("wakeup_allowed_us", 30), () => Cause("USBWUALLOWED"));
                }
            };
            regs.On("DPDMDRIVE", () =>
            {
                if(regs.Reg("DPDMVALUE").Value == 1 && suspended && regs.Reg("LOWPOWER").Value == 0)
                {
                    RemoteWakeup?.Invoke();
                }
            });
            regs.On("DPDMNODRIVE", () => { });
        }

        // ------------------------------------------------------------------ between RAM and the endpoint buffers
        private void Dma(bool input, int n)
        {
            var side = input ? "EPIN" : "EPOUT";
            var at = regs.Reg($"{side}{n}.PTR").Value;
            var max = (int)regs.Reg($"{side}{n}.MAXCNT").Value;
            var count = input ? max : Math.Min(max, outBuffer[n]?.Length ?? 0);
            var start = Math.Max(chip.Now, dmaFree) + NrfChip.Tick16M;
            dmaFree = start + NrfChip.Us + (ulong)count * NrfChip.Us / 32;           // one transfer at a time
            var mine = session;
            var setup = control;
            regs.At(start, () =>
            {
                if(mine == session)
                {
                    regs.Reg("EPSTATUS").Value |= 1u << (n + (input ? 0 : 16));
                    regs.Event("STARTED");
                }
            });
            regs.At(dmaFree, () =>
            {
                if(mine != session)
                {
                    return;
                }
                if(input)
                {
                    var b = count > 0 ? machine.SystemBus.ReadBytes(at, count) : new byte[0];
                    if(n != 0 || setup == control)
                    {
                        inBuffer[n] = b;
                    }
                }
                else
                {
                    if(count > 0)
                    {
                        machine.SystemBus.WriteBytes(outBuffer[n].Take(count).ToArray(), at);
                    }
                    if(n != 0)
                    {
                        accept[n] = true;
                    }
                }
                regs.Reg($"{side}{n}.AMOUNT").Value = (uint)count;
                regs.Event($"END{side}{n}");
            });
        }

        private void Cause(string bit)
        {
            regs.Field("EVENTCAUSE", bit).Value = 1;
            regs.Event("USBEVENT");
        }

        // ------------------------------------------------------------------ the bus
        // the pull-up hangs on the regulator that the cable feeds
        public bool Attached => chip.Vbus && regs.Reg("ENABLE").Value != 0 && regs.Reg("USBPULLUP").Value != 0;
        public event Action RemoteWakeup;

        public void HostConnect()
        {
            frames = true;
            Frame(++frameRun);
        }

        public void HostDisconnect()
        {
            frames = false;
            frameRun++;
            watch++;
        }

        public void HostReset()
        {
            if(regs.Reg("ENABLE").Value == 0)
            {
                return;
            }
            Alive();
            session++;
            regs.Reg("USBADDR").Value = 0;
            regs.Reg("EPINEN").Value = regs.Reg("EPOUTEN").Value = 1;          // endpoint 0 alone is left on
            pendingAddress = -1;
            Array.Clear(inBuffer, 0, 8);
            Array.Clear(outBuffer, 0, 8);
            Array.Clear(accept, 0, 8);
            Array.Clear(inToggle, 0, 8);
            Array.Clear(outToggle, 0, 8);
            for(var i = 0; i < 8; i++)
            {
                regs.Reg($"HALTED.EPIN{i}").Value = regs.Reg($"HALTED.EPOUT{i}").Value = 0;
            }
            receive = status = stall = false;
            regs.Event("USBRESET");
        }

        public void HostSuspend()
        {
            frames = false;
            frameRun++;
        }

        public void HostResume()
        {
            Alive();
            if(!frames)
            {
                frames = true;
                Frame(++frameRun);
            }
        }

        // start of frame, every millisecond: by itself when a host that doesn't send any is connected
        private void Frame(int mine)
        {
            chip.After(1000 * NrfChip.Us, () =>
            {
                if(mine == frameRun && frames)
                {
                    Sof((int)(regs.Reg("FRAMECNTR").Value + 1) & 0x7FF);
                    Frame(mine);
                }
            });
        }

        public void Sof(int number)
        {
            if(!Attached)
            {
                return;
            }
            Alive();
            regs.Reg("FRAMECNTR").Value = (uint)number;
            regs.Event("SOF");
        }

        // something is on the bus; after 3 ms without, the device is suspended
        public void Alive()
        {
            if(suspended)
            {
                suspended = false;
                Cause("RESUME");
            }
            var mine = ++watch;
            regs.After(3000 * NrfChip.Us, () =>
            {
                if(mine == watch && Attached)
                {
                    suspended = true;
                    Cause("SUSPEND");
                }
            });
        }

        private bool Mine(int address) => Attached && address == (int)regs.Reg("USBADDR").Value;

        public BoardmanHandshake Setup(int address, int endpoint, byte[] packet)
        {
            if(!Mine(address) || endpoint != 0 || packet.Length != 8)
            {
                return BoardmanHandshake.None;
            }
            Alive();
            control++;
            inBuffer[0] = null;
            receive = status = stall = false;
            inToggle[0] = outToggle[0] = true;                   // the data stage begins with DATA1
            toDevice = (packet[0] & 0x80) == 0 || (packet[6] | packet[7]) == 0;
            pendingAddress = packet[0] == 0 && packet[1] == 5 ? packet[2] & 0x7F : -1;         // SET_ADDRESS: the controller answers it itself
            foreach(var (name, i) in new[] { ("BMREQUESTTYPE", 0), ("BREQUEST", 1), ("WVALUEL", 2), ("WVALUEH", 3), ("WINDEXL", 4), ("WINDEXH", 5), ("WLENGTHL", 6), ("WLENGTHH", 7) })
            {
                regs.Reg(name).Value = packet[i];
            }
            regs.Event("EP0SETUP");
            return BoardmanHandshake.Ack;
        }

        // an IN token; with Ack the packet went out and the host has acknowledged it
        public BoardmanHandshake In(int address, int endpoint, out byte[] data, out bool data1)
        {
            data = null;
            data1 = false;
            if(!Mine(address) || endpoint > 7 || (regs.Reg("EPINEN").Value >> endpoint & 1) == 0)
            {
                return BoardmanHandshake.None;
            }
            Alive();
            if(endpoint == 0)
            {
                if(pendingAddress >= 0)
                {
                    data = new byte[0];
                    data1 = true;
                    regs.Reg("USBADDR").Value = (uint)pendingAddress;
                    pendingAddress = -1;
                    return BoardmanHandshake.Ack;
                }
                if(stall)
                {
                    return BoardmanHandshake.Stall;
                }
                if(toDevice)
                {
                    if(!status)
                    {
                        return BoardmanHandshake.Nak;
                    }
                    status = false;
                    data = new byte[0];
                    data1 = true;
                    return BoardmanHandshake.Ack;
                }
            }
            if(regs.Reg($"HALTED.EPIN{endpoint}").Value != 0)
            {
                return BoardmanHandshake.Stall;
            }
            if(inBuffer[endpoint] == null)
            {
                return BoardmanHandshake.Nak;
            }
            data = inBuffer[endpoint];
            data1 = inToggle[endpoint];
            inBuffer[endpoint] = null;
            inToggle[endpoint] = !data1;
            if(endpoint == 0)
            {
                regs.Event("EP0DATADONE");
            }
            else
            {
                regs.Reg("EPDATASTATUS").Value |= 1u << endpoint;
                regs.Event("EPDATA");
            }
            return BoardmanHandshake.Ack;
        }

        public BoardmanHandshake Out(int address, int endpoint, byte[] data, bool data1)
        {
            if(!Mine(address) || endpoint > 7 || (regs.Reg("EPOUTEN").Value >> endpoint & 1) == 0)
            {
                return BoardmanHandshake.None;
            }
            Alive();
            if(endpoint == 0)
            {
                if(stall)
                {
                    return BoardmanHandshake.Stall;
                }
                if(!toDevice)                                    // the status stage of a read
                {
                    if(!status)
                    {
                        return BoardmanHandshake.Nak;
                    }
                    status = false;
                    return BoardmanHandshake.Ack;
                }
                if(!receive)
                {
                    return BoardmanHandshake.Nak;
                }
            }
            else
            {
                if(regs.Reg($"HALTED.EPOUT{endpoint}").Value != 0)
                {
                    return BoardmanHandshake.Stall;
                }
                if(!accept[endpoint])
                {
                    return BoardmanHandshake.Nak;
                }
            }
            if(data1 != outToggle[endpoint])
            {
                return BoardmanHandshake.Ack;                    // the same packet again: acknowledged and dropped
            }
            outToggle[endpoint] = !data1;
            outBuffer[endpoint] = data;
            regs.Reg($"SIZE.EPOUT{endpoint}").Value = (uint)data.Length;
            if(endpoint == 0)
            {
                receive = false;
                regs.Event("EP0DATADONE");
            }
            else
            {
                accept[endpoint] = false;
                regs.Reg("EPDATASTATUS").Value |= 1u << (16 + endpoint);
                regs.Event("EPDATA");
            }
            return BoardmanHandshake.Ack;
        }

        private void Forget()
        {
            session++;
            watch++;
            suspended = receive = status = stall = false;
            toDevice = true;
            pendingAddress = -1;
            dmaFree = 0;
            regs.Reg("USBADDR").Value = 0;
            Array.Clear(inBuffer, 0, 8);
            Array.Clear(outBuffer, 0, 8);
            Array.Clear(accept, 0, 8);
            Array.Clear(inToggle, 0, 8);
            Array.Clear(outToggle, 0, 8);
        }

        public override void Reset()
        {
            base.Reset();
            Forget();
            chosen = (0, false);
        }

        // ------------------------------------------------------------------ a host that follows a list, for tests (CONTRACT.md, "USB partner")
        public void Script(string file)
        {
            script = new NrfUsbScript(this, chip, (JArray)JObject.Parse(File.ReadAllText(file))["usb"]);
        }

        public void WriteScript(string file) => File.WriteAllText(file, script?.Results.ToString() ?? "[]");

        private NrfUsbScript script;
        private bool frames, suspended, receive, status, stall, toDevice = true;
        private int session, control, watch, frameRun, pendingAddress = -1;
        private ulong dmaFree;
        private (int N, bool In) chosen;
        private readonly byte[][] inBuffer = new byte[8][], outBuffer = new byte[8][];
        private readonly bool[] accept = new bool[8], inToggle = new bool[8], outToggle = new bool[8];
        private readonly IMachine machine;
    }

    public class NrfUsbScript
    {
        public NrfUsbScript(BoardmanNrfUsbd device, NrfChip chip, JArray steps)
        {
            this.device = device;
            this.chip = chip;
            this.steps = steps;
            chip.At(chip.Now + NrfChip.Us, Step);
        }

        private void Step()
        {
            if(at == steps.Count)
            {
                return;
            }
            var s = (JObject)steps[at];
            began = chip.Now;
            if(s["wait"] != null)
            {
                Wait(s, (string)s["wait"] == "pullup");
            }
            else if(s["reset_us"] != null)
            {
                quiet = true;
                chip.After(3 * NrfChip.Us, () =>
                {
                    device.HostReset();
                    Drive(chip.Now + Us(s["reset_us"]));
                });
                chip.After(Us(s["reset_us"]), () =>
                {
                    quiet = false;
                    nextSof = chip.Now;
                    SofNow();
                    Done(null);
                });
            }
            else if(s["sof"] != null)
            {
                frame = (int)s["frame"];
                sof = true;
                SofNow();
                Done(null);
            }
            else if(s["delay_us"] != null)
            {
                chip.After(Us(s["delay_us"]), () => Done(null));
            }
            else if(s["idle_us"] != null || s["resume_us"] != null)
            {
                quiet = true;
                if(s["resume_us"] != null)
                {
                    Drive(chip.Now + Us(s["resume_us"]));
                }
                chip.After(Us(s["idle_us"] ?? s["resume_us"]), () =>
                {
                    if(s["resume_us"] != null || at + 1 == steps.Count || steps[at + 1]["resume_us"] == null)
                    {
                        quiet = false;
                        SofNow();
                    }
                    Done(null);
                });
            }
            else
            {
                Transaction(s);
            }
        }

        // reset and resume signalling: the bus isn't idle
        private void Drive(ulong until)
        {
            device.Alive();
            if(chip.Now + 1000 * NrfChip.Us < until)
            {
                chip.After(1000 * NrfChip.Us, () => Drive(until));
            }
        }

        private void Wait(JObject s, bool want)
        {
            if(device.Attached == want)
            {
                Done(null);
            }
            else if(chip.Now - began > Us(s["until_us"]))
            {
                Done("it didn't happen in time");
            }
            else
            {
                chip.After(10 * NrfChip.Us, () => Wait(s, want));
            }
        }

        private void SofNow()
        {
            var mine = ++sofRun;
            if(!sof || quiet)
            {
                return;
            }
            device.Sof(frame);
            frame = (frame + 1) & 0x7FF;
            nextSof = chip.Now + 1000 * NrfChip.Us;
            chip.At(nextSof, () =>
            {
                if(mine == sofRun)
                {
                    SofNow();
                }
            });
        }

        private static ulong Bits(int n) => (ulong)n * NrfChip.Us / 12;

        private void Transaction(JObject s)
        {
            var out_ = s["out"] != null || s["setup"] != null;
            var bytes = out_ ? Misc.HexStringToByteArray((string)(s["setup"] ?? s["hex"])) : new byte[64];
            var all = Bits(35 + 8 + 35 + 8 * bytes.Length + 8 + 19 + 8);
            if(sof && !quiet && chip.Now + all > nextSof && chip.Now < nextSof)
            {
                chip.At(nextSof + Bits(40), () => Transaction(s));         // it would run into the start of the next frame
                return;
            }
            var address = (int)s["addr"];
            if(out_)
            {
                chip.After(Bits(35 + 8 + 35 + 8 * bytes.Length), () =>
                {
                    var h = s["setup"] != null ? device.Setup(address, 0, bytes) : device.Out(address, (int)s["out"], bytes, (string)s["pid"] == "DATA1");
                    chip.After(Bits(8 + 19 + 8), () => Judge(s, h, null, false));
                });
            }
            else
            {
                chip.After(Bits(35 + 8), () =>
                {
                    var h = device.In(address, (int)s["in"], out var got, out var data1);
                    chip.After(Bits((got != null ? 35 + 8 * got.Length + 8 + 19 : 19) + 8), () => Judge(s, h, got, data1));
                });
            }
        }

        private void Judge(JObject s, BoardmanHandshake h, byte[] got, bool data1)
        {
            if(h == BoardmanHandshake.Nak && s["until_us"] != null)
            {
                if(chip.Now - began > Us(s["until_us"]))
                {
                    Done("NAK until the time was up");
                }
                else
                {
                    chip.After(20 * NrfChip.Us, () => Transaction(s));
                }
                return;
            }
            var was = h == BoardmanHandshake.Ack ? got != null ? "data" : "ack" : h.ToString().ToLowerInvariant();
            if(was != (string)s["answer"])
            {
                Done($"{was}, expected {s["answer"]}");
            }
            else if(was == "data")
            {
                var hex = BitConverter.ToString(got).Replace("-", "").ToLowerInvariant();
                var pid = data1 ? "DATA1" : "DATA0";
                Done(hex != (string)s["hex"] || (s["pid"] != null && pid != (string)s["pid"]) ? $"{pid} {hex}, expected {s["pid"]} {s["hex"]}" : null);
            }
            else
            {
                Done(null);
            }
        }

        private void Done(string wrong)
        {
            Results.Add(new JObject { ["ok"] = wrong == null, ["why"] = wrong ?? "", ["us"] = chip.Now / NrfChip.Us });
            at++;
            chip.After(Bits(2), Step);
        }

        private static ulong Us(JToken t) => (ulong)((double)t * NrfChip.Us);

        public readonly JArray Results = new JArray();
        private int at, frame, sofRun;
        private bool sof, quiet;
        private ulong began, nextSof;
        private readonly JArray steps;
        private readonly BoardmanNrfUsbd device;
        private readonly NrfChip chip;
    }
}
