/* Registers and small helpers shared by radio_tx, radio_rx, radio_tifs, radio_coded, ccm and aar. Names and offsets from Nordic's nrf52840.h /
   nrf52840_bitfields.h (MDK 9.2.2); check_air.py compares every offset with that header. Include after WORDS and nrf_test.h. */
#ifndef NRF_AIR_H
#define NRF_AIR_H
#define PTR(x) ((uint32_t)(uintptr_t)(x))
#define MAYBE __attribute__((unused)) static
/* ---- CLOCK */
#define CLOCK_TASKS_HFCLKSTART R32(0x40000000u + 0x000u)
#define CLOCK_EVENTS_HFCLKSTARTED R32(0x40000000u + 0x100u)
/* ---- RADIO, interrupt 1 */
#define RADIO_TASKS_TXEN R32(0x40001000u + 0x000u)
#define RADIO_TASKS_RXEN R32(0x40001000u + 0x004u)
#define RADIO_TASKS_START R32(0x40001000u + 0x008u)
#define RADIO_TASKS_STOP R32(0x40001000u + 0x00Cu)
#define RADIO_TASKS_DISABLE R32(0x40001000u + 0x010u)
#define RADIO_TASKS_RSSISTART R32(0x40001000u + 0x014u)
#define RADIO_TASKS_BCSTOP R32(0x40001000u + 0x020u)
#define RADIO_EVENTS_READY R32(0x40001000u + 0x100u)
#define RADIO_EVENTS_ADDRESS R32(0x40001000u + 0x104u)
#define RADIO_EVENTS_PAYLOAD R32(0x40001000u + 0x108u)
#define RADIO_EVENTS_END R32(0x40001000u + 0x10Cu)
#define RADIO_EVENTS_DISABLED R32(0x40001000u + 0x110u)
#define RADIO_EVENTS_DEVMATCH R32(0x40001000u + 0x114u)
#define RADIO_EVENTS_DEVMISS R32(0x40001000u + 0x118u)
#define RADIO_EVENTS_RSSIEND R32(0x40001000u + 0x11Cu)
#define RADIO_EVENTS_BCMATCH R32(0x40001000u + 0x128u)
#define RADIO_EVENTS_CRCOK R32(0x40001000u + 0x130u)
#define RADIO_EVENTS_CRCERROR R32(0x40001000u + 0x134u)
#define RADIO_EVENTS_FRAMESTART R32(0x40001000u + 0x138u)
#define RADIO_EVENTS_TXREADY R32(0x40001000u + 0x154u)
#define RADIO_EVENTS_RXREADY R32(0x40001000u + 0x158u)
#define RADIO_EVENTS_PHYEND R32(0x40001000u + 0x16Cu)
#define RADIO_SHORTS R32(0x40001000u + 0x200u)
#define RADIO_INTENSET R32(0x40001000u + 0x304u)
#define RADIO_INTENCLR R32(0x40001000u + 0x308u)
#define RADIO_CRCSTATUS R32(0x40001000u + 0x400u)
#define RADIO_RXMATCH R32(0x40001000u + 0x408u)
#define RADIO_RXCRC R32(0x40001000u + 0x40Cu)
#define RADIO_DAI R32(0x40001000u + 0x410u)
#define RADIO_PDUSTAT R32(0x40001000u + 0x414u)
#define RADIO_PACKETPTR R32(0x40001000u + 0x504u)
#define RADIO_FREQUENCY R32(0x40001000u + 0x508u)
#define RADIO_TXPOWER R32(0x40001000u + 0x50Cu)
#define RADIO_MODE R32(0x40001000u + 0x510u)
#define RADIO_PCNF0 R32(0x40001000u + 0x514u)
#define RADIO_PCNF1 R32(0x40001000u + 0x518u)
#define RADIO_BASE0 R32(0x40001000u + 0x51Cu)
#define RADIO_BASE1 R32(0x40001000u + 0x520u)
#define RADIO_PREFIX0 R32(0x40001000u + 0x524u)
#define RADIO_PREFIX1 R32(0x40001000u + 0x528u)
#define RADIO_TXADDRESS R32(0x40001000u + 0x52Cu)
#define RADIO_RXADDRESSES R32(0x40001000u + 0x530u)
#define RADIO_CRCCNF R32(0x40001000u + 0x534u)
#define RADIO_CRCPOLY R32(0x40001000u + 0x538u)
#define RADIO_CRCINIT R32(0x40001000u + 0x53Cu)
#define RADIO_TIFS R32(0x40001000u + 0x544u)
#define RADIO_RSSISAMPLE R32(0x40001000u + 0x548u)
#define RADIO_STATE R32(0x40001000u + 0x550u)
#define RADIO_DATAWHITEIV R32(0x40001000u + 0x554u)
#define RADIO_BCC R32(0x40001000u + 0x560u)
#define RADIO_DAB(n) R32(0x40001000u + 0x600u + 4u * (n))
#define RADIO_DAP(n) R32(0x40001000u + 0x620u + 4u * (n))
#define RADIO_DACNF R32(0x40001000u + 0x640u)
#define RADIO_MODECNF0 R32(0x40001000u + 0x650u)
#define RADIO_POWER R32(0x40001000u + 0xFFCu)
/* SHORTS */
#define S_READY_START (1u << 0)
#define S_END_DISABLE (1u << 1)
#define S_DISABLED_TXEN (1u << 2)
#define S_DISABLED_RXEN (1u << 3)
#define S_ADDRESS_RSSISTART (1u << 4)
#define S_END_START (1u << 5)
#define S_ADDRESS_BCSTART (1u << 6)
#define S_DISABLED_RSSISTOP (1u << 8)
#define S_TXREADY_START (1u << 18)
#define S_RXREADY_START (1u << 19)
#define S_PHYEND_DISABLE (1u << 20)
#define S_ONE (S_READY_START | S_END_DISABLE)        /* one packet, then off */
/* MODE */
enum { NRF_1M = 0, NRF_2M = 1, BLE_1M = 3, BLE_2M = 4, BLE_LR125K = 5, BLE_LR500K = 6 };
/* STATE */
enum { ST_DISABLED = 0, ST_RXRU = 1, ST_RXIDLE = 2, ST_RX = 3, ST_TXRU = 9, ST_TXIDLE = 10, ST_TX = 11, ST_TXDISABLE = 12 };
/* MODECNF0: bit 0 RU, bits 9:8 DTX; reset 0x200 */
#define RU_DEFAULT 0x200u
#define RU_FAST 0x201u
/* PCNF0 / PCNF1 fields */
#define P0(lf, s0, s1, s1incl, plen) ((uint32_t)(lf) | (uint32_t)(s0) << 8 | (uint32_t)(s1) << 16 | (uint32_t)(s1incl) << 20 | (uint32_t)(plen) << 24)
#define P1(maxlen, statlen, balen, big, white) ((uint32_t)(maxlen) | (uint32_t)(statlen) << 8 | (uint32_t)(balen) << 16 | (uint32_t)(big) << 24 | (uint32_t)(white) << 25)
/* ---- TIMER0 (4 CC), TIMER3 and TIMER4 (6 CC): all at 16 MHz, 32 bit */
#define TIMER0 0x40008000u
#define TIMER3 0x4001A000u
#define TIMER4 0x4001B000u
#define TIMER_TASKS_START(t) R32((t) + 0x000u)
#define TIMER_TASKS_STOP(t) R32((t) + 0x004u)
#define TIMER_TASKS_CLEAR(t) R32((t) + 0x00Cu)
#define TIMER_TASKS_CAPTURE(t, n) R32((t) + 0x040u + 4u * (n))
#define TIMER_EVENTS_COMPARE(t, n) R32((t) + 0x140u + 4u * (n))
#define TIMER_MODE(t) R32((t) + 0x504u)
#define TIMER_BITMODE(t) R32((t) + 0x508u)
#define TIMER_PRESCALER(t) R32((t) + 0x510u)
#define TIMER_CC(t, n) R32((t) + 0x540u + 4u * (n))
#define A(reg) ((uint32_t)(uintptr_t)&(reg))         /* a register's address, for PPI */
/* ---- PPI */
#define PPI_CHENSET R32(0x4001F000u + 0x504u)
#define PPI_CHENCLR R32(0x4001F000u + 0x508u)
#define PPI_EEP(n) R32(0x4001F000u + 0x510u + 8u * (n))
#define PPI_TEP(n) R32(0x4001F000u + 0x514u + 8u * (n))
#define PPI_FORK(n) R32(0x4001F000u + 0x910u + 4u * (n))
/* ---- CCM and AAR share the base and interrupt 15 */
#define CCM_TASKS_KSGEN R32(0x4000F000u + 0x000u)
#define CCM_TASKS_CRYPT R32(0x4000F000u + 0x004u)
#define CCM_TASKS_STOP R32(0x4000F000u + 0x008u)
#define CCM_EVENTS_ENDKSGEN R32(0x4000F000u + 0x100u)
#define CCM_EVENTS_ENDCRYPT R32(0x4000F000u + 0x104u)
#define CCM_EVENTS_ERROR R32(0x4000F000u + 0x108u)
#define CCM_SHORTS R32(0x4000F000u + 0x200u)
#define CCM_INTENSET R32(0x4000F000u + 0x304u)
#define CCM_INTENCLR R32(0x4000F000u + 0x308u)
#define CCM_MICSTATUS R32(0x4000F000u + 0x400u)
#define CCM_ENABLE R32(0x4000F000u + 0x500u)
#define CCM_MODE R32(0x4000F000u + 0x504u)
#define CCM_CNFPTR R32(0x4000F000u + 0x508u)
#define CCM_INPTR R32(0x4000F000u + 0x50Cu)
#define CCM_OUTPTR R32(0x4000F000u + 0x510u)
#define CCM_SCRATCHPTR R32(0x4000F000u + 0x514u)
#define CCM_MAXPACKETSIZE R32(0x4000F000u + 0x518u)
#define AAR_TASKS_START R32(0x4000F000u + 0x000u)
#define AAR_TASKS_STOP R32(0x4000F000u + 0x008u)
#define AAR_EVENTS_END R32(0x4000F000u + 0x100u)
#define AAR_EVENTS_RESOLVED R32(0x4000F000u + 0x104u)
#define AAR_EVENTS_NOTRESOLVED R32(0x4000F000u + 0x108u)
#define AAR_INTENSET R32(0x4000F000u + 0x304u)
#define AAR_INTENCLR R32(0x4000F000u + 0x308u)
#define AAR_STATUS R32(0x4000F000u + 0x400u)
#define AAR_ENABLE R32(0x4000F000u + 0x500u)
#define AAR_NIRK R32(0x4000F000u + 0x504u)
#define AAR_IRKPTR R32(0x4000F000u + 0x508u)
#define AAR_ADDRPTR R32(0x4000F000u + 0x510u)
#define AAR_SCRATCHPTR R32(0x4000F000u + 0x514u)

/* ---- memory: volatile, so that the compiler makes no memcpy/memset call (there is no library) */
MAYBE void fill(volatile uint8_t *p, uint32_t v, uint32_t n) { while (n--) *p++ = (uint8_t)v; }
MAYBE void copy(volatile uint8_t *d, const uint8_t *s, uint32_t n) { while (n--) *d++ = *s++; }
MAYBE uint32_t word(const volatile uint8_t *p)      /* four bytes, the first one lowest */
{
    uint32_t a = p[0], b = p[1], c = p[2], d = p[3];
    return a | b << 8 | c << 16 | d << 24;
}
MAYBE uint32_t fnv(const volatile uint8_t *p, uint32_t n)   /* FNV-1a, 32 bit: one word that stands for n bytes */
{
    uint32_t h = 2166136261u;
    while (n--) h = (h ^ *p++) * 16777619u;
    return h;
}

/* ---- time. TIMER3 and TIMER4 run from the start and are never stopped. PPI 0..4 put the RADIO's events into TIMER3 CC0..CC4; CC5 starts TXEN/RXEN. */
#define T_READY TIMER_CC(TIMER3, 0u)
#define T_ADDRESS TIMER_CC(TIMER3, 1u)
#define T_PAYLOAD TIMER_CC(TIMER3, 2u)
#define T_END TIMER_CC(TIMER3, 3u)
#define T_DISABLED TIMER_CC(TIMER3, 4u)
#define T_GO TIMER_CC(TIMER3, 5u)
#define US(n) ((uint32_t)(n) * 16u)
MAYBE void ppi(uint32_t ch, uint32_t event, uint32_t task) { PPI_EEP(ch) = event; PPI_TEP(ch) = task; PPI_CHENSET = 1u << ch; }
MAYBE void timer16(uint32_t t)
{
    TIMER_TASKS_STOP(t) = 1;
    TIMER_MODE(t) = 0;
    TIMER_BITMODE(t) = 3;
    TIMER_PRESCALER(t) = 0;
    TIMER_TASKS_CLEAR(t) = 1;
    TIMER_TASKS_START(t) = 1;
}
/* only while PPI channel 5 is off: it uses the same CC5 as T_GO */
MAYBE uint32_t now3(void) { TIMER_TASKS_CAPTURE(TIMER3, 5u) = 1; return TIMER_CC(TIMER3, 5u); }
MAYBE uint32_t now4(void) { TIMER_TASKS_CAPTURE(TIMER4, 5u) = 1; return TIMER_CC(TIMER4, 5u); }
MAYBE void pause_us(uint32_t us) { uint32_t t0 = now4(); WAIT((uint32_t)(now4() - t0) >= US(us)); }
/* wait until `us` after the instant t4 (TIMER4); for cases where nothing should come. The FORK of channel 3 puts every END into TIMER4 CC4 (T4_END). */
#define T4_END TIMER_CC(TIMER4, 4u)
MAYBE void until(uint32_t t4, uint32_t us) { WAIT((uint32_t)(now4() - t4) >= US(us)); }
MAYBE void start_all(void)
{
    CLOCK_EVENTS_HFCLKSTARTED = 0;
    CLOCK_TASKS_HFCLKSTART = 1;
    WAIT(CLOCK_EVENTS_HFCLKSTARTED);
    timer16(TIMER3);
    timer16(TIMER4);
    ppi(0, A(RADIO_EVENTS_READY), A(TIMER_TASKS_CAPTURE(TIMER3, 0u)));
    ppi(1, A(RADIO_EVENTS_ADDRESS), A(TIMER_TASKS_CAPTURE(TIMER3, 1u)));
    ppi(2, A(RADIO_EVENTS_PAYLOAD), A(TIMER_TASKS_CAPTURE(TIMER3, 2u)));
    ppi(3, A(RADIO_EVENTS_END), A(TIMER_TASKS_CAPTURE(TIMER3, 3u)));
    PPI_FORK(3) = A(TIMER_TASKS_CAPTURE(TIMER4, 4u));
    ppi(4, A(RADIO_EVENTS_DISABLED), A(TIMER_TASKS_CAPTURE(TIMER3, 4u)));
}
MAYBE void clear_events(void)
{
    RADIO_EVENTS_READY = 0; RADIO_EVENTS_ADDRESS = 0; RADIO_EVENTS_PAYLOAD = 0; RADIO_EVENTS_END = 0; RADIO_EVENTS_DISABLED = 0;
    RADIO_EVENTS_DEVMATCH = 0; RADIO_EVENTS_DEVMISS = 0; RADIO_EVENTS_RSSIEND = 0; RADIO_EVENTS_BCMATCH = 0; RADIO_EVENTS_CRCOK = 0;
    RADIO_EVENTS_CRCERROR = 0; RADIO_EVENTS_FRAMESTART = 0; RADIO_EVENTS_TXREADY = 0; RADIO_EVENTS_RXREADY = 0; RADIO_EVENTS_PHYEND = 0;
}
/* Everything a Bluetooth LE packet needs: access address, CRC-24 over the PDU, whitening from the channel index. Header in RAM: S0, LENGTH. */
MAYBE void ble(uint32_t mode, uint32_t mhz, uint32_t channel, uint32_t aa, uint32_t crcinit, uint32_t ramp)
{
    RADIO_SHORTS = 0;
    RADIO_MODE = mode;
    RADIO_MODECNF0 = ramp;
    RADIO_FREQUENCY = mhz - 2400u;
    RADIO_DATAWHITEIV = channel;
    RADIO_BASE0 = aa << 8;
    RADIO_PREFIX0 = aa >> 24;
    RADIO_TXADDRESS = 0;
    RADIO_RXADDRESSES = 1;
    RADIO_PCNF0 = P0(8, 1, 0, 0, mode == BLE_2M ? 1 : 0);
    RADIO_PCNF1 = P1(255, 0, 3, 0, 1);
    RADIO_CRCCNF = 3u | 1u << 8;
    RADIO_CRCPOLY = 0x00065Bu;
    RADIO_CRCINIT = crcinit;
    RADIO_TIFS = 0;
    RADIO_DACNF = 0;
}
#define ADV_AA 0x8E89BED6u
#define ADV_CRC 0x555555u
/* start TXEN or RXEN at a known tick of TIMER3 (kept in T_GO) through PPI channel 5 */
MAYBE void go_at(uint32_t task, uint32_t tick) { PPI_CHENCLR = 1u << 5; T_GO = tick; ppi(5, A(TIMER_EVENTS_COMPARE(TIMER3, 5u)), task); }
MAYBE void go_soon(uint32_t task) { PPI_CHENCLR = 1u << 5; go_at(task, now3() + US(30)); }
#define IRQ_RADIO 1
#define IRQ_CCM_AAR 15
/* Interrupt = event AND mask: with the events as they stand, which of the bits in `try_` raise the interrupt line? Needs the line off in the NVIC. */
MAYBE uint32_t irq_scan(uint32_t base, int irq, uint32_t try_)
{
    uint32_t got = 0;
    for (uint32_t b = 0; b < 32u; b++) {
        if (!(try_ >> b & 1u)) continue;
        R32(base + 0x308u) = try_;
        (void)R32(base + 0x308u);
        pause_us(1);
        irq_unpend(irq);
        if (irq_pending(irq)) got |= 1u << 31;     /* pending with an empty mask: wrong */
        R32(base + 0x304u) = 1u << b;
        (void)R32(base + 0x304u);
        pause_us(1);
        if (irq_pending(irq)) got |= 1u << b;
    }
    R32(base + 0x308u) = try_;
    (void)R32(base + 0x308u);
    pause_us(1);
    irq_unpend(irq);
    return got;
}
#endif
