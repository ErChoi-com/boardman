// A USB host inside the emulation, for BoardmanStm32Usb: waits for the device's pull-up, resets and
// enumerates it the way a PC does, then polls its interrupt IN endpoints at their interval, moves bulk
// data, and sends what the test gives it. One transaction at a time on the machine's own virtual clock,
// so the firmware runs between them; NAK is retried, STALL ends the request.
//
// Everything that happens is one JSON object, handed over by Drain() (a report only when it changes): the caller decodes the
// descriptors. A CDC serial port's data also goes through Renode's UART interface, so it is captured and
// typed into like any other UART.
using System;
using System.Collections.Generic;
using System.Linq;
using System.Text;
using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.Timers;
using Antmicro.Renode.Peripherals.UART;

namespace Antmicro.Renode.Peripherals.USB
{
    public class BoardmanUsbHost : IUART
    {
        public BoardmanUsbHost(IMachine machine, IBoardmanUsbDevice device)
        {
            this.machine = machine;
            this.device = device;
            timer = new LimitTimer(machine.ClockSource, TicksPerSecond, this, "bus", 1, eventEnabled: true, enabled: true);
            timer.LimitReached += Tick;
            device.RemoteWakeup += () => { Log("remote_wakeup", ""); remoteWakeup = true; };
        }

        public void Reset()                     // the MCU's reset lets go of the pull-up
        {
            if(state != State.Detached)
            {
                Log("detached", "");
            }
            Forget();
            timer.Enabled = true;
        }

        // ------------------------------------------------------------------ what a test can do
        public string Drain()
        {
            lock(events)
            {
                var s = "[" + string.Join(",", events) + "]";
                events.Clear();
                return s;
            }
        }

        // an output report, its report ID first if the device uses them: to the HID interface that has it
        public void SendReport(string hex)
        {
            if(!configured)
            {
                Error("output report not sent: the device is not configured");
                return;
            }
            reports.Enqueue(Bytes(hex));
        }

        public void Request(int requestType, int request, int value, int index, int length, string hex)
        {
            var data = Bytes(hex);
            Control(requestType, request, value, index, (requestType & 0x80) != 0 ? new byte[length] : data, "request", null);
        }

        public void Suspend()
        {
            if(state != State.Running)
            {
                Error("not suspended: the device is not enumerated");
                return;
            }
            suspended = true;
            device.HostSuspend();
            Log("suspend", "");
        }

        public void Resume()
        {
            if(!suspended)
            {
                return;
            }
            suspended = remoteWakeup = false;
            wait = tick + Ms(30);               // 20 ms of resume signal and 10 ms of recovery (7.1.7.7)
            device.HostResume();
            Log("resume", "");
        }

        public bool Configured => configured;

        // the host does nothing: a test plays its part
        public bool Paused { get; set; }

        // every interrupt IN packet, also those that repeat the last one (Drain has the changes)
        public int ReportCount { get; private set; }

        // ------------------------------------------------------------------ the serial side
        public void WriteChar(byte value)
        {
            typed.Enqueue(value);
        }

        [field: Antmicro.Migrant.Transient]
        public event Action<byte> CharReceived;

        public uint BaudRate => 115200;

        public Bits StopBits => Bits.One;

        public Parity ParityBit => Parity.None;

        // ------------------------------------------------------------------ the bus
        private void Tick()
        {
            if(Paused)
            {
                return;
            }
            tick++;
            if(typed.Count > 0 && !outs.Any(p => p.Type == Bulk))
            {
                Error(typed.Count + " typed bytes dropped: " + (configured ? "the device has no serial port (CDC data) that takes them"
                                                                           : "the device is not configured"));
                typed.Clear();
            }
            if(!device.Attached)
            {
                if(state != State.Detached)
                {
                    Log("detached", "");
                    device.HostDisconnect();
                    Forget();
                }
                return;
            }
            if(suspended)
            {
                if(remoteWakeup)
                {
                    Resume();
                }
                return;
            }
            switch(state)
            {
            case State.Detached:
                Log("attached", "");
                device.HostConnect();
                state = State.Debounce;
                wait = tick + Ms(100);          // USB 2.0 7.1.7.3: 100 ms after attach before the reset
                break;
            case State.Debounce:
                if(tick >= wait)
                {
                    BusReset();
                }
                break;
            case State.Recovery:
                if(tick >= wait)
                {
                    state = State.Running;
                    if(address == 0 && packet0 == 0)
                    {
                        packet0 = 8;            // enough for the first 8 bytes, where the packet size is
                        Control(0x80, 6, 0x0100, 0, new byte[64], "device_descriptor_first", FirstDescriptor);
                    }
                    else
                    {
                        Control(0x00, 5, NewAddress, 0, new byte[0], "set_address", Addressed);
                    }
                }
                break;
            case State.Running:
                Step();
                break;
            }
        }

        private void Step()
        {
            if(tick < wait)
            {
                return;
            }
            if(current == null && requests.Count > 0)
            {
                current = requests.Dequeue();
                current.Started = tick;
            }
            if(current == null && reports.Count > 0)    // the report descriptors, asked for first, are read
            {
                Report(reports.Dequeue());
            }
            if(current != null)
            {
                Advance(current);
            }
            // a HID driver listens once it has read what the reports are
            var unread = requests.Any(t => t.Name == ReportDescriptor) || current?.Name == ReportDescriptor;
            foreach(var p in ins.ToArray())
            {
                if(tick >= p.Next && !(unread && p.Class == ClassHid))
                {
                    p.Next = tick + (p.Type == Interrupt ? (ulong)p.Interval * Ms(1) : 1);
                    PollIn(p);
                }
            }
            foreach(var p in outs.ToArray())
            {
                if(p.Type == Bulk && typed.Count > 0 && p.Queue.Count == 0)
                {
                    var chunk = new List<byte>();
                    while(typed.Count > 0 && chunk.Count < p.Size)
                    {
                        chunk.Add(typed.Dequeue());
                    }
                    p.Queue.Enqueue(chunk.ToArray());
                }
                if(p.Queue.Count > 0 && tick >= p.Next && outs.Contains(p))
                {
                    p.Next = tick + (p.Type == Interrupt ? (ulong)p.Interval * Ms(1) : 1);
                    PollOut(p);
                }
            }
        }

        // interrupt OUT when the interface has one (HID 1.11 4.4), else SET_REPORT (7.2.2)
        private void Report(byte[] data)
        {
            var h = hids.FirstOrDefault(x => x.HasOutput && (!x.HasIds || x.OutputIds.Contains(data[0])));
            if(h == null)
            {
                Error("output report not sent: no HID interface of the device has " + (hids.Any(x => x.HasOutput)
                      ? "an output report with ID " + data[0] : "an output report"));
                return;
            }
            var pipe = outs.FirstOrDefault(p => p.Type == Interrupt && p.Interface == h.Number);
            if(pipe == null)
            {
                Control(0x21, 0x09, 0x0200 | (h.HasIds ? data[0] : 0), h.Number, data, "set_report", null);
                return;
            }
            for(var i = 0; i < data.Length; i += pipe.Size)
            {
                pipe.Queue.Enqueue(data.Skip(i).Take(pipe.Size).ToArray());
            }
        }

        // which output reports a report descriptor declares, and how long its input reports are (HID 1.11 6.2.2: items of 0, 1, 2 or 4 data bytes)
        private static void ReadReports(Hid h, List<byte> d)
        {
            var id = (byte)0;
            int size = 0, count = 0;
            var pushed = new Stack<Tuple<byte, int, int>>();
            for(var i = 0; i < d.Count;)
            {
                if(d[i] == 0xFE)                // a long item: its size is the next byte
                {
                    i += 3 + (i + 1 < d.Count ? d[i + 1] : 0);
                    continue;
                }
                if((d[i] & 0xFC) == 0x84 && i + 1 < d.Count)
                {
                    h.HasIds = true;
                    id = d[i + 1];
                }
                else if((d[i] & 0xFC) == 0x90)
                {
                    h.HasOutput = true;
                    h.OutputIds.Add(id);
                }
                var bytes = (d[i] & 3) == 3 ? 4 : d[i] & 3;
                var value = d.Skip(i + 1).Take(bytes).Select((b, n) => b << 8 * n).Sum();
                switch(d[i] & 0xFC)
                {
                case 0x74:
                    size = value;
                    break;
                case 0x94:
                    count = value;
                    break;
                case 0xA4:
                    pushed.Push(Tuple.Create(id, size, count));
                    break;
                case 0xB4:
                    if(pushed.Count > 0)
                    {
                        (id, size, count) = (pushed.Peek().Item1, pushed.Peek().Item2, pushed.Pop().Item3);
                    }
                    break;
                case 0x80:
                    h.InputBits[id] = (h.InputBits.TryGetValue(id, out var bits) ? bits : 0) + size * count;
                    break;
                }
                i += 1 + bytes;
            }
        }

        // a report longer than a packet comes in several, the last one shorter or the one that makes it whole (USB 2.0 5.7.3)
        private byte[] Whole(Pipe p, byte[] packet)
        {
            p.Part.AddRange(packet);
            var h = hids.FirstOrDefault(x => x.Number == p.Interface);
            var id = h != null && h.HasIds && p.Part.Count > 0 ? p.Part[0] : (byte)0;
            if(packet.Length == p.Size && h != null && h.InputBits.TryGetValue(id, out var bits) && p.Part.Count < (bits + 7) / 8 + (h.HasIds ? 1 : 0))
            {
                return null;
            }
            var all = p.Part.ToArray();
            p.Part.Clear();
            return all;
        }

        private void PollIn(Pipe p)
        {
            var r = device.In(address, p.Number, out var data, out var data1);
            p.Silent = r == BoardmanHandshake.None ? p.Silent : 0;
            if(r == BoardmanHandshake.Ack)
            {
                if(data1 != p.Data1)
                {
                    Error("endpoint " + p.Number + " IN repeated a data toggle: packet dropped");
                    return;
                }
                p.Data1 = !p.Data1;
                if(data.Length > p.Size)
                {
                    Error("endpoint " + p.Number + " IN sent " + data.Length + " bytes, more than the " + p.Size
                          + " in its descriptor: no longer used");
                    ins.Remove(p);
                    return;
                }
                if(p.Type == Bulk)
                {
                    foreach(var b in data)
                    {
                        CharReceived?.Invoke(b);
                    }
                }
                else if(p.Class != ClassHid)
                {
                    Log("notification", Field("ep", p.Number) + "," + Field("data", Hex(data)));
                }
                else
                {
                    ReportCount++;
                    data = Whole(p, data);
                    if(data == null)
                    {
                        return;
                    }
                    var hex = Hex(data);
                    if(hex != p.Last)       // a device may send the same report every millisecond
                    {
                        p.Last = hex;
                        Log("report", Field("ep", p.Number) + "," + Field("interface", p.Interface) + "," + Field("data", hex));
                    }
                }
            }
            else if(r != BoardmanHandshake.Nak)
            {
                Halt(p, "IN", r);
            }
        }

        private void PollOut(Pipe p)
        {
            var r = device.Out(address, p.Number, p.Queue.Peek(), p.Data1);
            p.Silent = r == BoardmanHandshake.None ? p.Silent : 0;
            if(r == BoardmanHandshake.Ack)
            {
                p.Data1 = !p.Data1;
                Log("out", Field("ep", p.Number) + "," + Field("data", Hex(p.Queue.Dequeue())));
            }
            else if(r != BoardmanHandshake.Nak)
            {
                Halt(p, "OUT", r);
            }
        }

        private void Halt(Pipe p, string what, BoardmanHandshake r)
        {
            if(r == BoardmanHandshake.None && ++p.Silent < 3)
            {
                return;
            }
            Log("error", Field("why", "endpoint " + p.Number + " " + what + (r == BoardmanHandshake.Stall
                               ? " stalled" : " did not answer") + ": no longer used"));
            ins.Remove(p);
            outs.Remove(p);
        }

        // ------------------------------------------------------------------ control transfers
        private void Control(int type, int request, int value, int index, byte[] data, string name, Action<Transfer> done)
        {
            requests.Enqueue(new Transfer
            {
                Name = name, Done = done, Data = data, In = (type & 0x80) != 0,
                Setup = new byte[] { (byte)type, (byte)request, (byte)value, (byte)(value >> 8), (byte)index,
                                     (byte)(index >> 8), (byte)data.Length, (byte)(data.Length >> 8) },
            });
        }

        private void Advance(Transfer t)
        {
            BoardmanHandshake r;
            switch(t.Stage)
            {
            case Stage.Setup:
                r = device.Setup(address, 0, t.Setup);
                if(r == BoardmanHandshake.Ack)
                {
                    t.Stage = t.Data.Length == 0 ? Stage.Status : Stage.Data;
                    t.Data1 = true;
                }
                break;
            case Stage.Data:
                if(t.In)
                {
                    r = device.In(address, 0, out var got, out var data1);
                    if(r == BoardmanHandshake.Ack)
                    {
                        if(data1 != t.Data1)
                        {
                            Finish(t, "wrong data toggle in the data stage");
                            return;
                        }
                        t.Data1 = !t.Data1;
                        t.Got.AddRange(got);
                        // a packet shorter than the endpoint's ends the data, before the length asked for
                        if(got.Length < packet0 || t.Got.Count >= t.Data.Length)
                        {
                            t.Stage = Stage.Status;
                        }
                        if(got.Length > packet0 && t.Name != "device_descriptor_first")
                        {
                            Finish(t, "a packet of " + got.Length + " bytes on a " + packet0 + "-byte endpoint");
                            return;
                        }
                        if(t.Name == "device_descriptor_first")
                        {
                            t.Stage = Stage.Status;     // one packet is enough: it holds the packet size
                        }
                    }
                }
                else
                {
                    var chunk = t.Data.Skip(t.Sent).Take(packet0).ToArray();
                    r = device.Out(address, 0, chunk, t.Data1);
                    if(r == BoardmanHandshake.Ack)
                    {
                        t.Data1 = !t.Data1;
                        t.Sent += chunk.Length;
                        if(t.Sent >= t.Data.Length)
                        {
                            t.Stage = Stage.Status;
                        }
                    }
                }
                break;
            default:    // the status stage runs the other way, always DATA1
                if(t.In && t.Data.Length > 0)
                {
                    r = device.Out(address, 0, new byte[0], true);
                }
                else
                {
                    r = device.In(address, 0, out var status, out var pid1);
                    if(r == BoardmanHandshake.Ack && (status.Length != 0 || !pid1))
                    {
                        Finish(t, "the status stage was not an empty DATA1 packet");
                        return;
                    }
                }
                if(r == BoardmanHandshake.Ack)
                {
                    Finish(t, null);
                    return;
                }
                break;
            }
            t.Silent = r == BoardmanHandshake.None ? t.Silent + 1 : 0;
            if(r == BoardmanHandshake.Stall)
            {
                Finish(t, "stall");
            }
            else if(t.Silent >= SilentTries)
            {
                Finish(t, "no answer in the " + t.Stage.ToString().ToLower() + " stage");
            }
            else if(tick - t.Started > Ms(5000))
            {
                Finish(t, "not finished in 5 s (" + t.Stage.ToString().ToLower() + " stage)");   // USB 2.0 9.2.6.1
            }
        }

        private void Finish(Transfer t, string error)
        {
            t.Error = error;
            Log("control", Field("name", t.Name) + "," + Field("setup", Hex(t.Setup)) + ","
                + Field("data", Hex(t.In ? t.Got.ToArray() : t.Data)) + ",\"error\":" + (error == null ? "null" : Quote(error)));
            current = null;
            t.Done?.Invoke(t);
        }

        // ------------------------------------------------------------------ enumeration
        private void BusReset()
        {
            Log("reset", "");
            device.HostReset();
            state = State.Recovery;
            wait = tick + Ms(20);               // 10 ms of reset and 10 ms of recovery (7.1.7.5)
        }

        private bool Failed(Transfer t)
        {
            if(t.Error == null)
            {
                return false;
            }
            Error("enumeration stopped at " + t.Name + ": " + t.Error);
            state = State.Failed;
            return true;
        }

        private void FirstDescriptor(Transfer t)
        {
            if(Failed(t))
            {
                return;
            }
            packet0 = t.Got.Count >= 8 ? t.Got[7] : 0;
            if(packet0 != 8 && packet0 != 16 && packet0 != 32 && packet0 != 64)
            {
                t.Error = "bMaxPacketSize0 is " + packet0;
                Failed(t);
                return;
            }
            state = State.Debounce;             // a hub takes a request of its own to reset a port
            wait = tick + Ms(1);
        }

        private void Addressed(Transfer t)
        {
            if(Failed(t))
            {
                return;
            }
            address = NewAddress;
            wait = tick + Ms(2);                // 9.2.6.3: the device has 2 ms to take its address
            Control(0x80, 6, 0x0100, 0, new byte[18], "device_descriptor", d =>
            {
                if(Failed(d))
                {
                    return;
                }
                if(d.Got.Count != 18 || d.Got[1] != 1)
                {
                    d.Error = d.Got.Count + " bytes, not the 18 of a device descriptor";
                    Failed(d);
                    return;
                }
                strings = new[] { d.Got[14], d.Got[15], d.Got[16] };
                Control(0x80, 6, 0x0200, 0, new byte[9], "configuration_header", h =>
                {
                    if(Failed(h))
                    {
                        return;
                    }
                    if(h.Got.Count != 9 || h.Got[1] != 2 || h.Got[2] + (h.Got[3] << 8) < 9)
                    {
                        h.Error = h.Got.Count + " bytes, not the 9 a configuration descriptor starts with";
                        Failed(h);
                        return;
                    }
                    Control(0x80, 6, 0x0200, 0, new byte[h.Got[2] | (h.Got[3] << 8)], "configuration_descriptor", Configure);
                });
            });
        }

        private void Configure(Transfer t)
        {
            if(Failed(t))
            {
                return;
            }
            var config = t.Got.ToArray();
            if(config.Length != t.Data.Length)
            {
                t.Error = config.Length + " bytes of the " + t.Data.Length + " its header announces";
                Failed(t);
                return;
            }
            for(var i = 0; i < config.Length; i += config[i])
            {
                if(config[i] < 2 || i + config[i] > config.Length)
                {
                    t.Error = "the descriptor at byte " + i + " says it is " + config[i] + " bytes long, and " + (config.Length - i)
                              + " are left of wTotalLength";
                    Failed(t);
                    return;
                }
            }
            // strings with the 255 a PC asks for: the device ends the data early
            Control(0x80, 6, 0x0300, 0, new byte[255], "string_languages", null);
            foreach(var s in strings.Where(x => x != 0))
            {
                Control(0x80, 6, 0x0300 | s, 0x0409, new byte[255], "string_" + s, null);
            }
            Control(0x00, 9, config[5], 0, new byte[0], "set_configuration", c =>
            {
                if(!Failed(c))
                {
                    configured = true;
                    Interfaces(config);
                    Log("configured", "");
                }
            });
        }

        private void Interfaces(byte[] config)
        {
            int cls = 0, number = 0, alternate = 0, serial = -1;
            bool driven = false, afterModem = false;
            for(var i = 0; i < config.Length; i += config[i])       // Configure has checked the lengths
            {
                var type = config[i + 1];
                if(type == 4 && config[i] >= 9)
                {
                    number = config[i + 2];
                    alternate = config[i + 3];
                    cls = config[i + 5];
                    // the first serial port: a control interface of the abstract control model, then its data
                    var modem = cls == ClassCdc && config[i + 6] == 2 && serial < 0;
                    serial = cls == ClassCdcData && serial < 0 && afterModem ? number : serial;
                    afterModem = cls == ClassCdc ? modem : afterModem;
                    driven = alternate == 0 && (cls == ClassHid || modem || (cls == ClassCdcData && serial == number));
                    if(alternate != 0)
                    {
                        Limit("interface " + number + "'s alternate setting " + alternate + " is never selected: not simulated");
                    }
                    else if(!driven)
                    {
                        Limit("interface " + number + " (class " + cls + ", subclass " + config[i + 6] + ") is enumerated and left alone: "
                              + (serial >= 0 && (cls == ClassCdcData || cls == ClassCdc) ? "one serial port is simulated" : "the simulated host has no driver for it"));
                    }
                    if(driven && modem)         // CDC control: 115200 8N1, then DTR and RTS on, as opening the port does
                    {
                        Control(0x21, 0x20, 0, number, new byte[] { 0x00, 0xC2, 0x01, 0x00, 0, 0, 8 }, "set_line_coding", null);
                        Control(0x21, 0x22, 3, number, new byte[0], "set_control_line_state", null);
                    }
                }
                else if(type == 0x21 && cls == ClassHid && driven && config[i] >= 9)
                {
                    var hid = new Hid { Number = number };
                    hids.Add(hid);
                    Control(0x21, 0x0A, 0, number, new byte[0], "set_idle", null);       // a device may stall this one
                    Control(0x81, 6, 0x2200, number, new byte[config[i + 7] | (config[i + 8] << 8)], ReportDescriptor,
                            t => ReadReports(hid, t.Got));
                }
                else if(type == 5 && config[i] >= 7)
                {
                    var p = new Pipe
                    {
                        Class = cls, Interface = number,
                        Number = config[i + 2] & 0x0F, Type = config[i + 3] & 3, Interval = Math.Max(1, (int)config[i + 6]),
                        Size = (config[i + 4] | (config[i + 5] << 8)) & 0x7FF,
                    };
                    if(p.Type != Interrupt && p.Type != Bulk)
                    {
                        Limit("endpoint " + p.Number + " is " + (p.Type == 1 ? "isochronous" : "a second control endpoint")
                              + ": not simulated");
                    }
                    else if(driven && p.Size == 0)
                    {
                        Error("endpoint " + p.Number + " has a packet size of 0: not used");
                    }
                    else if(driven)
                    {
                        ((config[i + 2] & 0x80) != 0 ? ins : outs).Add(p);
                    }
                }
            }
        }

        private void Forget()
        {
            state = State.Detached;
            var lost = typed.Count + reports.Count + outs.Sum(p => p.Queue.Count);
            if(lost > 0)
            {
                Error("the device left the bus with " + lost + " typed bytes or reports not sent");
            }
            requests.Clear();
            reports.Clear();
            typed.Clear();
            hids.Clear();
            ins.Clear();
            outs.Clear();
            current = null;
            strings = new byte[0];
            address = packet0 = 0;
            configured = suspended = remoteWakeup = false;
            wait = 0;
            ReportCount = 0;
        }

        // ------------------------------------------------------------------ the log
        private void Log(string kind, string fields)
        {
            if(machine.SystemBus.TryGetCurrentCPU(out var cpu) && cpu.OnPossessedThread)
            {
                cpu.SyncTime();         // Renode's clock moves once per slice of time
            }
            var t = machine.ElapsedVirtualTime.TimeElapsed.TotalSeconds;
            lock(events)
            {
                events.Add("{\"t\":" + t.ToString("0.000000", System.Globalization.CultureInfo.InvariantCulture)
                           + "," + Field("event", kind) + (fields == "" ? "" : "," + fields) + "}");
            }
        }

        // the device is right, this host can't do it
        private void Limit(string why) => Log("limit", Field("why", why));

        private void Error(string why) => Log("error", Field("why", why));

        private static string Field(string k, string v) => "\"" + k + "\":" + Quote(v);

        private static string Field(string k, int v) => "\"" + k + "\":" + v;

        private static string Quote(string v) => "\"" + v.Replace("\\", "\\\\").Replace("\"", "\\\"") + "\"";

        private static string Hex(byte[] b)
        {
            var s = new StringBuilder();
            foreach(var x in b)
            {
                s.Append(x.ToString("x2"));
            }
            return s.ToString();
        }

        private static byte[] Bytes(string hex) =>
            Enumerable.Range(0, hex.Length / 2).Select(i => Convert.ToByte(hex.Substring(2 * i, 2), 16)).ToArray();

        private static ulong Ms(int ms) => (ulong)ms * TicksPerSecond / 1000;

        private const string ReportDescriptor = "report_descriptor";
        private const ulong TicksPerSecond = 8000;      // one try per endpoint every 125 us
        private const int NewAddress = 5, SilentTries = 24, Bulk = 2, Interrupt = 3;
        private const int ClassCdc = 2, ClassHid = 3, ClassCdcData = 10;

        private readonly IMachine machine;
        private readonly IBoardmanUsbDevice device;
        private readonly LimitTimer timer;
        private readonly List<string> events = new List<string>();
        private readonly Queue<Transfer> requests = new Queue<Transfer>();
        private readonly Queue<byte> typed = new Queue<byte>();
        private readonly Queue<byte[]> reports = new Queue<byte[]>();
        private readonly List<Hid> hids = new List<Hid>();
        private readonly List<Pipe> ins = new List<Pipe>();
        private readonly List<Pipe> outs = new List<Pipe>();
        private Transfer current;
        private State state;
        private ulong tick, wait;
        private int address, packet0;
        private bool configured, suspended, remoteWakeup;
        private byte[] strings = new byte[0];

        private enum State { Detached, Debounce, Recovery, Running, Failed }

        private enum Stage { Setup, Data, Status }

        private class Hid
        {
            public int Number;
            public bool HasOutput, HasIds;
            public readonly HashSet<byte> OutputIds = new HashSet<byte>();
            public readonly Dictionary<byte, int> InputBits = new Dictionary<byte, int>();      // of each report ID's input report
        }

        private class Pipe
        {
            public int Class, Interface, Number, Type, Interval, Size, Silent;
            public ulong Next;
            public bool Data1;
            public string Last;
            public readonly Queue<byte[]> Queue = new Queue<byte[]>();
            public readonly List<byte> Part = new List<byte>();         // of a report whose other packets are still to come
        }

        private class Transfer
        {
            public string Name, Error;
            public byte[] Setup, Data;
            public bool In, Data1;
            public int Sent, Silent;
            public ulong Started;
            public Stage Stage;
            public Action<Transfer> Done;
            public readonly List<byte> Got = new List<byte>();
        }
    }
}
