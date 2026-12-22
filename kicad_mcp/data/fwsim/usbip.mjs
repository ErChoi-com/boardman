// A chip's USB device offered to a real computer over USB/IP: what data/renode/TracewrightUsbIp.cs is for Renode, for the
// simulators here. A Linux PC (`usbip attach -r 127.0.0.1 -b 1-1`, or any other USB/IP client) then enumerates the firmware
// with its own drivers. The protocol is the Linux kernel's Documentation/usb/usbip_protocol.rst, version 1.1.1. The client only sends whole transfers (URBs):
// this cuts them into packets, keeps the data toggles, and does the bus reset and SET_ADDRESS, which the client's kernel
// leaves to the side the device is on. It listens on this machine only.
//
// The port it plugs into: attached, plug(), unplug(), reset(), resetDone(), startOfFrame(), and setup(), in(), out(), which answer as the
// device's controller does: 'ack', 'nak', 'stall', or 'none' for nothing at all.
import { createServer } from 'node:net';

const BUS = '1-1', ADDRESS = 5, FULL_SPEED = 2;
const TICK = 125e3, FRAME = 8;                                  // ns: one try per endpoint; ticks in a frame of 1 ms
const MAX_TRANSFER = 1 << 20, PATIENCE = 2000, MAX_WAITING = 1 << 22;       // bytes; ms a client may say nothing before it attaches; bytes not taken
const MOST_REQUESTS = 1000, MOST_BYTES = 1 << 24, MOST_PACKETS = 1024;        // of a client at a time; of an isochronous request
const ANSWER = 5000;                                             // ms for a standard request (USB 2.0 9.2.6.1)
const SUBMIT = 1, UNLINK = 2, DID_SUBMIT = 3, DID_UNLINK = 4;
const SHORT_NOT_OK = 1, ZERO_PACKET = 0x40;                                 // URB_* flags
const PIPE = -32, PROTOCOL = -71, OVERFLOW = -75, CONNRESET = -104, REMOTEIO = -121, TIMEDOUT = -110, EXDEV = -18;    // Linux errno

export class UsbIp {
  constructor() {
    Object.assign(this, { client: null, errors: [], done: 0, urbs: [], toggles: new Set(), sizes: new Map(), settings: [], ready: false,
      state: 'detached', tick: 0, wait: 0, address: 0, packet0: 64, descriptor: Buffer.alloc(18), interfaces: Buffer.alloc(0) });
  }

  listen(port) {
    this.server = createServer(s => this.serve(s));
    return new Promise((ok, no) => {
      this.server.once('error', no);
      this.server.listen(port, '127.0.0.1', () => { this.port = this.server.address().port; ok(); });
    });
  }

  // one line: whether the device is ready or attached, transfers done, and what went wrong
  status() {
    return `${this.client ? 'attached' : this.ready ? 'ready' : 'no device'}, ${this.done} transfers${this.errors.map(e => `; ${e}`).join('')}`;
  }

  error(why) { if (this.errors.length < 20 && !this.errors.includes(why)) this.errors.push(why); }

  // ------------------------------------------------------------------ the network side
  serve(s) {
    let got = Buffer.alloc(0);
    s.setNoDelay(true);
    s.setTimeout(PATIENCE, () => { if (this.client !== s) s.destroy(); });
    s.on('error', () => {});
    s.on('close', () => { if (this.client === s) { this.client = null; this.gone(); } });
    s.on('data', d => {
      if (s.destroyed || s.writableEnded) return;       // it has had its answer
      got = Buffer.concat([got, d]);
      for (;;) {
        const n = this.client === s ? this.urb(s, got) : this.ask(s, got);
        if (!n) return;
        got = got.subarray(n);
      }
    });
  }

  // a request before the device is attached; returns the bytes it took, 0 when it isn't all there
  ask(s, b) {
    if (b.length < 8 || s.destroyed || s.writableEnded) return 0;
    const code = b.readUInt16BE(2), known = b.readUInt16BE(0) === 0x0111;
    if (known && code === 0x8005) {             // OP_REQ_DEVLIST
      const list = this.ready ? [this.describe(), this.interfaces] : [];
      s.end(Buffer.concat([Buffer.from([1, 0x11, 0, 5, 0, 0, 0, 0, 0, 0, 0, list.length ? 1 : 0]), ...list]));
      return 8;
    }
    if (!known || code !== 0x8003) {
      this.error(`a USB/IP client asked for something unknown (${b.subarray(0, 8).toString('hex')})`);
      s.destroy();
      return 0;
    }
    if (b.length < 40) return 0;
    const ok = b.toString('latin1', 8, 40).replace(/\0.*$/s, '') === BUS && this.ready && !this.client;
    const head = Buffer.from([1, 0x11, 0, 3, 0, 0, 0, ok ? 0 : 1]);
    if (!ok) { s.end(head); return 40; }
    this.client = s;
    s.setTimeout(0);
    s.write(Buffer.concat([head, this.describe()]));
    return 40;
  }

  urb(s, b) {
    if (b.length < 48 || s.destroyed) return 0;
    const w = i => b.readInt32BE(i);
    const u = { from: s, seq: w(4), in: w(12) === 1, ep: w(16), flags: w(20), length: w(24), packets: w(32), interval: w(36),
      setup: Buffer.from(b.subarray(40, 48)), got: [], sent: 0, silent: 0, next: 0, stage: 'setup' };
    if (w(0) === UNLINK) {                      // the URB to take back is where a submit has its flags
      const n = this.urbs.length;
      this.urbs = this.urbs.filter(x => x.from !== s || x.seq !== u.flags);
      this.reply(u, DID_UNLINK, this.urbs.length < n ? CONNRESET : 0);
      return 48;
    }
    if (w(0) !== SUBMIT || u.length < 0 || u.length > MAX_TRANSFER || u.ep < 0 || u.ep > 15) {
      this.error(w(0) === SUBMIT ? `a transfer of ${u.length} bytes on endpoint ${u.ep} was refused, the client is disconnected`
        : `USB/IP command ${w(0)} is unknown, the client is disconnected`);
      s.destroy();
      return 0;
    }
    if (u.packets > MOST_PACKETS) {
      this.error(`a transfer of ${u.packets} isochronous packets was refused, the client is disconnected`);
      s.destroy();
      return 0;
    }
    u.packets = Math.max(u.packets, 0);         // only an isochronous request has any, 16 bytes each after its data
    const data = 48 + (u.in ? 0 : u.length), n = data + 16 * u.packets;
    if (b.length < n) return 0;
    u.data = Buffer.from(b.subarray(48, data));
    u.list = Buffer.from(b.subarray(data, n));
    if (this.urbs.length >= MOST_REQUESTS || this.urbs.reduce((v, x) => v + x.data.length, u.data.length) > MOST_BYTES) {
      this.error(`the USB/IP client has over ${MOST_REQUESTS} requests or ${MOST_BYTES >> 20} MB waiting and is disconnected`);
      s.destroy();
      return 0;
    }
    if (u.ep && !this.sizes.has(this.key(u))) this.reply(u, DID_SUBMIT, PIPE);
    else this.urbs.push(u);
    return n;
  }

  describe() {                                  // struct usbip_usb_device
    const o = Buffer.alloc(312), d = this.descriptor;
    o.write(`/sys/devices/tracewright/usb1/${BUS}`, 0, 'latin1');
    o.write(BUS, 256, 'latin1');
    o.writeUInt32BE(1, 288);
    o.writeUInt32BE(ADDRESS, 292);
    o.writeUInt32BE(FULL_SPEED, 296);
    o.set([d[9], d[8], d[11], d[10], d[13], d[12], d[4], d[5], d[6], 0, d[17], this.interfaces.length / 4], 300);
    return o;
  }

  reply(u, command, status) {
    if (!u.from) { u.then(status); return; }
    const data = Buffer.from(command === DID_SUBMIT && u.in ? u.got : []), b = Buffer.alloc(48);
    const list = command === DID_SUBMIT && u.packets ? u.list : Buffer.alloc(0);        // each packet: offset, length, sent, status
    for (let i = 0; i < list.length; i += 16) { list.writeInt32BE(0, i + 8); list.writeInt32BE(EXDEV, i + 12); }
    b.writeInt32BE(command, 0);
    b.writeInt32BE(u.seq, 4);
    b.writeInt32BE(status, 20);
    if (command === DID_SUBMIT) { b.writeInt32BE(u.in ? data.length : u.sent, 24); b.writeInt32BE(u.packets, 32); }
    this.done++;
    if (u.from.destroyed) return;
    u.from.write(Buffer.concat([b, data, list]));
    if (u.from.writableLength > MAX_WAITING) {
      this.error(`the USB/IP client left ${MAX_WAITING >> 20} MB untaken and is disconnected`);
      u.from.destroy();
    }
  }

  // ------------------------------------------------------------------ the bus side, on the chip's clock
  plugInto(port, clock) {                       // again after each reset of the chip, which lets go of the pull-up
    this.detached();
    this.port_ = port;
    const alarm = clock.createAlarm(() => { alarm.schedule(TICK); this.step(); });
    alarm.schedule(TICK);
  }

  step() {
    const p = this.port_;
    this.tick++;
    if (!p.attached) {
      if (this.state !== 'detached') { p.unplug(); this.detached(); }
      return;
    }
    if (this.state !== 'detached' && this.state !== 'debounce' && this.state !== 'reset' && this.tick % FRAME === 0) p.startOfFrame();
    if (this.tick < this.wait) return;
    const later = ms => { this.wait = this.tick + ms * FRAME; };
    if (this.state === 'detached') {
      p.plug();
      this.state = 'debounce';
      later(100);                               // USB 2.0 7.1.7.3
    } else if (this.state === 'debounce') {
      p.reset();
      this.address = 0;
      this.packet0 = 64;
      this.toggles.clear();
      this.state = 'reset';
      later(10);                                // 7.1.7.5: 10 ms of reset, 10 ms of recovery
    } else if (this.state === 'reset') {
      p.resetDone();
      this.state = 'running';
      later(10);
      this.enumerate(later);
    } else if (this.state === 'running') {
      const first = new Map();                  // the oldest of each endpoint
      for (const u of this.urbs) if (!first.has(this.key(u))) first.set(this.key(u), u);
      for (const u of first.values()) this.move(u);
    }
  }

  enumerate(later) {
    this.own(0x80, 6, 0x0100, 8, d => {
      this.packet0 = d[7];
      this.own(0, 5, ADDRESS, 0, () => {
        this.address = ADDRESS;
        later(2);                               // 9.2.6.3
        this.own(0x80, 6, 0x0100, 18, all => {
          this.descriptor = all;
          this.own(0x80, 6, 0x0200, 9, h => this.own(0x80, 6, 0x0200, h.readUInt16LE(2), c => this.configuration(c)));
        });
      });
    });
  }

  configuration(c) {
    const list = [];
    let at = [0, 0];                            // the interface and its setting that the endpoints belong to
    this.sizes.clear();
    this.settings = [];
    for (let i = 0; i + 1 < c.length && c[i] >= 2 && i + c[i] <= c.length; i += c[i]) {
      if (c[i + 1] === 4 && c[i] >= 9) {
        at = [c[i + 2], c[i + 3]];
        if (!at[1]) list.push(c[i + 5], c[i + 6], c[i + 7], 0);
      }
      if (c[i + 1] === 5 && c[i] >= 7) {
        const size = c.readUInt16LE(i + 4) & 0x7ff;
        this.settings.push([...at, c[i + 2], size]);
        if (!this.sizes.has(c[i + 2])) this.sizes.set(c[i + 2], size);
        if ((c[i + 3] & 3) === 1) this.error(`endpoint ${c[i + 2] & 15} is isochronous: not simulated`);
      }
    }
    this.interfaces = Buffer.from(list);
    this.ready = true;
  }

  // a control request of this side's own; `then` gets its data, and an error ends the enumeration
  own(type, request, value, length, then) {
    const u = { until: this.tick + ANSWER * FRAME, packets: 0, in: !!(type & 0x80), ep: 0, flags: 0, length, interval: 0, data: Buffer.alloc(0), got: [], sent: 0, silent: 0, next: 0,
      stage: 'setup', setup: Buffer.from([type, request, value & 255, value >> 8, 0, 0, length & 255, length >> 8]) };
    u.then = status => {
      if (!status && u.got.length >= (u.in ? length : 0)) { then(Buffer.from(u.got)); return; }
      this.error(`the device failed request ${request} (${status}, ${u.got.length} of ${length} bytes)`);
      this.state = 'failed';
    };
    this.urbs.push(u);
  }

  key(u) { return u.ep && u.in ? u.ep | 0x80 : u.ep; }

  move(u) {
    if (u.until < this.tick) { this.end(u, TIMEDOUT); return; }
    if (u.packets) {                            // isochronous: every packet fails, and the whole ends when its time on the bus is over
      if (!u.over) u.over = this.tick + u.packets * FRAME;
      if (this.tick >= u.over) this.end(u, 0);
      return;
    }
    if (this.tick < u.next) return;
    u.next = this.tick + (u.interval > 0 ? u.interval * FRAME : 1);
    const p = this.port_, control = u.ep === 0, status = control && u.stage === 'status', key = this.key(u);
    const max = control ? this.packet0 : this.sizes.get(key);
    const data1 = control ? u.toggle || status : this.toggles.has(key);
    let r;
    if (control && u.stage === 'setup') {
      r = p.setup(this.address, u.setup);
      if (r === 'ack') { u.toggle = true; u.stage = u.length ? 'data' : 'status'; }
    } else if (status ? !u.in || !u.length : u.in) {
      const a = p.in(this.address, u.ep);
      r = a.is;
      if (r === 'ack') {
        if (status) { this.end(u, !a.data.length && a.data1 ? 0 : PROTOCOL); return; }
        u.silent = 0;
        if (a.data1 !== !!data1) return;        // a packet already seen: acknowledged and dropped
        this.flip(u, key);
        if (a.data.length > max || u.got.length + a.data.length > u.length) { this.end(u, OVERFLOW); return; }
        for (const x of a.data) u.got.push(x);
        if (a.data.length < max || u.got.length === u.length) {
          if (!control) { this.end(u, u.got.length < u.length && u.flags & SHORT_NOT_OK ? REMOTEIO : 0); return; }
          u.stage = 'status';
        } else if (!control) u.next = this.tick + 1;    // the rest of a transfer that has begun
      }
    } else {
      const chunk = status ? Buffer.alloc(0) : u.data.subarray(u.sent, u.sent + max);
      r = p.out(this.address, u.ep, chunk, !!data1);
      if (r === 'ack') {
        if (status) { this.end(u, 0); return; }
        this.flip(u, key);
        u.sent += chunk.length;
        if (u.sent === u.length && (control || chunk.length < max || !(u.flags & ZERO_PACKET))) {
          if (!control) { this.end(u, 0); return; }
          u.stage = 'status';
        }
      }
    }
    u.silent = r === 'none' ? u.silent + 1 : 0;
    if (r === 'stall') this.end(u, PIPE);
    else if (u.silent >= (control ? 24 : 3)) this.end(u, PROTOCOL);
  }

  flip(u, key) {
    if (!u.ep) u.toggle = !u.toggle;
    else if (!this.toggles.delete(key)) this.toggles.add(key);
  }

  end(u, status) {
    this.urbs = this.urbs.filter(x => x !== u);
    if (u.ep === 0 && status === 0) {           // what starts an endpoint's toggles over (9.1.1.5, 9.4.5)
      const [type, request, value, , index] = u.setup;
      if (type === 0 && request === 9) this.toggles.clear();
      else if (type === 1 && request === 11) {  // only this interface's endpoints
        for (const [face, setting, ep, size] of this.settings) {
          if (face !== index) continue;
          this.toggles.delete(ep);
          if (setting === value) this.sizes.set(ep, size);
        }
      }
      else if (type === 2 && request === 1 && value === 0) this.toggles.delete(index);
    }
    this.reply(u, DID_SUBMIT, status);
  }

  gone() {                                      // the client let go: the next one finds a freshly reset device
    this.urbs = this.urbs.filter(u => !u.from);
    if (this.state !== 'running') return;
    this.urbs = [];
    this.ready = false;
    this.state = 'debounce';
  }

  detached() {
    this.state = 'detached';
    this.ready = false;
    this.urbs = [];
    this.wait = 0;
    this.client?.destroy();                     // the client's kernel sees the device unplugged
  }
}
