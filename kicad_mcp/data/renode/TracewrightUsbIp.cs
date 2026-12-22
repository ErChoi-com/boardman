// The simulated USB device, offered to a real computer: a USB/IP server in front of TracewrightStm32Usb, in the place of
// TracewrightUsbHost. A Linux PC (`usbip attach -r 127.0.0.1 -b 1-1`, or any other USB/IP client) then enumerates the
// firmware with its own drivers. The protocol is the Linux kernel's Documentation/usb/usbip_protocol.rst, version 1.1.1.
//
// The client only sends whole transfers (URBs): this cuts them into packets, keeps the data toggles, and does what the
// client's kernel leaves to the side the device is on, the bus reset and SET_ADDRESS. It listens on this machine only.
using System;
using System.Collections.Concurrent;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Threading;
using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.Timers;

namespace Antmicro.Renode.Peripherals.USB
{
    public class TracewrightUsbIp : IPeripheral
    {
        public TracewrightUsbIp(IMachine machine, TracewrightStm32Usb device)
        {
            this.device = device;
            timer = new LimitTimer(machine.ClockSource, TicksPerSecond, this, "usbip", 1, eventEnabled: true, enabled: false);
            timer.LimitReached += Tick;
        }

        public void Reset()                     // the MCU's reset lets go of the pull-up: the cable is out
        {
            Detached();
        }

        // starts the server on 127.0.0.1; port 0 takes a free one. Returns the port.
        public int Listen(int port)
        {
            if(listener != null)
            {
                return ((IPEndPoint)listener.LocalEndpoint).Port;
            }
            listener = new TcpListener(IPAddress.Loopback, port);
            listener.Start();
            timer.Enabled = true;
            new Thread(Serve) { IsBackground = true, Name = "usbip" }.Start();
            return ((IPEndPoint)listener.LocalEndpoint).Port;
        }

        public void Stop()
        {
            timer.Enabled = false;
            listener?.Stop();
            listener = null;
            client?.Close();
        }

        // one line: whether the device is ready or attached, transfers done, and what went wrong
        public string Status()
        {
            lock(errors)
            {
                return (client != null ? "attached" : ready ? "ready" : "no device") + ", " + done + " transfers"
                       + string.Concat(errors.Select(e => "; " + e));
            }
        }

        // ------------------------------------------------------------------ the network side (its own thread)
        private void Serve()
        {
            var l = listener;
            while(true)
            {
                TcpClient c;
                try
                {
                    c = l.AcceptTcpClient();
                }
                catch(Exception)                // stopped
                {
                    return;
                }
                new Thread(() => Serve(c)) { IsBackground = true, Name = "usbip client" }.Start();
            }
        }

        private void Serve(TcpClient c)
        {
            try
            {
                c.NoDelay = true;
                c.ReceiveTimeout = Patience;    // until it is attached
                c.SendTimeout = Patience;
                Client(c);
            }
            catch(Exception e) when(e is IOException || e is ObjectDisposedException || e is SocketException)
            {
            }
            finally
            {
                if(Interlocked.CompareExchange(ref client, null, c) == c)
                {
                    arrived.Enqueue(new Urb { Command = Gone });
                }
                c.Close();
            }
        }

        private void Client(TcpClient c)
        {
            var s = c.GetStream();
            while(true)
            {
                var head = Read(s, 8);
                var code = head[2] << 8 | head[3];
                var known = head[0] == 1 && head[1] == 0x11;
                if(known && code == 0x8005)     // OP_REQ_DEVLIST
                {
                    var on = Volatile.Read(ref ready);
                    var o = new List<byte> { 1, 0x11, 0, 5, 0, 0, 0, 0, 0, 0, 0, (byte)(on ? 1 : 0) };
                    if(on)
                    {
                        o.AddRange(Describe());
                        o.AddRange(interfaces);
                    }
                    s.Write(o.ToArray(), 0, o.Count);
                    return;
                }
                if(!known || code != 0x8003)
                {
                    Error("a USB/IP client asked for something unknown (" + BitConverter.ToString(head) + ")");
                    return;
                }
                var bus = Encoding.ASCII.GetString(Read(s, 32)).TrimEnd('\0');
                var ok = bus == BusId && Volatile.Read(ref ready) && Interlocked.CompareExchange(ref client, c, null) == null;
                var r = new List<byte> { 1, 0x11, 0, 3, 0, 0, 0, (byte)(ok ? 0 : 1) };
                if(ok)
                {
                    r.AddRange(Describe());
                    c.ReceiveTimeout = 0;
                }
                s.Write(r.ToArray(), 0, r.Count);
                if(!ok)
                {
                    return;
                }
                while(true)
                {
                    var h = Read(s, 48);
                    var u = new Urb { Command = Word(h, 0), Seq = Word(h, 4), In = Word(h, 12) == 1, Ep = Word(h, 16),
                                      Flags = Word(h, 20), Length = Word(h, 24), Packets = Word(h, 32), Interval = Word(h, 36),
                                      Setup = h.Skip(40).ToArray(), From = c };
                    if(u.Command == Submit)
                    {
                        if(u.Length < 0 || u.Length > MaxTransfer || u.Ep < 0 || u.Ep > 15)
                        {
                            Error("a transfer of " + u.Length + " bytes on endpoint " + u.Ep + " was refused, the client is disconnected");
                            return;
                        }
                        if(u.Packets > MostPackets)
                        {
                            Error("a transfer of " + u.Packets + " isochronous packets was refused, the client is disconnected");
                            return;
                        }
                        u.Packets = Math.Max(u.Packets, 0);     // only an isochronous request has any, 16 bytes each after its data
                        u.Data = u.In ? new byte[0] : Read(s, u.Length);
                        u.List = Read(s, 16 * u.Packets);
                        if(Volatile.Read(ref queued) + u.Bytes > MostBytes)      // the clock stands still, or lags
                        {
                            Error("the USB/IP client has over " + (MostBytes >> 20) + " MB waiting and is disconnected");
                            return;
                        }
                    }
                    else if(u.Command != Unlink)
                    {
                        Error("USB/IP command " + u.Command + " is unknown, the client is disconnected");
                        return;
                    }
                    if(arrived.Count >= MostArrived)
                    {
                        Error("the USB/IP client has over " + MostArrived + " requests waiting and is disconnected");
                        return;
                    }
                    Interlocked.Add(ref queued, u.Bytes);
                    arrived.Enqueue(u);
                }
            }
        }

        private byte[] Describe()               // struct usbip_usb_device
        {
            var d = descriptor;
            var o = new List<byte>();
            o.AddRange(Encoding.ASCII.GetBytes("/sys/devices/tracewright/usb1/" + BusId).Concat(new byte[256]).Take(256));
            o.AddRange(Encoding.ASCII.GetBytes(BusId).Concat(new byte[32]).Take(32));
            o.AddRange(new byte[] { 0, 0, 0, 1, 0, 0, 0, Address, 0, 0, 0, FullSpeed });
            o.AddRange(new[] { d[9], d[8], d[11], d[10], d[13], d[12], d[4], d[5], d[6], (byte)0, d[17], (byte)(interfaces.Length / 4) });
            return o.ToArray();
        }

        private static byte[] Read(Stream s, int n)
        {
            var b = new byte[n];
            for(var i = 0; i < n;)
            {
                var k = s.Read(b, i, n - i);
                if(k <= 0)
                {
                    throw new IOException("closed");
                }
                i += k;
            }
            return b;
        }

        private static int Word(byte[] b, int i) => b[i] << 24 | b[i + 1] << 16 | b[i + 2] << 8 | b[i + 3];

        private static void Put(byte[] b, int i, int v)
        {
            for(var k = 0; k < 4; k++)
            {
                b[i + k] = (byte)(v >> (24 - 8 * k));
            }
        }

        private void Reply(Urb u, int command, int status)
        {
            if(u.From == null)
            {
                u.Done(status);
                return;
            }
            var data = command == ReturnSubmit && u.In ? u.Got.ToArray() : new byte[0];
            var list = command == ReturnSubmit ? u.List : new byte[0];      // each packet: offset, length, sent, status
            for(var i = 0; i < list.Length; i += 16)
            {
                Put(list, i + 8, 0);
                Put(list, i + 12, ExDev);
            }
            var b = new byte[48 + data.Length + list.Length];
            Put(b, 0, command);
            Put(b, 4, u.Seq);
            Put(b, 20, status);
            if(command == ReturnSubmit)
            {
                Put(b, 24, u.In ? data.Length : u.Sent);
                Put(b, 32, u.Packets);
            }
            data.CopyTo(b, 48);
            list.CopyTo(b, 48 + data.Length);
            done++;
            try
            {
                u.From.GetStream().Write(b, 0, b.Length);
            }
            catch(Exception e) when(e is IOException || e is ObjectDisposedException || e is InvalidOperationException)
            {
                if(client == u.From && u.From.Connected)
                {
                    Error("the USB/IP client took no data for " + Patience / 1000 + " s and is disconnected");
                }
                u.From.Close();
            }
        }

        // ------------------------------------------------------------------ the bus side (the machine's clock)
        private void Tick()
        {
            tick++;
            while(arrived.TryDequeue(out var u))
            {
                Interlocked.Add(ref queued, -u.Bytes);
                Take(u);
            }
            if(!device.Attached)
            {
                if(state != State.Detached)
                {
                    device.HostDisconnect();
                    Detached();
                }
                return;
            }
            if(tick < wait)
            {
                return;
            }
            switch(state)
            {
            case State.Detached:
                device.HostConnect();
                state = State.Debounce;
                wait = tick + Ms(100);          // USB 2.0 7.1.7.3
                return;
            case State.Debounce:
                device.HostReset();
                address = 0;
                packet0 = 64;
                data1.Clear();
                state = State.Running;
                wait = tick + Ms(20);           // 7.1.7.5: 10 ms of reset, 10 ms of recovery
                Own(0x80, 6, 0x0100, 8, first =>
                {
                    packet0 = first[7];
                    Own(0, 5, Address, 0, _ =>
                    {
                        address = Address;
                        wait = tick + Ms(2);    // 9.2.6.3
                        Own(0x80, 6, 0x0100, 18, d =>
                        {
                            descriptor = d;
                            Own(0x80, 6, 0x0200, 9, h => Own(0x80, 6, 0x0200, h[2] | h[3] << 8, Configuration));
                        });
                    });
                });
                return;
            case State.Running:
                foreach(var u in urbs.GroupBy(x => x.Ep == 0 ? 0 : x.Ep | (x.In ? 0x80 : 0)).Select(g => g.First()).ToArray())
                {
                    Step(u);                    // the oldest of each endpoint
                }
                return;
            }
        }

        private void Configuration(byte[] c)
        {
            var o = new List<byte>();
            var face = 0;                       // the interface and its setting that the endpoints belong to
            var setting = 0;
            sizes.Clear();
            settings.Clear();
            for(var i = 0; i + 1 < c.Length && c[i] >= 2 && i + c[i] <= c.Length; i += c[i])
            {
                if(c[i + 1] == 4 && c[i] >= 9)
                {
                    face = c[i + 2];
                    setting = c[i + 3];
                    if(setting == 0)
                    {
                        o.AddRange(new byte[] { c[i + 5], c[i + 6], c[i + 7], 0 });
                    }
                }
                if(c[i + 1] == 5 && c[i] >= 7)
                {
                    var size = (c[i + 4] | c[i + 5] << 8) & 0x7FF;
                    settings.Add(new[] { face, setting, c[i + 2], size });
                    if(!sizes.ContainsKey(c[i + 2]))
                    {
                        sizes[c[i + 2]] = size;
                    }
                    if((c[i + 3] & 3) == 1)
                    {
                        Error("endpoint " + (c[i + 2] & 15) + " is isochronous: not simulated");
                    }
                }
            }
            interfaces = o.ToArray();
            Volatile.Write(ref ready, true);
        }

        // a control request of this side's own; `then` gets its data, and an error ends the enumeration
        private void Own(int type, int request, int value, int length, Action<byte[]> then)
        {
            var u = new Urb { Until = tick + Ms(Answer), Command = Submit, In = (type & 0x80) != 0, Length = length, Data = new byte[0],
                              Setup = new byte[] { (byte)type, (byte)request, (byte)value, (byte)(value >> 8), 0, 0, (byte)length, (byte)(length >> 8) } };
            u.Done = status =>
            {
                if(status != 0 || u.Got.Count < (u.In ? length : 0))
                {
                    Error("the device failed request " + request + " (" + status + ", " + u.Got.Count + " of " + length + " bytes)");
                    state = State.Failed;
                    return;
                }
                then(u.Got.ToArray());
            };
            urbs.Add(u);
        }

        private void Take(Urb u)
        {
            if(u.Command == Gone)               // the client let go: the next one finds a freshly reset device
            {
                urbs.RemoveAll(x => x.From != null);
                if(state == State.Running)
                {
                    urbs.Clear();
                    Volatile.Write(ref ready, false);
                    state = State.Debounce;
                }
                return;
            }
            if(u.From != client)
            {
                return;
            }
            if(u.Command == Unlink)             // the URB to take back is where a submit has its flags
            {
                var n = urbs.RemoveAll(x => x.From == u.From && x.Seq == u.Flags);
                Reply(u, ReturnUnlink, n > 0 ? ConnReset : 0);
                return;
            }
            if(u.Ep != 0 && !sizes.ContainsKey(u.Ep | (u.In ? 0x80 : 0)))
            {
                Reply(u, ReturnSubmit, Pipe);
                return;
            }
            if(urbs.Count >= MostRequests || urbs.Sum(x => (long)x.Data.Length) + u.Data.Length > MostBytes)
            {
                Error("the USB/IP client has over " + MostRequests + " requests or " + (MostBytes >> 20) + " MB waiting and is disconnected");
                u.From.Close();
                return;
            }
            urbs.Add(u);
        }

        private void Step(Urb u)
        {
            if(u.Until != 0 && u.Until < tick)
            {
                End(u, TimedOut);
                return;
            }
            if(u.Packets > 0)                   // isochronous: every packet fails, and the whole ends when its time on the bus is over
            {
                if(u.Over == 0)
                {
                    u.Over = tick + Ms(u.Packets);
                }
                if(tick >= u.Over)
                {
                    End(u, 0);
                }
                return;
            }
            if(tick < u.Next)
            {
                return;
            }
            u.Next = tick + (u.Interval > 0 ? (ulong)u.Interval * Ms(1) : 1);
            var control = u.Ep == 0;
            var status = control && u.Stage == Stage.Status;
            var max = control ? packet0 : sizes[u.Ep | (u.In ? 0x80 : 0)];
            var key = u.Ep | (u.In ? 0x80 : 0);
            TracewrightHandshake r;
            if(control && u.Stage == Stage.Setup)
            {
                r = device.Setup(address, 0, u.Setup);
                if(r == TracewrightHandshake.Ack)
                {
                    u.Toggle = true;
                    u.Stage = u.Length == 0 ? Stage.Status : Stage.Data;
                }
            }
            else if(status ? !u.In || u.Length == 0 : u.In)
            {
                r = device.In(address, u.Ep, out var got, out var pid1);
                if(r == TracewrightHandshake.Ack)
                {
                    var expected = control ? u.Toggle || status : data1.Contains(key);
                    if(status)
                    {
                        End(u, got.Length == 0 && pid1 ? 0 : Protocol);
                        return;
                    }
                    if(pid1 != expected)        // a packet already seen: acknowledged and dropped
                    {
                        u.Silent = 0;
                        return;
                    }
                    Flip(u, key, control);
                    if(got.Length > max || u.Got.Count + got.Length > u.Length)
                    {
                        End(u, Overflow);
                        return;
                    }
                    u.Got.AddRange(got);
                    if(got.Length < max || u.Got.Count == u.Length)
                    {
                        if(!control)
                        {
                            End(u, u.Got.Count < u.Length && (u.Flags & ShortNotOk) != 0 ? RemoteIo : 0);
                            return;
                        }
                        u.Stage = Stage.Status;
                    }
                    else if(!control)
                    {
                        u.Next = tick + 1;      // the rest of a transfer that has begun
                    }
                }
            }
            else
            {
                var chunk = status ? new byte[0] : u.Data.Skip(u.Sent).Take(max).ToArray();
                r = device.Out(address, u.Ep, chunk, control ? u.Toggle || status : data1.Contains(key));
                if(r == TracewrightHandshake.Ack)
                {
                    if(status)
                    {
                        End(u, 0);
                        return;
                    }
                    Flip(u, key, control);
                    u.Sent += chunk.Length;
                    if(u.Sent == u.Length && (control || chunk.Length < max || (u.Flags & ZeroPacket) == 0))
                    {
                        if(!control)
                        {
                            End(u, 0);
                            return;
                        }
                        u.Stage = Stage.Status;
                    }
                }
            }
            u.Silent = r == TracewrightHandshake.None ? u.Silent + 1 : 0;
            if(r == TracewrightHandshake.Stall)
            {
                End(u, Pipe);
            }
            else if(u.Silent >= (control ? 24 : 3))
            {
                End(u, Protocol);
            }
        }

        private void Flip(Urb u, int key, bool control)
        {
            if(control)
            {
                u.Toggle = !u.Toggle;
            }
            else if(!data1.Remove(key))
            {
                data1.Add(key);
            }
        }

        private void End(Urb u, int status)
        {
            urbs.Remove(u);
            if(u.Ep == 0 && status == 0)        // what starts an endpoint's toggles over (9.1.1.5, 9.4.5)
            {
                var type = u.Setup[0];
                var request = u.Setup[1];
                if(type == 0 && request == 9)
                {
                    data1.Clear();
                }
                else if(type == 1 && request == 11)     // only this interface's endpoints
                {
                    foreach(var x in settings.Where(x => x[0] == u.Setup[4]))
                    {
                        data1.Remove(x[2]);
                        if(x[1] == u.Setup[2])
                        {
                            sizes[x[2]] = x[3];
                        }
                    }
                }
                else if(type == 2 && request == 1 && u.Setup[2] == 0)
                {
                    data1.Remove(u.Setup[4]);
                }
            }
            Reply(u, ReturnSubmit, status);
        }

        private void Detached()
        {
            state = State.Detached;
            Volatile.Write(ref ready, false);
            urbs.Clear();
            wait = 0;
            client?.Close();                    // the client's kernel sees the device unplugged
        }

        private void Error(string why)
        {
            lock(errors)
            {
                if(errors.Count < 20 && !errors.Contains(why))
                {
                    errors.Add(why);
                }
            }
            this.Log(LogLevel.Warning, "{0}", why);
        }

        private static ulong Ms(int ms) => (ulong)ms * TicksPerSecond / 1000;

        private const string BusId = "1-1";
        private const byte Address = 5, FullSpeed = 2;
        private const ulong TicksPerSecond = 8000;      // one try per endpoint every 125 us, as TracewrightUsbHost
        private const int MaxTransfer = 1 << 20, Patience = 2000;                       // bytes; ms for a client that says or takes nothing
        private const int MostRequests = 1000, MostBytes = 1 << 24, MostPackets = 1024, MostArrived = 1 << 19; // of a client at a time; of an isochronous request
        private const int Answer = 5000;                                                // ms for a standard request (USB 2.0 9.2.6.1)
        private const int Submit = 1, Unlink = 2, ReturnSubmit = 3, ReturnUnlink = 4, Gone = -1;
        private const int ShortNotOk = 1, ZeroPacket = 0x40;                            // URB_* flags
        private const int Pipe = -32, Protocol = -71, Overflow = -75, ConnReset = -104, RemoteIo = -121, TimedOut = -110, ExDev = -18;    // Linux errno

        private readonly TracewrightStm32Usb device;
        private readonly LimitTimer timer;
        private readonly ConcurrentQueue<Urb> arrived = new ConcurrentQueue<Urb>();
        private readonly List<Urb> urbs = new List<Urb>();
        private readonly HashSet<int> data1 = new HashSet<int>();               // endpoints whose next packet is DATA1
        private readonly Dictionary<int, int> sizes = new Dictionary<int, int>();
        private readonly List<int[]> settings = new List<int[]>();              // interface, setting, endpoint, packet size
        private readonly List<string> errors = new List<string>();
        private TcpClient client;                       // the attached one
        private TcpListener listener;
        private byte[] descriptor = new byte[18], interfaces = new byte[0];
        private bool ready;
        private State state;
        private ulong tick, wait;
        private int address, packet0, done;
        private int queued;                             // bytes in `arrived`, packet lists too

        private enum State { Detached, Debounce, Running, Failed }

        private enum Stage { Setup, Data, Status }

        private class Urb
        {
            public int Command, Seq, Ep, Flags, Length, Packets, Interval, Sent, Silent;
            public bool In, Toggle;
            public byte[] Setup, Data = new byte[0], List = new byte[0];
            public int Bytes => Data.Length + List.Length;
            public ulong Next, Until, Over;
            public Stage Stage;
            public TcpClient From;
            public Action<int> Done;
            public readonly List<byte> Got = new List<byte>();
        }
    }
}
