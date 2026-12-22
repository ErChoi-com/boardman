// A stand-in for the RP2040's boot ROM, written for this project from the interface the Pico SDK's headers give
// (pico/bootrom_constants.h, pico/bootrom/sf_table.h; BSD-3-Clause). The chip's own ROM isn't used: its floating
// point library is licensed for use on an RP2040 device only.
// Each function is a BKPT and a BX LR in ROM; the BKPT runs the function here. Results: arithmetic and square root
// are the correctly rounded ones, denormals are 0 as in the ROM, NaN follows IEEE 754, sin, exp and so on are
// JavaScript's rounded to the format. The time a function takes is a round figure, not the ROM's own.
const SECTOR_S = 0.045, BLOCK_S = 0.15, PAGE_S = 0.0004;     // W25Q16JV's typical erase and program times, from memory
const FLOAT = 70, DOUBLE = 160, FLOAT_TRIG = 600, DOUBLE_TRIG = 2000;            // clocks

const view = new DataView(new ArrayBuffer(8));
const f32 = u => { view.setUint32(0, u); const x = view.getFloat32(0); return Math.abs(x) < 2 ** -126 ? x * 0 : x; };
const u32 = x => { const y = Math.fround(x); view.setFloat32(0, Math.abs(y) < 2 ** -126 ? y * 0 : y); return view.getUint32(0); };
const f64 = (lo, hi) => { view.setUint32(0, hi); view.setUint32(4, lo); const x = view.getFloat64(0); return Math.abs(x) < 2 ** -1022 ? x * 0 : x; };
const u64 = x => { view.setFloat64(0, Math.abs(x) < 2 ** -1022 ? x * 0 : x); return [view.getUint32(4), view.getUint32(0)]; };
const pair = b => [Number(b & 0xffffffffn), Number((b >> 32n) & 0xffffffffn)];

// a 64-bit integer over 2^n, rounded once to the format's `bits` of mantissa, ties to even
function scaled(b, n, bits) {
  let m = b < 0n ? -b : b, shift = m.toString(2).length - bits;
  if (shift > 0) {
    const s = BigInt(shift), rest = m & ((1n << s) - 1n), half = 1n << (s - 1n);
    m >>= s;
    if (rest > half || (rest === half && m & 1n)) m += 1n;
  } else shift = 0;
  return (b < 0n ? -1 : 1) * Number(m) * 2 ** (shift - n);
}

// towards minus infinity, kept inside the integer's range
function whole(x, n, bits, signed) {
  const lo = signed ? -(1n << BigInt(bits - 1)) : 0n, hi = (1n << BigInt(signed ? bits - 1 : bits)) - 1n;
  const y = Math.floor(x * 2 ** n);
  if (Number.isNaN(y)) return 0n;
  if (y === Infinity) return hi;
  if (y === -Infinity) return lo;
  const b = BigInt(y);
  return b < lo ? lo : b > hi ? hi : b;
}

// the 32 entries of the ROM's float table (dbl false) or double table (true), as functions of the registers
function table(dbl) {
  const size = dbl ? 2 : 1, bits = dbl ? 53 : 24;
  const get = (r, i) => (dbl ? f64(r[i * 2], r[i * 2 + 1]) : f32(r[i]));
  const put = x => (dbl ? u64(x) : [u32(x)]);
  const one = f => r => put(f(get(r, 0))), two = f => r => put(f(get(r, 0), get(r, 1)));
  const cmp = r => { const a = get(r, 0), b = get(r, 1); return [a < b ? -1 : a > b ? 1 : 0]; };
  const toInt = (wide, signed, fixed) => r => {
    const b = whole(get(r, 0), fixed ? r[size] | 0 : 0, wide, signed);
    return wide === 64 ? pair(b) : [Number(BigInt.asUintN(32, b))];
  };
  const from32 = (signed, fixed) => r => put(scaled(BigInt(signed ? r[0] | 0 : r[0]), fixed ? r[1] | 0 : 0, bits));
  const from64 = (signed, fixed) => r => {
    const b = (BigInt(r[1]) << 32n) | BigInt(r[0]);
    return put(scaled(signed ? BigInt.asIntN(64, b) : b, fixed ? r[2] | 0 : 0, bits));
  };
  const trig = f => { f.trig = true; return f; };
  return [
    two((a, b) => a + b), two((a, b) => a - b), two((a, b) => a * b), two((a, b) => a / b),
    cmp, null, one(x => (x < 0 ? -Infinity : Math.sqrt(x))),                    // null: compare into the flags, for assembly only
    toInt(32, true), toInt(32, true, true), toInt(32, false), toInt(32, false, true),
    from32(true), from32(true, true), from32(false), from32(false, true),
    trig(one(Math.cos)), trig(r => { const x = get(r, 0); return [...put(Math.sin(x)), ...put(Math.cos(x))]; }), trig(one(Math.tan)),
    trig(r => { const x = get(r, 0); return [...put(Math.sin(x)), ...put(Math.cos(x))]; }),
    trig(one(Math.exp)), trig(one(x => (x <= 0 ? -Infinity : Math.log(x)))),
    cmp, trig(two(Math.atan2)),
    from64(true), from64(true, true), from64(false), from64(false, true),
    toInt(64, true), toInt(64, true, true), toInt(64, false), toInt(64, false, true),
    dbl ? r => [u32(get(r, 0))] : r => u64(f32(r[0])),
  ];
}

const reverse = v => { let r = 0; for (let i = 0; i < 32; i++) r = (r << 1) | ((v >>> i) & 1); return r; };
const ones = v => { let n = 0; for (let x = v >>> 0; x; x &= x - 1) n++; return n; };

export class BootRom {
  // chip: {rp, note(text), wait(seconds), stop(text)}
  constructor(chip) {
    const { rp } = chip, flash = rp.flash;
    this.chip = chip;
    this.functions = new Map();
    const rom = new Uint8Array(rp.bootrom.buffer, rp.bootrom.byteOffset, rp.bootrom.byteLength), at = new DataView(rom.buffer, rom.byteOffset);
    for (let i = 0; i < rom.length; i += 2) at.setUint16(i, 0xbeff, true);
    let next = 0x200;
    const add = (name, run) => {                // {name, run(registers) -> [r0, r1, ..], clocks}
      const a = next;
      at.setUint16(a, 0xbe00, true); at.setUint16(a + 2, 0x4770, true);
      next += 4;
      this.functions.set(a, { name, run });
      return a | 1;
    };
    const nothing = () => [];
    const code = s => s.charCodeAt(0) | (s.charCodeAt(1) << 8);
    const copy = (r, clocks) => {
      const [to, from, n] = r;
      for (let i = 0; i < n; i++) rp.writeUint8(to + i, rp.readUint8(from + i));
      this.clocks = 20 + clocks * n;
      return [to];
    };
    const fill = (r, clocks) => {
      for (let i = 0; i < r[2]; i++) rp.writeUint8(r[0] + i, r[1] & 0xff);
      this.clocks = 20 + clocks * r[2];
      return [r[0]];
    };
    const functions = {
      P3: r => [ones(r[0])], R3: r => [reverse(r[0])], L3: r => [Math.clz32(r[0])], T3: r => [r[0] ? 31 - Math.clz32(r[0] & -r[0]) : 32],
      MS: r => fill(r, 0.5), S4: r => fill(r, 0.3), MC: r => copy(r, 1), C4: r => copy(r, 0.6),
      IF: nothing, EX: nothing, FC: nothing, CX: nothing, DT: nothing, DE: nothing,
      RE: ([addr, count, block]) => {
        flash.fill(0xff, addr, addr + count);
        for (let a = addr, end = addr + count; a < end;) {
          const big = block > 4096 && a % block === 0 && end - a >= block;
          chip.wait(big ? BLOCK_S * Math.max(1, block / 65536) : SECTOR_S);
          a += big ? block : 4096;
        }
        return [];
      },
      RP: ([addr, from, count]) => {            // programming only clears bits
        for (let i = 0; i < count; i++) flash[addr + i] &= rp.readUint8(from + i);
        chip.wait(PAGE_S * Math.ceil(count / 256));
        return [];
      },
      UB: () => { chip.stop('the firmware restarted into the USB boot loader: the chip waits there for a new program'); return []; },
      WV: () => { chip.stop('the firmware waits in the boot ROM for a start address, as the second core does'); return []; },
    };
    const entries = Object.entries(functions).map(([name, run]) => [code(name), add(name, run)]);
    const lookup = add('lookup', ([list, want]) => {
      for (let a = list; rp.readUint16(a); a += 4) if (rp.readUint16(a) === (want & 0xffff)) return [rp.readUint16(a + 2)];
      return [0];
    });
    const fault = add('fault', () => { chip.stop('the firmware ran into a fault or an interrupt with the vectors still in the boot ROM'); return []; });
    const place = bytes => { const a = next = (next + 7) & ~7; bytes(a); return a; };
    const floats = {};
    for (const [name, dbl] of [['SF', false], ['SD', true]]) {
      const list = table(dbl).map((f, i) => f && add(`${name}${i}`, r => {
        this.clocks = f.trig ? (dbl ? DOUBLE_TRIG : FLOAT_TRIG) : dbl ? DOUBLE : FLOAT;
        return f(r);
      }));
      floats[name] = place(a => {
        rom[a + 6] = list.length;               // the table's length, two bytes before it
        list.forEach((f, i) => at.setUint32(a + 8 + 4 * i, f ?? fault, true));
        next = a + 8 + 4 * list.length;
      }) + 8;
    }
    const text = place(a => { rom.set(Buffer.from('tracewright stand-in\0'), a); next = a + 20; });
    const list = rows => place(a => {
      rows.forEach(([c, p], i) => { at.setUint16(a + 4 * i, c, true); at.setUint16(a + 4 * i + 2, p, true); });
      at.setUint32(a + 4 * rows.length, 0, true);
      next = a + 4 * rows.length + 4;
    });
    const funcs = list(entries), data = list([['CR', text], ['GR', text], ['SF', floats.SF], ['SD', floats.SD]].map(([n, p]) => [code(n), p]));
    at.setUint32(0, 0x20042000, true);
    for (let i = 1; i < 48; i++) if (i < 4 || i > 6) at.setUint32(4 * i, fault, true);
    rom.set([0x4d, 0x75, 1, 3], 0x10);          // 'M', 'u', 1, version 3 (the last one made)
    at.setUint16(0x14, funcs, true); at.setUint16(0x16, data, true); at.setUint16(0x18, lookup, true);
  }

  // a BKPT at this address: true if it was one of the functions
  call(address, core) {
    const f = this.functions.get(address);
    if (!f) return false;
    this.clocks = 20;
    const out = f.run(Array.from(core.registers.slice(0, 4), v => v >>> 0));
    out.forEach((v, i) => { core.registers[i] = v; });
    this.chip.wait(this.clocks / this.chip.rp.clkSys);
    return true;
  }
}

// the boot ROM starts the second-stage loader only if the CRC in its last word is right
export function bootable(flash) {
  let crc = 0xffffffff;
  for (let i = 0; i < 252; i++) {
    crc ^= flash[i] << 24;
    for (let k = 0; k < 8; k++) crc = crc & 0x80000000 ? (crc << 1) ^ 0x04c11db7 : crc << 1;
  }
  return (crc >>> 0) === new DataView(flash.buffer, flash.byteOffset).getUint32(252, true);
}
