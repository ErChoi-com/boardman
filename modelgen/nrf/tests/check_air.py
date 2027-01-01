"""Checks the six radio and crypto tests by themselves, with no simulator: WORDS in C and names in the JSON agree, every packet index exists, each file
compiles without a warning, and every register, shortcut and field in nrf_air.h stands where Nordic's own header puts it.
Run: python3 -I check_air.py [folder with nrf52840.h] [folder with core_cm4.h]"""
import json, os, re, subprocess, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__))
MDK = sys.argv[1] if len(sys.argv) > 1 else '/home/user/bt/src/hal_nordic/nrfx/bsp/stable/mdk/nrf52/nrf52840'
CMSIS = sys.argv[2] if len(sys.argv) > 2 else None
CC = ['arm-none-eabi-gcc', '-mcpu=cortex-m4', '-mthumb', '-Os', '-Wall', '-Wextra', '-ffreestanding']
TESTS = ['radio_tx', 'radio_rx', 'radio_tifs', 'radio_coded', 'ccm', 'aar']
bad = []
def read(n): return open(os.path.join(HERE, n)).read()
tmp = tempfile.mkdtemp()
for n in TESTS:
    words = re.findall(r'X\((\w+)\)', read(n + '.c').split('#include "nrf_test.h"')[0])
    j = json.loads(read(n + '.expected.json'))
    if sorted(words) != sorted(j['results']): bad.append((n, 'names differ', sorted(set(words) ^ set(j['results'])) or 'twice the same name'))
    unset = [w for w in words if not re.search(r'W\(%s\)' % w, read(n + '.c')) and not re.match(r'T[1-4]_', w)]
    if unset: bad.append((n, 'never stored', unset))
    for s in j.get('send', []):
        if s['after']['heard'] >= len(j['heard']): bad.append((n, 'send after a packet that does not exist', s))
    for h in j.get('heard', []):
        a = h.get('after', {})
        if a.get('sent', -1) >= len(j['send']) or a.get('heard', -1) >= len(j['heard']): bad.append((n, 'heard after a packet that does not exist', h))
    for k, r in j['results'].items():
        e = r['expect']
        if not (r['source'] and (e == 'not known' or isinstance(e, int) or e['min'] <= e['max'])): bad.append((n, k, r))
    p = subprocess.run(CC + ['-nostdlib', '-I.', '-T', 'link.ld', '-o', os.path.join(tmp, n + '.elf'), n + '.c', '-lgcc'], cwd=HERE, capture_output=True, text=True)
    if p.returncode or p.stderr: bad.append((n, p.stderr))
    print(n, len(words), 'words')
# offsets and bits against the maker's header
air = read('nrf_air.h'); asserts = []
for kind, reg, addr, off in re.findall(r'#define (\w+?)_(\w+)(?:\(n\))? R32\((0x[0-9A-F]+)u \+ (0x[0-9A-F]+)u', air):
    field = {'CHENSET': 'CHENSET', 'EEP': 'CH[0].EEP', 'TEP': 'CH[0].TEP', 'FORK': 'FORK[0].TEP', 'DAB': 'DAB[0]', 'DAP': 'DAP[0]'}.get(reg, reg)
    asserts.append('_Static_assert(NRF_%s_BASE + offsetof(NRF_%s_Type, %s) == %s + %s, "%s_%s");' % (kind, kind, field, addr, off, kind, reg))
for reg, off in re.findall(r'#define TIMER_(\w+)\(t(?:, n)?\) R32\(\(t\) \+ (0x[0-9A-F]+)u', air):
    asserts.append('_Static_assert(offsetof(NRF_TIMER_Type, %s) == %s, "TIMER_%s");' % (reg + ('[0]' if reg in ('TASKS_CAPTURE', 'EVENTS_COMPARE', 'CC') else ''), off, reg))
for n, a in re.findall(r'#define (TIMER\d) (0x\w+)u', air): asserts.append('_Static_assert(NRF_%s_BASE == %s, "%s");' % (n, a, n))
for s, b in re.findall(r'#define S_(\w+) \(1u << (\d+)\)', air): asserts.append('_Static_assert(RADIO_SHORTS_%s_Pos == %s, "%s");' % (s, b, s))
pairs = 'PCNF0_LFLEN 0,PCNF0_S0LEN 8,PCNF0_S1LEN 16,PCNF0_S1INCL 20,PCNF0_CILEN 22,PCNF0_PLEN 24,PCNF0_TERMLEN 29,PCNF1_MAXLEN 0,PCNF1_STATLEN 8,PCNF1_BALEN 16,' \
    'PCNF1_ENDIAN 24,PCNF1_WHITEEN 25,CRCCNF_LEN 0,CRCCNF_SKIPADDR 8,MODECNF0_RU 0,MODECNF0_DTX 8,FREQUENCY_MAP 8,DACNF_ENA0 0,DACNF_TXADD0 8,PDUSTAT_PDUSTAT 0,PDUSTAT_CISTAT 1,' \
    'INTENSET_READY 0,INTENSET_ADDRESS 1,INTENSET_PAYLOAD 2,INTENSET_END 3,INTENSET_DISABLED 4,INTENSET_DEVMATCH 5,INTENSET_DEVMISS 6,INTENSET_RSSIEND 7,INTENSET_BCMATCH 10,' \
    'INTENSET_CRCOK 12,INTENSET_CRCERROR 13,INTENSET_TXREADY 21,INTENSET_RXREADY 22'
for x in pairs.split(','): asserts.append('_Static_assert(RADIO_%s_Pos == %s, "%s");' % (*x.split(), x))
asserts += ['_Static_assert(CCM_MODE_DATARATE_Pos == 16 && CCM_MODE_LENGTH_Pos == 24 && CCM_MODE_MODE_Encryption == 0 && CCM_ENABLE_ENABLE_Enabled == 2 && AAR_ENABLE_ENABLE_Enabled == 3, "CCM, AAR");',
    '_Static_assert(CCM_SHORTS_ENDKSGEN_CRYPT_Pos == 0 && CCM_INTENSET_ENDKSGEN_Pos == 0 && CCM_INTENSET_ENDCRYPT_Pos == 1, "CCM bits");',
    '_Static_assert(AAR_INTENSET_END_Pos == 0 && AAR_INTENSET_RESOLVED_Pos == 1 && AAR_INTENSET_NOTRESOLVED_Pos == 2, "AAR bits");',
    '_Static_assert(RADIO_IRQn == 1 && AAR_CCM_IRQn == 15 && RADIO_STATE_STATE_TxRu == 9 && RADIO_STATE_STATE_TxDisable == 12 && RADIO_MODE_MODE_Ble_LR500Kbit == 6, "numbers");']
# the header wants ARM's core_cm4.h and a few of its macros; nothing of them matters for offsets
stub = '#include <stdint.h>\n#include <stddef.h>\n#define __IM volatile const\n#define __OM volatile\n#define __IOM volatile\n#define __I volatile const\n#define __O volatile\n#define __IO volatile\n'
os.makedirs(os.path.join(tmp, 'i'))
for h in ('core_cm4.h', 'system_nrf52840.h', 'system_nrf52.h'): open(os.path.join(tmp, 'i', h), 'w').write(stub)
src = os.path.join(tmp, 'offsets.c')
open(src, 'w').write(stub + '#include "nrf52840.h"\n#include "nrf52840_bitfields.h"\n' + '\n'.join(asserts) + '\n')
inc = ['-I', CMSIS] if CMSIS else ['-I', os.path.join(tmp, 'i')]
p = subprocess.run(['arm-none-eabi-gcc', '-mcpu=cortex-m4', '-mthumb', '-std=gnu11', '-w', '-c'] + inc + ['-I', MDK, '-I', os.path.dirname(MDK), '-o', os.path.join(tmp, 'o.o'), src], capture_output=True, text=True)
if p.returncode: bad.append(('offsets', p.stderr[:3000]))
print(len(asserts), 'addresses and bits compared with nrf52840.h')
for b in bad: print('WRONG', *b)
print('ok' if not bad else '%d wrong' % len(bad)); sys.exit(bool(bad))
