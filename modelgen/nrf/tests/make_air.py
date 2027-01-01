"""Writes radio_tx, radio_rx, radio_tifs, radio_coded, ccm and aar .expected.json: what each result word must be, what the partner sends and must hear.
Packets are built here from the Bluetooth specification (Core 6.2 Vol 6 Parts B and C) and the manual's framing rules, not from the C files.
Run: python3 -I make_air.py   (standard library only; --self-test checks the building blocks against the specification's printed samples)"""
import json, os, sys

H = bytes.fromhex
HERE = os.path.dirname(os.path.abspath(__file__))
PS = 'PS radio.html, '
ZEPHYR = 'Zephyr radio_nrf52840.h (measured on real chips)'

# ---------------------------------------------------------------- bits, CRC, whitening (octets: least significant bit first on the air)
def bits(data): return [b >> i & 1 for b in data for i in range(8)]
def octets(bs):
    assert len(bs) % 8 == 0
    return bytes(sum(bs[i + j] << j for j in range(8)) for i in range(0, len(bs), 8))
def crc(bs, n, poly, init):
    """n bits wide; bits in the order they go out; the result's most significant bit goes out first"""
    r, top, mask = init, n - 1, (1 << n) - 1
    for b in bs:
        fb = (r >> top & 1) ^ b
        r = r << 1 & mask
        if fb: r ^= (poly | 1) & mask
    return r
def whitening(iv, n):
    p = [1] + [iv >> (5 - i) & 1 for i in range(6)]
    out = []
    for _ in range(n):
        o = p[6]; out.append(o)
        p = [o] + p[:6]; p[4] ^= o
    return out
def rev(data): return octets([b >> (7 - i) & 1 for b in data for i in range(8)])
def frame(addr, body, white=None, crclen=3, poly=0x65B, init=0x555555, skip=True, badcrc=False):
    """octets on the air after the preamble, and the CRC as a number"""
    bs = bits(body)
    c = crc(bs if skip else bits(addr) + bs, 8 * crclen, poly, init) if crclen else 0
    if badcrc: c ^= badcrc
    bs = bs + [c >> (8 * crclen - 1 - i) & 1 for i in range(8 * crclen)]
    if white is not None: bs = [a ^ b for a, b in zip(bs, whitening(white, len(bs)))]
    return addr + octets(bs), c
ADV = H('d6be898e')
def le(aa): return aa.to_bytes(4, 'little')
def adv(body, ch=37, **k): return frame(ADV, body, white=ch, **k)[0]
def air_us(mode, raw):      # first bit of the preamble to the last bit
    return 8 * (1 + len(raw)) if mode in ('ble_1m', 'nrf_1m') else 4 * (2 + len(raw))

# ---------------------------------------------------------------- AES-128 (encrypt), CCM, ah
def _sbox():
    p = q = 1; s = [0] * 256
    while True:
        p = p ^ (p << 1 & 255) ^ (0x1B if p & 0x80 else 0)
        q ^= q << 1 & 255; q ^= q << 2 & 255; q ^= q << 4 & 255
        if q & 0x80: q ^= 0x09
        r = lambda v, n: (v << n | v >> (8 - n)) & 255
        s[p] = q ^ r(q, 1) ^ r(q, 2) ^ r(q, 3) ^ r(q, 4) ^ 0x63
        if p == 1: break
    s[0] = 0x63
    return s
SBOX = _sbox()
def aes(key, block):
    w = [list(key[i:i + 4]) for i in range(0, 16, 4)]; rc = 1
    for i in range(4, 44):
        t = list(w[i - 1])
        if i % 4 == 0:
            t = [SBOX[x] for x in t[1:] + t[:1]]; t[0] ^= rc; rc = rc << 1 ^ (0x11B if rc & 0x80 else 0)
        w.append([a ^ b for a, b in zip(w[i - 4], t)])
    k = [sum(w[4 * r:4 * r + 4], []) for r in range(11)]
    x2 = lambda a: (a << 1 ^ (0x11B if a & 0x80 else 0)) & 255
    s = [a ^ b for a, b in zip(block, k[0])]
    for r in range(1, 11):
        s = [SBOX[s[(i + 4 * (i % 4)) % 16]] for i in range(16)]
        if r < 10:
            m = []
            for c in range(0, 16, 4):
                a = s[c:c + 4]; t = a[0] ^ a[1] ^ a[2] ^ a[3]
                m += [a[i] ^ t ^ x2(a[i] ^ a[(i + 1) % 4]) for i in range(4)]
            s = m
        s = [a ^ b for a, b in zip(s, k[r])]
    return bytes(s)
def xor(a, b): return bytes(x ^ y for x, y in zip(a, b))
def ccm(key, iv, counter, to_peripheral, header, clear):
    """cipher text and MIC of a data packet: Vol 6 Part E 2"""
    nonce = (counter | to_peripheral << 39).to_bytes(5, 'little') + iv
    mac = aes(key, b'\x49' + nonce + len(clear).to_bytes(2, 'big'))
    mac = aes(key, xor(mac, b'\x00\x01' + bytes([header & 0xE3]) + bytes(13)))
    for i in range(0, len(clear), 16): mac = aes(key, xor(mac, clear[i:i + 16].ljust(16, b'\0')))
    a = lambda i: aes(key, b'\x01' + nonce + i.to_bytes(2, 'big'))
    ct = b''.join(xor(clear[i:i + 16], a(i // 16 + 1)) for i in range(0, len(clear), 16))
    return ct + xor(mac[:4], a(0))
def ah(irk, prand): return aes(irk, bytes(13) + prand)[-3:]
def fnv(data):
    h = 2166136261
    for b in data: h = (h ^ b) * 16777619 & 0xFFFFFFFF
    return h

KEY, IV = H('99ad1b5226a37e3e058e3b8e27c2c666'), H('24abdcbabebaafde')
DATA1, DATA2 = H('1700636465666768696a6b6c6d6e6f707131323334353637383930'), H('170037363534333231304142434445464748494a4b4c4d4e4f5051')
IRK = H('ec0234a357c8ad05341010a60a397d9b')

def self_test():
    n = 0
    def eq(a, b):
        nonlocal n; n += 1
        assert a == b, (n, a, b)
    eq(adv(H('4209a6a5a4a3a2c1010203'), 38)[4:], H('94cce285fd7d434e1aa7acefcfa5'))                                           # Part C 4.2.1
    eq(frame(le(0xAA08192B), H('16050102030405'), 16, init=0xC4C181)[0][4:], H('c69b5231dbbe9d4df419'))                       # 4.3.1
    eq(frame(le(0xAA173C42), H('3b088501dbffffff012143'), 29, init=0xCD3F6C)[0][4:], H('4e3994494d88071c47c8e8e97cc7'))       # 4.3.2
    eq(frame(ADV, H('0003424c45'))[0][-3:], H('290ace'))                                                                      # 2.1
    eq(aes(bytes(range(16)), H('00112233445566778899aabbccddeeff')), H('69c4e0d86a7b0430d8cdb78070b4c55a'))                   # FIPS-197
    eq(ccm(KEY, IV, 0, 1, 0x0f, b'\x06'), H('9fcda7f448'))                                                                    # Part C 1
    eq(ccm(KEY, IV, 0, 0, 0x07, b'\x06'), H('a34c13a415'))
    eq(ccm(KEY, IV, 1, 1, 0x0e, DATA1), H('7a70d66415226df26b17839a060405596bd6564f796b5b9ce6ff32f75a6d33'))
    eq(ccm(KEY, IV, 1, 0, 0x06, DATA2), H('f38881e7bd94c9c369b9a66846dd4786aa8c39ce540d0dae3adcdf89b96088'))
    eq(ah(IRK, H('708194')), H('0dfbaa'))                                                                                     # Vol 3 Part H D.7
    eq(crc(bits(rev(b'123456789')), 16, 0x1021, 0xFFFF), 0x29B1)                                                              # CRC-16/CCITT-FALSE check value
    eq(crc(bits(rev(b'123456789')), 8, 0x07, 0), 0xF4)                                                                        # CRC-8 check value
    print('self-test:', n, 'checks passed')

# ---------------------------------------------------------------- one test's file
def rng(lo, hi): return {'min': lo, 'max': hi}
def ticks(lo, hi): return rng(round(lo * 16), round(hi * 16))
class Test:
    def __init__(self, name, about):
        self.name, self.about, self.results, self.send, self.heard = name, about, {}, [], []
    def w(self, name, expect, source):
        assert name not in self.results, name
        self.results[name] = {'expect': expect, 'source': source}
    def unknown(self, name, why): self.w(name, 'not known', why)
    def hear(self, mhz, mode, raw, source, **k):
        e = {'mhz': mhz, 'mode': mode, 'bytes': raw.hex()}; e.update(k); e['source'] = source
        self.heard.append(e); return len(self.heard) - 1
    def say(self, mhz, mode, raw, heard, us, **k):
        e = {'after': {'heard': heard, 'us': us}, 'mhz': mhz, 'mode': mode, 'bytes': raw.hex()}; e.update(k)
        self.send.append(e); return len(self.send) - 1
    def marker(self, number): return self.hear(2402, 'ble_1m', adv(bytes([2, 1, number])), 'marker of ours: case %d' % number)
    def write(self):
        d = {'chip': 'nRF52840', 'manual': 'nRF52840 PS v1.11 (docs.nordicsemi.com/r/bundle/ps_nrf52840), pages radio, ccm, aar, ppi', 'about': self.about, 'results': self.results}
        if self.heard: d['send'], d['heard'], d['heard_nothing_else'] = self.send, self.heard, True
        def row(x): return json.dumps(x, ensure_ascii=False)
        out = ['{']
        keys = list(d)
        for k in keys:
            end = '' if k == keys[-1] else ','
            v = d[k]
            if isinstance(v, dict): out += [' "%s": {' % k] + ['  "%s": %s%s' % (a, row(b), ',' if a != list(v)[-1] else '') for a, b in v.items()] + [' }' + end]
            elif isinstance(v, list) and v: out += [' "%s": [' % k] + ['  %s%s' % (row(b), ',' if i < len(v) - 1 else '') for i, b in enumerate(v)] + [' ]' + end]
            else: out.append(' "%s": %s%s' % (k, row(v), end))
        out.append('}')
        with open(os.path.join(HERE, self.name + '.expected.json'), 'w') as f: f.write('\n'.join(out) + '\n')
        json.loads('\n'.join(out))
        nk = sum(r['expect'] == 'not known' for r in self.results.values())
        print('%-12s %3d words (%d not known), %2d sent, %2d heard' % (self.name, len(self.results), nk, len(self.send), len(self.heard)))
def pdu(ident, n): return bytes([2, n]) + bytes(ident + i & 255 for i in range(n))

FAST = ticks(39, 42), PS + 'timing table: TXEN to READY 40 us in fast ramp-up; ' + ZEPHYR + ' 40.1'
SLOW = ticks(129, 142), PS + 'timing table: 140 us in default ramp-up (stated for a 150 us TIFS); ' + ZEPHYR + ' 129.5 without hardware TIFS. Either passes.'
SAMPLE = 'Core 6.2 Vol 6 Part C '
RXLATE = ' The manual gives no delay between the air and the event; ' + ZEPHYR + ' has 9.4 us at 1M and 5.0 us at 2M. This range allows 0 to 12 (1M) or 8 us (2M).'

def radio_tx():
    t = Test('radio_tx', 'Transmit side. Times in ticks of 1/16 us.')
    h1 = lambda raw, src, mhz=2402, mode='ble_1m', **k: t.hear(mhz, mode, raw, src, **k)
    rst = PS + 'register tables, reset values'
    t.w('RST_FREQUENCY', 2, rst); t.w('RST_RAMP', 0, rst + ' (MODECNF0.RU only: erratum 248 makes DTX read wrong)'); t.w('RST_DATAWHITEIV', 0x40, rst); t.w('RST_STATE', 0, rst); t.w('RST_POWER', 1, rst)
    t.w('RST_ZEROS', 0, rst + ' (PCNF0/1, CRCCNF, CRCPOLY, CRCINIT, TIFS, TXADDRESS, RXADDRESSES, BCC, DACNF, MODE, SHORTS, INTENSET, BASE0, PREFIX1)')
    t.w('TASK_ZERO_STATE', 0, 'PS peripheral_interface.html: a task starts when 1 is written; 0 does nothing')
    # four timed packets and the S1 sample
    a1 = H('4209a6a5a4a3a2c1010203'); d1 = H('16050102030405'); aux = H('07104a49aeadacabaaa9bcead60507090b0d')
    h1(adv(a1, 38), SAMPLE + '4.2.1 ADV_NONCONN_IND, printed', 2426)
    h1(frame(le(0xAA08192B), d1, 16, init=0xC4C181)[0], SAMPLE + '4.3.1 data packet, printed', 2438)
    h1(adv(aux, 7), SAMPLE + '4.2.2 AUX_ADV_IND with the CRC of the PDU as printed (the printed CRC belongs to another PDU: b11-vectors.md, erratum)', 2418, 'ble_2m')
    h1(frame(le(0xAA08192B), d1, 16, init=0xC4C181)[0], SAMPLE + '4.3.1, sent at 2M', 2438, 'ble_2m')
    h1(frame(le(0xAA173C42), H('3b088501dbffffff012143'), 29, init=0xCD3F6C)[0], SAMPLE + '4.3.2, its third header octet sent as an S1 of 8 bits', 2464)
    for name, ready, n, us in (('T1', FAST, 11, 8), ('T2', SLOW, 7, 8), ('T3', FAST, 18, 4), ('T4', SLOW, 7, 4)):
        t.w(name + '_READY', *ready)
        pre = 40 if us == 8 else 24
        t.w(name + '_ADDRESS', ticks(pre - 1, pre + 3), 'preamble and access address take %d us from START; ' % pre + ZEPHYR + ' adds up to 1.4 us')
        t.w(name + '_PAYLOAD', ticks(n * us - 1, n * us + 1), '%d octets of header and payload, %d us each' % (n, us))
        t.w(name + '_END', ticks(3 * us - 1, 3 * us + 1), 'CRC of 3 octets, %d us each' % us)
        t.w(name + '_DISABLED', ticks(5, 7) if us == 8 else ticks(3, 5), PS + 'timing table: DISABLE to DISABLED after TX, %d us' % (6 if us == 8 else 4))
    t.w('T1_TXREADY', 1, PS + 'EVENTS_TXREADY: ramped up, TX path'); t.w('T1_RXREADY', 0, PS + 'EVENTS_RXREADY belongs to the RX path')
    t.w('T1_CRCOK', 0, PS + 'CRCOK and CRCERROR are about a received packet')
    t.unknown('T1_PHYEND', 'The manual says PHYEND comes in the Coded and 802.15.4 modes; whether a real chip also sets it at 1M is not said')
    # states
    s = PS + 'state table and register STATE'
    t.w('ST_RAMP', 9, s + ' (TXRU)'); t.w('ST_IDLE', 10, s + ' (TXIDLE)'); t.w('ST_IDLE_ADDRESS', 0, PS + 'nothing is sent before START')
    t.w('ST_SENDING', 11, s + ' (TX)'); t.w('ST_AFTER_END', 10, PS + 'several packets may be sent without a new ramp-up, and START works from TXIDLE only, so END leads back to TXIDLE (inferred: the state diagram is a picture and was not read)')
    t.w('ST_NOT_DISABLED', 0, 'no END to DISABLE shortcut'); t.w('ST_SECOND_READY', 0, 'no second ramp-up'); t.w('ST_SECOND_ADDRESS', 1, 'the second packet went out')
    t.w('ST_DISABLING', 12, s + ' (TXDISABLE, 6 us long)'); t.w('ST_OFF', 0, s); t.w('ST_IDLE_TO_OFF', 0, PS + 'DISABLE works from TXIDLE too')
    h1(adv(pdu(0x10, 30)), 'START by hand'); h1(adv(pdu(0x11, 30)), 'START again from TXIDLE')
    # shortcuts
    h1(adv(pdu(0x20, 6)), 'TXREADY to START')
    t.w('SH_TXREADY_START', 1, PS + 'SHORTS bit 18'); t.w('SH_NONE_DISABLED', 0, 'no END to DISABLE shortcut')
    h1(adv(pdu(0x21, 30)), 'END to START, first'); h1(adv(pdu(0x22, 30)), 'END to START, second, from the PACKETPTR written after the first START. The gap is not in the manual')
    t.w('SH_END_START_READY', 0, PS + 'SHORTS bit 5: START without a new ramp-up')
    k = h1(adv(pdu(0x23, 6)), 'DISABLED to TXEN, first')
    h1(adv(pdu(0x23, 6)), 'DISABLED to TXEN: 6 us to switch off, 40 us to ramp up; in fast ramp-up TIFS is not kept (' + PS + 'MODECNF0.RU)', after={'heard': k, 'us': rng(45, 50)})
    t.w('SH_DISABLED_TXEN', FAST[0], PS + 'SHORTS bit 2, then 40 us of fast ramp-up')
    h1(adv(pdu(0x24, 10)), 'bit counter'); h1(adv(pdu(0x25, 10)), 'bit counter not started')
    t.w('SH_BCMATCH', ticks(15, 17), PS + 'Bit counter: counts bits sent or received, from the one after ADDRESS; 16 bits'); t.w('SH_BCMATCH_OFF', 0, 'counter never started')
    # formats
    t.w('IV_BIT6', 0x65, PS + 'DATAWHITEIV: bit 6 always reads 1')
    h1(adv(pdu(0, 0)), 'LENGTH 0')
    t.w('LEN0_ADDRESS_END', ticks(39, 41), '2 octets of header and 3 of CRC'); t.w('LEN0_PAYLOAD', 1, PS + 'event sequence: PAYLOAD comes in an empty packet too')
    h1(adv(bytes([2, 10]) + pdu(0x30, 4)[2:]), PS + 'MAXLEN 4: payload cut, LENGTH unchanged, CRC as if the packet were 4 long')
    h1(adv(bytes([2, 2]) + pdu(0x31, 5)[2:]), PS + 'STATLEN 3 is added to LENGTH 2')
    h1(adv(pdu(0x32, 6)[2:]), PS + 'S0LEN, LFLEN, S1LEN 0: fields absent; 6 octets by STATLEN')
    h1(adv(pdu(0x33, 4)), PS + 'S1INCL: S1 in RAM only')
    h1(adv(bytes([2, 5 | 2 << 6]) + pdu(0x34, 5)[2:]), PS + 'LFLEN 6, S1LEN 2: one octet on the air, two in RAM')
    h1(adv(rev(pdu(0x35, 5))), PS + 'ENDIAN big: S0, LENGTH and payload most significant bit first; address and CRC as ever')
    h1(frame(ADV, pdu(0x36, 5))[0], 'WHITEEN 0')
    h1(frame(ADV, pdu(0x37, 5), crclen=0)[0], 'CRCCNF LEN 0: no CRC')
    h1(frame(ADV, pdu(0x38, 5), crclen=1, poly=0x8D, init=0xFF)[0], 'CRC of 8 bits, the manual\'s example polynomial')
    h1(frame(ADV, pdu(0x39, 5), crclen=2, poly=0x1021, init=0xFFFF)[0], 'CRC of 16 bits')
    h1(frame(ADV, pdu(0x3A, 5), crclen=2, poly=0x1021, init=0xFFFF, skip=False)[0], 'CRC of 16 bits over the address too (SKIPADDR 0)')
    h1(frame(ADV, pdu(0x3B, 5), skip=False)[0], 'CRC of 24 bits over the address too')
    h1(frame(H('1122334466'), pdu(0x3C, 5))[0], PS + 'Address configuration: BALEN 4, base then prefix, least significant octet first')
    h1(frame(H('334466'), pdu(0x3D, 5))[0], PS + 'BALEN 2: the base\'s two low octets are dropped')
    n = lambda i: frame(H('1122334466'), pdu(i, 5), crclen=2, poly=0x1021, init=0xFFFF, skip=False)[0]
    h1(n(0x3E), 'MODE Nrf_1Mbit', 2402, 'nrf_1m'); h1(n(0x3F), 'MODE Nrf_2Mbit', 2402, 'nrf_2m')
    f = PS + 'FREQUENCY: 2400 + value, or 2360 + value with MAP'
    h1(adv(pdu(0x40, 3)), f, 2400); h1(adv(pdu(0x41, 3)), f, 2500); h1(adv(pdu(0x42, 3)), f, 2370)
    for i in range(8):
        h1(frame((H('a1a2a3') if i == 0 else H('b1b2b3')) + bytes([0xC0 + i]), pdu(0x50 + i, 3), 37)[0], PS + 'logical address table, TXADDRESS %d' % i)
    # cut off
    h1(adv(pdu(0x60, 100)), PS + 'DISABLE in the middle of a packet, 200 us after ADDRESS; up to 6 us more may still go out', sent_bits=rng(225, 242))
    t.w('CUT_DISABLED', ticks(204.5, 207.5), 'DISABLE by TIMER0 200 us after ADDRESS, DISABLED 6 us later (' + PS + 'timing table)')
    t.w('CUT_END', 0, PS + 'END: packet sent. This one was not'); t.w('CUT_PAYLOAD', 0, 'same, PAYLOAD'); t.w('CUT_STATE', 0, s)
    t.w('RAMP_CUT_DISABLED', 1, PS + 'DISABLE during ramp-up ends in DISABLED'); t.w('RAMP_CUT_READY', 0, 'the ramp-up was broken off'); t.w('RAMP_CUT_STATE', 0, s)
    # interrupts
    tx = 1 | 2 | 4 | 8 | 16 | 1 << 21
    i = 'PS peripheral_interface.html: INTENSET/INTENCLR set and clear bits of one mask, 0 does nothing, both read it'
    t.w('INT_SET', tx, i); t.w('INT_CLR', tx & ~2, i); t.w('INT_ZERO', tx & ~2, i)
    t.w('INT_LINE', tx, 'line = event AND mask, one bit at a time: READY ADDRESS PAYLOAD END DISABLED TXREADY after a sent packet, and not DEVMATCH DEVMISS RSSIEND BCMATCH CRCOK CRCERROR RXREADY')
    h1(adv(pdu(0x70, 3)), 'interrupt bits'); h1(adv(pdu(0x71, 3)), 'mask empty'); h1(adv(pdu(0x72, 3)), 'END interrupt')
    t.w('INT_MASKED', 0, 'events with an empty mask call no handler'); t.w('INT_CALLS', 1, 'one END, one call')
    p = PS + 'POWER: off and on again puts the block and its registers back to their reset state'
    t.w('PWR_FREQUENCY', 2, p); t.w('PWR_RAMP', 0, p + '; it was 1 (MODECNF0.RU)'); t.w('PWR_DATAWHITEIV', 0x40, p); t.w('PWR_ZEROS', 0, p); t.w('PWR_END', 1, 'and it sends again once set up')
    h1(adv(a1, 38), 'after POWER 0 and 1, set up again', 2426)
    t.write()

def radio_rx():
    t = Test('radio_rx', 'Receive side. A marker of ours opens every case; the partner answers it after a fixed time. Times in ticks of 1/16 us.')
    num = iter(range(256))
    m = lambda: t.marker(next(num))
    say = lambda raw, heard, us=1000, mhz=2402, mode='ble_1m', **k: t.say(mhz, mode, raw, heard, us, **k)
    def at(us, mode='ble_1m'): a = us + (40 if mode == 'ble_1m' else 24); return ticks(a - 1, a + (12 if mode == 'ble_1m' else 8))
    a1 = H('4209a6a5a4a3a2c1010203')
    # good packets
    raw, c = frame(ADV, a1, 38)
    say(raw, m(), mhz=2426, dbm=-57)
    t.w('G_ADDRESS_AT', at(1000), 'packet begins 1000 us after the marker, its access address ends 40 us later.' + RXLATE)
    t.w('G_PAYLOAD', ticks(87, 89), '11 octets'); t.w('G_END', ticks(23, 25), 'CRC, 3 octets')
    t.w('G_DISABLED', ticks(0, 1), PS + 'timing table: DISABLE to DISABLED in RX 0 us, jitter 0.25 us')
    t.w('G_CRCSTATUS', 1, PS + 'CRC'); t.w('G_CRCOK', 1, PS + 'CRC'); t.w('G_CRCERROR', 0, PS + 'CRC'); t.w('G_RXMATCH', 0, PS + 'RXMATCH')
    t.w('G_RXCRC', c, SAMPLE + '4.2.1; ' + PS + 'RXCRC: CRC of the last packet, most significant bit first on the air')
    t.w('G_RAM', fnv(a1), SAMPLE + '4.2.1, PDU'); t.w('G_GUARD', 0xA5A5A5A5, PS + 'the CRC is not written to RAM, it is read from RXCRC')
    t.w('G_PDUSTAT', 0, PS + 'PDUSTAT: payload not above MAXLEN'); t.w('G_RXREADY', 1, PS + 'EVENTS_RXREADY'); t.w('G_TXREADY', 0, PS + 'EVENTS_TXREADY belongs to TX')
    t.w('G_RSSIEND', 1, PS + 'SHORTS bit 4'); t.w('G_RSSI', rng(55, 59), PS + 'RSSISAMPLE is minus the level in dBm, +-2 dB between -90 and -20')
    t.w('G_RSSI_TIME', rng(1, 16), PS + 'timing table: one sample takes 0.25 us; no tolerance given, 1 us allowed')
    t.unknown('G_PHYEND', 'as in radio_tx: the manual names PHYEND for the Coded and 802.15.4 modes only')
    t.w('G_INT_LINE', 0x1F | 1 << 7 | 1 << 10 | 1 << 12 | 1 << 22, 'line = event AND mask: READY ADDRESS PAYLOAD END DISABLED RSSIEND BCMATCH CRCOK RXREADY, and not CRCERROR or TXREADY')
    d1 = H('16050102030405'); raw, c = frame(le(0xAA08192B), d1, 16, init=0xC4C181)
    say(raw, m(), mhz=2438, mode='ble_2m')
    t.w('D2M_ADDRESS_AT', at(1000, 'ble_2m'), 'preamble and address 24 us at 2M.' + RXLATE); t.w('D2M_PAYLOAD', ticks(27, 29), '7 octets at 4 us'); t.w('D2M_END', ticks(11, 13), '3 octets at 4 us')
    t.w('D2M_CRCSTATUS', 1, SAMPLE + '4.3.1 at 2M'); t.w('D2M_RXCRC', c, SAMPLE + '4.3.1'); t.w('D2M_RAM', fnv(d1), SAMPLE + '4.3.1')
    # wrong ones
    bad = bytearray(raw := adv(a1, 38)); bad[4 + 9] ^= 0x10
    say(bytes(bad), m(), mhz=2426); ram = bytearray(a1); ram[9] ^= 0x10
    t.w('BADCRC_STATUS', 0, PS + 'CRCSTATUS'); t.w('BADCRC_OK', 0, PS + 'CRC'); t.w('BADCRC_ERROR', 1, PS + 'CRC'); t.w('BADCRC_END', 1, PS + 'END comes all the same')
    t.w('BADCRC_RXCRC', frame(ADV, a1, 38)[1], PS + 'RXCRC shows the received CRC whether or not it fits'); t.w('BADCRC_RAM', fnv(ram), 'the payload as it came')
    t.w('BADCRC_INT_LINE', 1 << 13, 'CRCERROR, not CRCOK')
    good = lambda i: adv(pdu(i, 6))
    none = 'no ADDRESS and no END 3 ms after the marker; the good packet at 4000 us shows the receiver works'
    k = m(); say(frame(H('d6be898f'), pdu(0x10, 6), 37)[0], k); say(good(0x11), k, 4000)
    t.w('WRONG_AA_ID', 0x11, 'only the packet with our access address'); t.w('WRONG_AA_EARLY', 0, none); t.w('WRONG_AA_STATE', 3, PS + 'STATE: still RX')
    k = m(); say(good(0x12), k, mhz=2404); say(good(0x13), k, 4000)
    t.w('WRONG_CHANNEL_ID', 0x13, 'only the packet on 2402 MHz'); t.w('WRONG_CHANNEL_EARLY', 0, none)
    k = m(); say(good(0x14), k, mode='ble_2m'); say(good(0x15), k, 4000)
    t.w('WRONG_MODE_1M_ID', 0x15, 'only the packet sent at 1M'); t.w('WRONG_MODE_1M_EARLY', 0, none)
    k = m(); say(good(0x16), k); say(good(0x17), k, 4000, mode='ble_2m')
    t.w('WRONG_MODE_2M_ID', 0x17, 'only the packet sent at 2M'); t.w('WRONG_MODE_2M_EARLY', 0, none)
    # whitened from another channel's start; pick one where the garbled LENGTH stays inside the packet, so that every bit is known
    body = pdu(0x18, 30)
    for ch in range(37):
        raw = adv(body, ch); seen = octets([a ^ b for a, b in zip(bits(raw[4:]), whitening(37, 8 * len(raw[4:])))])
        if 4 <= seen[1] <= 25: break
    n = seen[1]
    assert seen[2 + n:5 + n] != octets([crc(bits(seen[:2 + n]), 24, 0x65B, 0x555555) >> (23 - i) & 1 for i in range(24)])
    say(raw, m())
    w = 'whitened with start %d, read with 37: the address is not whitened, so it fits; header, payload and CRC come out garbled' % ch
    t.w('WHITE_ADDRESS', 1, w); t.w('WHITE_STATUS', 0, w); t.w('WHITE_ERROR', 1, w); t.w('WHITE_RAM', fnv(seen[:2 + n]), w + '; LENGTH reads %d' % n)
    t.w('WHITE_END', ticks((5 + n) * 8 - 1, (5 + n) * 8 + 1), 'END after the garbled LENGTH\'s %d octets' % n)
    # ready or not
    k = m(); say(adv(pdu(0x19, 100)), k, 2012); say(good(0x1A), k, 3500)
    t.w('BEFORE_READY_ID', 0x1A, 'the first packet began at 2012 us, its address at 2020; the receiver was ready at about 2041 and missed most of it'); t.w('BEFORE_READY_AT', at(3500), 'the second packet\'s address.' + RXLATE)
    say(good(0x1B), m(), 2050)
    t.w('AFTER_READY_ID', 0x1B, 'RXEN at 2000 us, READY by 2042 us, packet at 2050 us'); t.w('AFTER_READY_STATUS', 1, 'same')
    # MAXLEN
    body = pdu(0x20, 20); say(adv(body), m())
    c20 = crc(bits(body[:12]), 24, 0x65B, 0x555555); last = bits(body[12:15]); got = sum(b << (23 - i) for i, b in enumerate(last))
    x = PS + 'MAXLEN: payload cut at 10, LENGTH kept, CRC as if the packet were 10 long'
    t.w('MAXLEN_STATUS', 0, x + ' (the three octets that follow are not its CRC)'); t.w('MAXLEN_PDUSTAT', 1, PS + 'PDUSTAT: payload above MAXLEN'); t.w('MAXLEN_LENGTH', 20, x)
    t.w('MAXLEN_RAM', fnv(body[:12]), x); t.w('MAXLEN_GUARD', 0xA5A5A5A5, x); t.w('MAXLEN_RXCRC', got, x + ': payload octets 10 to 12 stand where the CRC is looked for')
    t.w('MAXLEN_TIME', ticks(119, 121), x + ': 2 + 10 + 3 octets')
    crafted = bytearray(body); crafted[12:15] = octets([c20 >> (23 - i) & 1 for i in range(24)])
    say(adv(bytes(crafted)), m()); t.w('MAXLEN_MATCH_STATUS', 1, x + '; here payload octets 10 to 12 are that CRC')
    # logical addresses
    def logical(i): return (H('a1a2a3') if i == 0 else H('b1b2b3')) + bytes([0xC0 + i])
    for i in range(8): say(frame(logical(i), pdu(0x50 + i, 3), 37)[0], m())
    t.w('LOGICAL_RXMATCH', 0x76543210, PS + 'logical address table and RXMATCH, one digit per address'); t.w('LOGICAL_IDS', 0x76543210, 'each packet was the one sent')
    k = m(); say(frame(logical(5), pdu(0x95, 3), 37)[0], k); say(frame(logical(6), pdu(0x96, 3), 37)[0], k, 2000)
    t.w('LOGICAL_OFF_ID', 0x96, PS + 'RXADDRESSES: only enabled addresses are listened for'); t.w('LOGICAL_OFF_RXMATCH', 6, PS + 'RXMATCH')
    # RSSI, bit counter
    say(adv(pdu(0x21, 60)), m(), dbm=-83)
    t.w('RSSI_TASK', rng(81, 85), PS + 'RSSI, +-2 dB'); t.w('RSSI_TASK_END', 0, 'taken while the packet was still coming in')
    long = bytes([0x40, 30]) + H('a6a5a4a3a2c1') + bytes(range(0x61, 0x61 + 24))
    say(adv(long), m()); say(adv(long), m())
    b = PS + 'Bit counter: starts after ADDRESS, counts from S0 on; '
    t.w('BC_FIRST', ticks(63, 65), b + '64 bits at 1M'); t.w('BC_RAM', fnv(long[:8]), 'header and sender\'s address in RAM; link layers start the AAR at this moment')
    t.w('BC_SECOND', ticks(127, 129), b + 'BCC may be raised within the packet'); t.w('BC_STOPPED', 0, PS + 'BCSTOP stops and resets the counter'); t.w('BC_STOPPED_STATUS', 1, 'the packet itself is not disturbed')
    # device match
    for _ in range(4): say(adv(a1, 38), m(), mhz=2426)
    d = PS + 'Device address match: first 48 payload bits against DAB/DAP, S0 bit 6 against TXADD; '
    t.w('DEV_HIT', 1, d + 'DEVMATCH'); t.w('DEV_INDEX', 3, PS + 'DAI'); t.w('DEV_TXADD', 2, d + 'TXADD differs: DEVMISS'); t.w('DEV_OTHER', 2, d + 'one address bit differs: DEVMISS')
    t.w('DEV_NOT_ENABLED', 2, d + 'the fitting entry is not enabled: DEVMISS'); t.w('DEV_HIT_INT_LINE', 1 << 5, 'DEVMATCH only'); t.w('DEV_MISS_INT_LINE', 1 << 6, 'DEVMISS only')
    # STOP, DISABLE
    k = m(); say(good(0x22), k); say(good(0x23), k, 4000)
    t.unknown('STOP_STATE', 'the manual does not spell out the state after STOP')
    t.w('STOP_ADDRESS', 0, 'stopped before the packet came'); t.w('STOP_DISABLED', 0, 'STOP does not switch the radio off')
    t.w('STOP_AGAIN_ID', 0x23, 'START after STOP listens again'); t.w('STOP_AGAIN_READY', 0, 'without a new ramp-up')
    say(good(0x24), m())
    t.w('OFF_TIME', rng(0, 32), PS + 'timing table: DISABLE to DISABLED in RX 0 us (1 us for the CPU\'s two writes, 1 us spare)'); t.w('OFF_STATE', 0, PS + 'STATE')
    t.w('OFF_END', 0, 'a packet sent to a radio that is off'); t.w('OFF_ADDRESS', 0, 'same'); t.w('OFF_RAMP_DISABLED', 1, PS + 'DISABLE during ramp-up ends in DISABLED'); t.w('OFF_RAMP_STATE', 0, 'off, and READY never came')
    # chained
    k = m(); a, b2 = pdu(0x25, 10), pdu(0x35, 10); say(adv(a), k); say(adv(b2), k, 1000 + air_us('ble_1m', adv(a)) + 300)
    t.w('ES_FIRST', fnv(a), PS + 'SHORTS bit 5; PACKETPTR is double-buffered'); t.w('ES_SECOND', fnv(b2), 'same, second buffer'); t.w('ES_READY', 0, 'no ramp-up between them'); t.w('ES_STATE', 3, 'listening again')
    k = m(); say(good(0x26), k); say(good(0x27), k, 4000)
    s = PS + 'state table and register STATE'
    t.w('ST_RAMP', 1, s + ' (RXRU)'); t.w('ST_IDLE', 2, s + ' (RXIDLE)'); t.w('ST_LISTEN', 3, s + ' (RX)'); t.w('ST_AFTER_END', 2, PS + 'as for TX: END leads back to RXIDLE, from where START works (inferred: the state diagram is a picture and was not read)'); t.w('ST_IDLE_ADDRESS', 0, 'no START, no reception')
    say(good(0x28), m()); t.w('RXREADY_START_ID', 0x28, PS + 'SHORTS bit 19')
    # layouts
    say(adv(pdu(0x29, 5)), m()); p = pdu(0x29, 5)
    t.w('S1INCL_RAM', fnv(p[:2] + b'\0' + p[2:]), PS + 'S1INCL (the spare octet itself is not compared)'); t.w('S1INCL_STATUS', 1, 'same packet, good CRC')
    p = pdu(0x2A, 5); say(adv(bytes([2, 5 | 2 << 6]) + p[2:]), m())
    t.w('S1_RAM', fnv(b'\x02\x05\x02' + p[2:]), PS + 'LFLEN 6, S1LEN 2: each field takes its own octet in RAM'); t.w('S1_STATUS', 1, 'same packet, good CRC')
    say(adv(b'\x02\x00'), m()); t.w('LEN0_PAYLOAD', 1, PS + 'PAYLOAD comes in an empty packet too'); t.w('LEN0_TIME', ticks(39, 41), '5 octets'); t.w('LEN0_STATUS', 1, 'good CRC')
    p = pdu(0x2B, 5); raw, c = frame(ADV, rev(p), crclen=2, poly=0x1021, init=0xFFFF, skip=False); say(raw, m())
    t.w('BIG_RAM', fnv(p), PS + 'ENDIAN big'); t.w('BIG_STATUS', 1, 'CRC of 16 bits over the address too (erratum 245 concerns whitening with this, so whitening is off)'); t.w('BIG_RXCRC', c, PS + 'RXCRC')
    p = pdu(0x2C, 255); say(adv(p), m())
    t.w('LONG_STATUS', 1, '255 octets of payload: 257 in RAM, the limit is 258'); t.w('LONG_RAM', fnv(p), 'same'); t.w('LONG_TIME', ticks(2079, 2081), '260 octets')
    t.write()

def radio_tifs():
    t = Test('radio_tifs', 'The gap between two packets on the air, both ways. Gap: last bit of one packet to the first preamble bit of the next, 150 us +-2 (Core 6.2 Vol 6 Part B 4.2).')
    TIFS = PS + 'Interframe spacing: kept by the radio with END to DISABLE, DISABLED to TXEN/RXEN and default ramp-up'
    SOFT = 'Core 6.2 Vol 6 Part B 4.2, +-2 us. TXEN timed as a link layer does, with the delays of ' + ZEPHYR + ': a model whose END event comes without the receive delay misses this'
    ours = lambda i, mode='ble_1m', **k: t.hear(2402, mode, adv(pdu(i, 4)), **k)
    def exchange(first, theirs, gaps, mode, gap, src):
        k = ours(first, mode, source='first of an exchange')
        for i, us in enumerate(gaps):
            s = t.say(2402, mode, adv(pdu(theirs + i, 4)), k, us)
            k = ours(first + 1 + i, mode, after={'sent': s, 'us': gap}, source=src)
        return sum(1 << i for i in range(len(gaps))), sum((theirs + i) << 8 * i for i in range(len(gaps)))
    ok = 'every packet of the partner was taken, sent 150, 148 and 152 us after ours'
    st, ids = exchange(0x10, 0xA0, (150, 148, 152), 'ble_1m', rng(148, 152), TIFS); t.w('HW_1M_STATUS', st, TIFS + '; ' + ok); t.w('HW_1M_IDS', ids, 'their numbers')
    st, ids = exchange(0x20, 0xA4, (150, 148, 152), 'ble_2m', rng(148, 152), TIFS); t.w('HW_2M_STATUS', st, TIFS + '; ' + ok); t.w('HW_2M_IDS', ids, 'their numbers')
    st, _ = exchange(0x30, 0xA8, (200,), 'ble_1m', rng(198, 202), TIFS + ', here 200 us'); t.w('HW_200_STATUS', st, 'TIFS 200')
    k = ours(0x40, source='first of two'); t.say(2402, 'ble_1m', adv(pdu(0xB0, 4)), k, 60); t.say(2402, 'ble_1m', adv(pdu(0xB1, 4)), k, 600)
    t.w('HW_EARLY_ID', 0xB1, 'a packet 60 us after ours has sent its address by 100 us; the receiver is not ready before about 130')
    k = ours(0x50, source='two of ours in a row'); ours(0x51, after={'heard': k, 'us': rng(148, 152)}, source=PS + 'TIFS: between two consecutive packets, whoever sent the first'); t.w('HW_TXTX_END', 1, 'second packet sent')
    st, _ = exchange(0x60, 0xB2, (150,), 'ble_1m', rng(38, 60), PS + 'MODECNF0.RU fast: TIFS is not kept. 40 us of ramp-up, and about 10 us of event delays at most'); t.w('HW_FAST_STATUS', st, 'fast ramp-up')
    st, ids = exchange(0x70, 0xB4, (150, 148, 152), 'ble_1m', rng(148, 152), SOFT); t.w('SW_1M_STATUS', st, SOFT + '; ' + ok); t.w('SW_1M_IDS', ids, 'their numbers')
    st, ids = exchange(0x80, 0xB8, (150, 148, 152), 'ble_2m', rng(148, 152), SOFT); t.w('SW_2M_STATUS', st, SOFT + '; ' + ok); t.w('SW_2M_IDS', ids, 'their numbers')
    ours(0x90, source='nothing answers this one')
    t.w('TIMEOUT_AT', ticks(299, 302), 'PS ppi.html: fixed channels 27 (END to TIMER0 CAPTURE2), 21 (COMPARE0 to RXEN), 22 (COMPARE1 to DISABLE), set to 300 us after END'); t.w('TIMEOUT_END', 0, 'nothing received')
    k = ours(0x91, source='answered'); t.say(2402, 'ble_1m', adv(pdu(0xBC, 4)), k, 150)
    c = 'PS ppi.html: fixed channel 26 captures ADDRESS into CC1, which moves COMPARE1 out of the way (a capture is not a compare match)'
    t.w('KEPT_STATUS', 1, c); t.w('KEPT_ID', 0xBC, c)
    k = ours(0x92, source='answered'); t.say(2402, 'ble_1m', adv(pdu(0xBD, 4)), k, 150)
    t.w('CUT_AT', ticks(229, 232), 'as KEPT, without channel 26: DISABLE at 230 us, in the middle of the packet'); t.w('CUT_END', 0, 'the packet was not finished')
    t.write()

def radio_coded():
    t = Test('radio_coded', 'Coded PHY, only what the manual and the specification settle. bytes: access address, PDU and CRC before coding; CI and TERM fields left out.')
    ref = H('0003424c45'); raw = adv(ref)
    t.hear(2402, 'ble_lr125k', raw, SAMPLE + '2.1 reference packet (whitened here for channel 37)'); t.hear(2402, 'ble_lr500k', raw, 'same at S=2')
    a = '%d us on the air (' + SAMPLE + '2.3, 2.4), from START at READY to PHYEND; 5 us allowed for delays the manual does not give'
    t.w('S8_TIME', ticks(911, 917), a % 912); t.w('S8_PHYEND', 1, PS + 'EVENTS_PHYEND; SHORTS bit 20'); t.w('S2_TIME', ticks(509, 515), a % 510); t.w('S2_PHYEND', 1, 'same')
    rate = PS + 'PDUSTAT.CISTAT: 0 for 125 kbit/s, 1 for 500 kbit/s; '
    for number, mode, names, v in ((1, 'ble_lr125k', ('RX8_STATUS', 'RX8_RAM', 'RX8_RATE'), 0), (2, 'ble_lr500k', ('RX2_STATUS', 'RX2_RAM', 'RX2_RATE'), 1), (3, 'ble_lr125k', ('RX8_IN_500K_STATUS', None, 'RX8_IN_500K_RATE'), 0)):
        t.say(2402, mode, raw, t.marker(number), 1000)
        t.w(names[0], 1, PS + 'MODE: both long-range modes receive both rates')
        if names[1]: t.w(names[1], fnv(ref), 'the reference PDU')
        t.w(names[2], v, rate + 'found from the packet\'s CI')
    t.write()

def ccm_test():
    t = Test('ccm', 'AES-CCM on packets in RAM and together with the RADIO. Times in ticks of 1/16 us.')
    C = 'PS ccm.html, '
    S1 = SAMPLE + '1, '
    enc = lambda ctr, d, h, clear: ccm(KEY, IV, ctr, d, h, clear)
    ram = lambda h, body: fnv(bytes([h, len(body), 0]) + body)
    t.w('RST_MODE', 1, C + 'MODE reset value'); t.w('RST_MAXPACKETSIZE', 251, C + 'MAXPACKETSIZE reset value'); t.w('RST_ENABLE', 0, C + 'ENABLE reset value')
    t.w('DISABLED_NOTHING', 0, C + 'ENABLE: off'); t.w('TASK_ORDER', ram(0x0f, enc(0, 1, 0x0f, b'\6')), 'KSGEN, then CRYPT by its own task: ' + S1 + 'LL_START_ENC_RSP1')
    t.w('NO_SHORT_ENDCRYPT', 0, C + 'SHORTS bit 0 off: KSGEN alone encrypts nothing and writes nothing')
    t.w('KEYSTREAM_TIME', rng(1, 50 * 16 + 4), C + 'electrical table: key stream 50 us')
    t.w('ENCRYPT_TIME', rng(1, 328 * 16), 'no figure in the manual. Bound: on-the-fly transmit must finish within the packet, 41 octets at 1M'); t.w('DECRYPT_TIME', rng(1, 300 * 16), C + 'on-the-fly receive: started at ADDRESS it ends no later than END, 36 octets at 1M (288 us)')
    t.w('ERROR_EVENT', 0, C + 'EVENTS_ERROR (deprecated): nothing went wrong')
    for n, h, ctr, d, clear in (('RSP1', 0x0f, 0, 1, b'\6'), ('RSP2', 0x07, 0, 0, b'\6'), ('DATA1', 0x0e, 1, 1, DATA1), ('DATA2', 0x06, 1, 0, DATA2)):
        e = enc(ctr, d, h, clear); src = S1 + 'LL_' + n.replace('RSP', 'START_ENC_RSP')
        t.w('ENC_%s_RAM' % n, ram(h, e), src + '; length out = length in + 4')
        if n == 'RSP1': t.w('ENC_RSP1_WORD', int.from_bytes(e[:4], 'little'), src + ': 9f cd a7 f4')
        t.w('DEC_%s_MIC' % n, 1, src); t.w('DEC_%s_RAM' % n, ram(h, clear), src + '; length out = length in - 4')
    b = C + 'MICSTATUS 0: the MIC does not fit; '
    t.w('BAD_PAYLOAD_MIC', 0, b + 'one payload bit changed'); t.w('BAD_MIC_MIC', 0, b + 'one MIC bit changed'); t.w('BAD_LLID_MIC', 0, b + 'LLID is authenticated (Vol 6 Part E)')
    t.w('OTHER_SN_MIC', 1, 'Vol 6 Part E: NESN, SN and MD count as 0 in the MIC'); t.w('BAD_COUNTER_MIC', 0, b + 'other packet counter'); t.w('BAD_DIRECTION_MIC', 0, b + 'other direction bit'); t.w('BAD_KEY_MIC', 0, b + 'other key')
    t.w('IGNORED_BITS_MIC', 1, C + 'data structure: counter octet 4 uses 7 bits, octets 21 to 23 are ignored'); t.w('BAD_ENDCRYPT', 1, 'ENDCRYPT comes whatever the MIC says')
    z = C + 'an empty packet passes unchanged, without a MIC'
    t.w('EMPTY_ENC_END', 1, z); t.w('EMPTY_ENC_LENGTH', 0x000e, z + ' (octet 0 header, octet 1 LENGTH)'); t.w('EMPTY_ENC_GUARD', 0xA5A5A5A5, z); t.w('EMPTY_DEC_MIC', 1, C + 'an empty packet always passes the check'); t.w('EMPTY_DEC_LENGTH', 0x000e, z)
    t.w('SHORT_MIC', 0, C + 'LENGTH 1 to 4 can hold no MIC: error'); t.w('SHORT_END', 0x1E, 'ENDCRYPT all the same, one bit for each length')
    long = bytes(i * 7 + 1 & 255 for i in range(251)); mid = bytes(i * 5 + 2 & 255 for i in range(60))
    x = C + 'MODE.LENGTH extended, payloads up to MAXPACKETSIZE; value by the specification\'s formula'
    t.w('LONG_ENC_RAM', ram(2, enc(6, 0, 2, long)), x); t.w('LONG_DEC_MIC', 1, x); t.w('LONG_DEC_RAM', ram(2, long), x); t.w('MID_ENC_RAM', ram(2, enc(6, 0, 2, mid)), x + ', MAXPACKETSIZE 60'); t.w('MID_DEC_MIC', 1, x)
    t.w('SCRATCH_GUARD', 0xA5A5A5A5, C + 'SCRATCHPTR: 16 + MAXPACKETSIZE octets are needed, so the 77th stays untouched')
    t.w('BIG_COUNTER_RAM', ram(0x0f, enc(0x7BCDEF1234, 1, 0x0f, b'\6')), C + 'data structure: counter of 39 bits, least significant octet first')
    t.w('INT_SET', 3, C + 'INTENSET'); t.w('INT_CLR', 2, C + 'INTENCLR'); t.w('INT_LINE', 3, 'line = event AND mask: ENDKSGEN, ENDCRYPT'); t.w('INT_CALLS', 1, 'interrupt 15, one call')
    # with the radio
    num = iter(range(256)); AA = le(0xAA08192B)
    def on_air(h, body): return frame(AA, bytes([h, len(body)]) + body, 16, init=0xC4C181)[0]
    def say(raw, mode='ble_1m'): t.say(2438, mode, raw, t.marker(next(num)), 1000)
    e1 = enc(1, 1, 0x0e, DATA1); f = bytearray(e1); f[7] ^= 1
    say(on_air(0x0e, e1)); say(on_air(0x0e, bytes(f))); say(on_air(0x0e, e1), 'ble_2m'); say(on_air(0x0f, enc(0, 1, 0x0f, b'\6'))); say(on_air(0x01, b'')); elong = enc(6, 0, 2, long); say(on_air(0x02, elong))
    r = C + 'on-the-fly receive: key stream from READY (PPI 24), CRYPT from ADDRESS (PPI 25), done no later than END'
    t.w('RX_1M_MIC', 1, r + '; read in END\'s interrupt'); t.w('RX_1M_ENDCRYPT', 1, r); t.w('RX_1M_IN_TIME', 1, r); t.w('RX_1M_RAM', ram(0x0e, DATA1), S1 + 'LL_DATA1'); t.w('RX_1M_STATUS', 1, 'the CRC covers the encrypted packet')
    t.w('RX_BAD_MIC', 0, r + '; one cipher bit changed before the CRC was made'); t.w('RX_BAD_STATUS', 1, 'CRC good, MIC bad')
    t.w('RX_2M_MIC', 1, r + '; DATARATE 2M'); t.w('RX_2M_IN_TIME', 1, r); t.w('RX_2M_RAM', ram(0x0e, DATA1), S1 + 'LL_DATA1')
    t.w('RX_ONE_MIC', 1, r); t.w('RX_ONE_IN_TIME', 1, r); t.w('RX_ONE_RAM', ram(0x0f, b'\6'), S1 + 'LL_START_ENC_RSP1')
    t.w('RX_EMPTY_MIC', 1, z); t.w('RX_EMPTY_LENGTH', 0x0001, z); t.w('RX_LONG_MIC', 1, r + '; long packets need the key stream to start at RXEN or earlier, here it had 1 ms'); t.w('RX_LONG_IN_TIME', 1, r); t.w('RX_LONG_RAM', ram(2, long), r)
    x = C + 'on-the-fly transmit: OUTPTR = PACKETPTR, key stream no later than START, ENDKSGEN to CRYPT. '
    t.hear(2438, 'ble_1m', on_air(0x0e, e1), x + S1 + 'LL_DATA1'); t.hear(2438, 'ble_2m', on_air(0x0e, e1), x + 'KSGEN with TXEN'); t.hear(2438, 'ble_1m', on_air(0x02, elong), x + 'long packet: KSGEN with TXEN')
    t.w('TX_ENDCRYPT', 1, x); t.w('TX_RAM', ram(0x0e, e1), x); t.w('TX_LONG_ENDCRYPT', 1, x)
    t.write()

def aar_test():
    t = Test('aar', 'Address resolution, alone and during reception. *_EVENTS: bit 0 END, bit 1 RESOLVED, bit 2 NOTRESOLVED. Times in ticks of 1/16 us.')
    A = 'PS aar.html, '
    D7 = 'Core 6.3 Vol 3 Part H D.7'
    yes, no = A + 'RESOLVED, then END', A + 'NOTRESOLVED, then END'
    off = '. The address is read 3 octets after ADDRPTR: the manual says only "start of the packet"; Zephyr (radio.c, addr - 3) depends on it on real chips'
    t.w('RST_ENABLE', 0, A + 'ENABLE reset value'); t.w('DISABLED_NOTHING', 0, A + 'ENABLE: off')
    t.w('ONE_EVENTS', 3, yes + '; ' + D7 + off); t.w('ONE_STATUS', 0, A + 'STATUS: number of the key'); t.w('NONE_EVENTS', 5, no + ', 16 wrong keys'); t.w('HASH_EVENTS', 5, no + ', hash off by one bit'); t.w('RANDOM_EVENTS', 5, no + ', random part off by one bit')
    t.w('THIRD_EVENTS', 3, yes); t.w('THIRD_STATUS', 2, A + 'STATUS'); t.w('LAST_EVENTS', 3, yes + ', 16 keys'); t.w('LAST_STATUS', 15, A + 'STATUS'); t.w('BEYOND_EVENTS', 5, A + 'NIRK: only so many keys are tried')
    t.w('TWICE_STATUS', 1, A + 'keys are tried in order, up to the first that fits'); t.w('OFFSET_EVENTS', 5, no + off)
    t.unknown('TYPE_EVENTS', 'address F0:81:94:FC:5E:6E: hash fits, but its top bits are not 01. The manual says the AAR compares without checking the address type, which can mean this or TxAdd; a resolvable address always has 01')
    f = A + 'electrical table: 1 us + n x 6 us at most'
    for n, k in (('TIME_1', 1), ('TIME_8', 8), ('TIME_16', 16)): t.w(n, rng(1, (1 + 6 * k) * 16 + 4), f)
    t.w('TIME_8_FIRST', rng(1, 7 * 16 + 4), f + '; the first of eight fits, so one try'); t.w('TIME_GROWS', 1, f + ': 16 keys take longer than one')
    t.unknown('STOP_EVENTS', 'the manual says STOP stops the resolving, not which events follow'); t.w('AFTER_STOP_EVENTS', 3, yes + ', after a STOP')
    t.w('INT_SET', 7, A + 'INTENSET'); t.w('INT_CLR', 5, A + 'INTENCLR'); t.w('INT_LINE_GOOD', 3, 'line = event AND mask: END, RESOLVED'); t.w('INT_LINE_BAD', 5, 'line = event AND mask: END, NOTRESOLVED'); t.w('INT_CALLS', 1, 'interrupt 15, one call')
    s = 'PS memory map and ENABLE: CCM (2) and AAR (3) share base address and interrupt, one works at a time; '
    t.w('SHARE_CCM_RESOLVED', 0, s + 'offset 0 is KSGEN now, and 0x104 is ENDCRYPT'); t.w('SHARE_CCM_RAM', fnv(b'\x0f\x05\0' + ccm(KEY, IV, 0, 1, 0x0f, b'\6')), SAMPLE + '1, LL_START_ENC_RSP1'); t.w('SHARE_BACK_EVENTS', 3, s + 'and back'); t.w('SHARE_BACK_STATUS', 4, A + 'STATUS')
    mine, other = H('aafb0d948170'), H('abfb0d948170')
    pk = lambda a: adv(b'\x40\x1a' + a + bytes(range(0x61, 0x61 + 20)), 38)
    for i, a in enumerate((mine, mine, other)): t.say(2426, 'ble_1m', pk(a), t.marker(i), 1000)
    r = 'PS ppi.html channel 23: BCMATCH to START, at 64 bits after the access address. ' + A + 'use with the RADIO'
    t.w('AIR_EVENTS', 3, r); t.w('AIR_STATUS', 1, r); t.w('AIR_TIME', rng(1, 19 * 16 + 4), f + ', three keys'); t.w('AIR_BEFORE_END', 1, 'the packet goes on for 23 octets after the address'); t.w('AIR_CRC', 1, 'the packet was received')
    t.w('AIR_PLAIN_EVENTS', 3, r + '; no spare octet in RAM, ADDRPTR one octet before the packet'); t.w('AIR_PLAIN_STATUS', 2, r); t.w('AIR_OTHER_EVENTS', 5, r + '; another address')
    t.write()

self_test()
if '--self-test' not in sys.argv:
    for make in (radio_tx, radio_rx, radio_tifs, radio_coded, ccm_test, aar_test): make()
