/* nRF52840 RADIO, receive side. Every case starts with a marker: a small packet of ours on 2402 MHz (payload: the case number). The partner answers a
   given time after the marker's last bit, so nothing depends on how fast the CPU runs. Packets and times: radio_rx.expected.json, made by make_air.py.
   Where a packet must not be taken, a good one follows it, so the same set-up is seen to work. Times are ticks of 1/16 us. *_AT counts from the END event of
   the marker (TIMER3 CC3). A packet's first payload octet is its number (the *_ID words). */
#include <stdint.h>
#define WORDS(X) \
    X(G_ADDRESS_AT) X(G_PAYLOAD) X(G_END) X(G_DISABLED) X(G_CRCSTATUS) X(G_CRCOK) X(G_CRCERROR) X(G_RXMATCH) X(G_RXCRC) X(G_RAM) X(G_GUARD) X(G_PDUSTAT) \
    X(G_RXREADY) X(G_TXREADY) X(G_RSSIEND) X(G_RSSI) X(G_RSSI_TIME) X(G_PHYEND) X(G_INT_LINE) \
    X(D2M_ADDRESS_AT) X(D2M_PAYLOAD) X(D2M_END) X(D2M_CRCSTATUS) X(D2M_RXCRC) X(D2M_RAM) \
    X(BADCRC_STATUS) X(BADCRC_OK) X(BADCRC_ERROR) X(BADCRC_END) X(BADCRC_RXCRC) X(BADCRC_RAM) X(BADCRC_INT_LINE) \
    X(WRONG_AA_ID) X(WRONG_AA_EARLY) X(WRONG_AA_STATE) X(WRONG_CHANNEL_ID) X(WRONG_CHANNEL_EARLY) X(WRONG_MODE_1M_ID) X(WRONG_MODE_1M_EARLY) \
    X(WRONG_MODE_2M_ID) X(WRONG_MODE_2M_EARLY) \
    X(WHITE_ADDRESS) X(WHITE_STATUS) X(WHITE_ERROR) X(WHITE_RAM) X(WHITE_END) \
    X(BEFORE_READY_ID) X(BEFORE_READY_AT) X(AFTER_READY_ID) X(AFTER_READY_STATUS) \
    X(MAXLEN_STATUS) X(MAXLEN_PDUSTAT) X(MAXLEN_LENGTH) X(MAXLEN_RAM) X(MAXLEN_GUARD) X(MAXLEN_RXCRC) X(MAXLEN_TIME) X(MAXLEN_MATCH_STATUS) \
    X(LOGICAL_RXMATCH) X(LOGICAL_IDS) X(LOGICAL_OFF_ID) X(LOGICAL_OFF_RXMATCH) \
    X(RSSI_TASK) X(RSSI_TASK_END) \
    X(BC_FIRST) X(BC_RAM) X(BC_SECOND) X(BC_STOPPED) X(BC_STOPPED_STATUS) \
    X(DEV_HIT) X(DEV_INDEX) X(DEV_TXADD) X(DEV_OTHER) X(DEV_NOT_ENABLED) X(DEV_HIT_INT_LINE) X(DEV_MISS_INT_LINE) \
    X(STOP_STATE) X(STOP_ADDRESS) X(STOP_DISABLED) X(STOP_AGAIN_ID) X(STOP_AGAIN_READY) \
    X(OFF_TIME) X(OFF_STATE) X(OFF_END) X(OFF_ADDRESS) X(OFF_RAMP_DISABLED) X(OFF_RAMP_STATE) \
    X(ES_FIRST) X(ES_SECOND) X(ES_READY) X(ES_STATE) \
    X(ST_RAMP) X(ST_IDLE) X(ST_LISTEN) X(ST_AFTER_END) X(ST_IDLE_ADDRESS) X(RXREADY_START_ID) \
    X(S1INCL_RAM) X(S1INCL_STATUS) X(S1_RAM) X(S1_STATUS) X(LEN0_PAYLOAD) X(LEN0_TIME) X(LEN0_STATUS) X(BIG_RAM) X(BIG_STATUS) X(BIG_RXCRC) \
    X(LONG_STATUS) X(LONG_RAM) X(LONG_TIME)
#include "nrf_test.h"
#include "nrf_air.h"

static volatile uint8_t mark[8], buf[300], buf2[300], buf3[300];
static uint32_t t0, t4, number;          /* the marker's END, in TIMER3 and TIMER4 */

static void marker(void)
{
    ble(BLE_1M, 2402, 37, ADV_AA, ADV_CRC, RU_FAST);
    mark[0] = 0x02;
    mark[1] = 1;
    mark[2] = (uint8_t)number++;
    clear_events();
    RADIO_PACKETPTR = PTR(mark);
    RADIO_SHORTS = S_ONE;
    RADIO_TASKS_TXEN = 1;
    WAIT(RADIO_EVENTS_DISABLED);
    t0 = T_END;
    t4 = T4_END;
    clear_events();
    fill(buf, 0xA5, sizeof buf);
}
/* listen now, into buf; one packet, then off */
static void listen(uint32_t more)
{
    clear_events();
    RADIO_PACKETPTR = PTR(buf);
    RADIO_SHORTS = S_ONE | more;
    RADIO_TASKS_RXEN = 1;
}
#define GOT WAIT(RADIO_EVENTS_DISABLED)
#define LISTEN_1M() ble(BLE_1M, 2402, 37, ADV_AA, ADV_CRC, RU_FAST)

static void good(void)
{
    ppi(6, A(RADIO_EVENTS_RSSIEND), A(TIMER_TASKS_CAPTURE(TIMER4, 2u)));
    ppi(7, A(RADIO_EVENTS_ADDRESS), A(TIMER_TASKS_CAPTURE(TIMER4, 1u)));
    ppi(8, A(RADIO_EVENTS_BCMATCH), A(TIMER_TASKS_CAPTURE(TIMER4, 0u)));
    marker();
    ble(BLE_1M, 2426, 38, ADV_AA, ADV_CRC, RU_FAST);
    RADIO_BCC = 8;
    listen(S_ADDRESS_RSSISTART | S_DISABLED_RSSISTOP | S_ADDRESS_BCSTART);
    GOT;
    W(G_ADDRESS_AT) = T_ADDRESS - t0;
    W(G_PAYLOAD) = T_PAYLOAD - T_ADDRESS;
    W(G_END) = T_END - T_PAYLOAD;
    W(G_DISABLED) = T_DISABLED - T_END;
    W(G_CRCSTATUS) = RADIO_CRCSTATUS;
    W(G_CRCOK) = RADIO_EVENTS_CRCOK;
    W(G_CRCERROR) = RADIO_EVENTS_CRCERROR;
    W(G_RXMATCH) = RADIO_RXMATCH;
    W(G_RXCRC) = RADIO_RXCRC;
    W(G_RAM) = fnv(buf, 11);
    W(G_GUARD) = word(buf + 11);
    W(G_PDUSTAT) = RADIO_PDUSTAT;
    W(G_RXREADY) = RADIO_EVENTS_RXREADY;
    W(G_TXREADY) = RADIO_EVENTS_TXREADY;
    W(G_RSSIEND) = RADIO_EVENTS_RSSIEND;
    W(G_RSSI) = RADIO_RSSISAMPLE;
    W(G_RSSI_TIME) = TIMER_CC(TIMER4, 2u) - TIMER_CC(TIMER4, 1u);
    W(G_PHYEND) = RADIO_EVENTS_PHYEND;
    /* READY ADDRESS PAYLOAD END DISABLED RSSIEND BCMATCH CRCOK RXREADY raise it; CRCERROR and TXREADY don't */
    W(G_INT_LINE) = irq_scan(0x40001000u, IRQ_RADIO, 0x1Fu | 1u << 7 | 1u << 10 | 1u << 12 | 1u << 13 | 1u << 21 | 1u << 22);

    marker();
    ble(BLE_2M, 2438, 16, 0xAA08192Bu, 0xC4C181u, RU_FAST);
    listen(0);
    GOT;
    W(D2M_ADDRESS_AT) = T_ADDRESS - t0;
    W(D2M_PAYLOAD) = T_PAYLOAD - T_ADDRESS;
    W(D2M_END) = T_END - T_PAYLOAD;
    W(D2M_CRCSTATUS) = RADIO_CRCSTATUS;
    W(D2M_RXCRC) = RADIO_RXCRC;
    W(D2M_RAM) = fnv(buf, 7);
}

static void bad(void)
{
    marker();                                         /* one payload bit changed on the way */
    ble(BLE_1M, 2426, 38, ADV_AA, ADV_CRC, RU_FAST);
    listen(0);
    GOT;
    W(BADCRC_STATUS) = RADIO_CRCSTATUS;
    W(BADCRC_OK) = RADIO_EVENTS_CRCOK;
    W(BADCRC_ERROR) = RADIO_EVENTS_CRCERROR;
    W(BADCRC_END) = RADIO_EVENTS_END;
    W(BADCRC_RXCRC) = RADIO_RXCRC;
    W(BADCRC_RAM) = fnv(buf, 11);
    W(BADCRC_INT_LINE) = irq_scan(0x40001000u, IRQ_RADIO, 1u << 12 | 1u << 13);

    marker();                                         /* one address bit differs; the right one comes at 4000 us */
    LISTEN_1M();
    listen(0);
    until(t4, 3000);
    W(WRONG_AA_EARLY) = RADIO_EVENTS_ADDRESS | RADIO_EVENTS_END << 1;
    W(WRONG_AA_STATE) = RADIO_STATE;
    GOT;
    W(WRONG_AA_ID) = buf[2];

    marker();                                         /* sent on 2404 */
    LISTEN_1M();
    listen(0);
    until(t4, 3000);
    W(WRONG_CHANNEL_EARLY) = RADIO_EVENTS_ADDRESS | RADIO_EVENTS_END << 1;
    GOT;
    W(WRONG_CHANNEL_ID) = buf[2];

    marker();                                         /* sent at 2M, we listen at 1M */
    LISTEN_1M();
    listen(0);
    until(t4, 3000);
    W(WRONG_MODE_1M_EARLY) = RADIO_EVENTS_ADDRESS | RADIO_EVENTS_END << 1;
    GOT;
    W(WRONG_MODE_1M_ID) = buf[2];

    marker();                                         /* the other way round */
    ble(BLE_2M, 2402, 37, ADV_AA, ADV_CRC, RU_FAST);
    listen(0);
    until(t4, 3000);
    W(WRONG_MODE_2M_EARLY) = RADIO_EVENTS_ADDRESS | RADIO_EVENTS_END << 1;
    GOT;
    W(WRONG_MODE_2M_ID) = buf[2];

    marker();                                         /* whitened for another channel: the address fits, nothing after it does */
    LISTEN_1M();
    listen(0);
    GOT;
    W(WHITE_ADDRESS) = RADIO_EVENTS_ADDRESS;
    W(WHITE_STATUS) = RADIO_CRCSTATUS;
    W(WHITE_ERROR) = RADIO_EVENTS_CRCERROR;
    W(WHITE_RAM) = fnv(buf, 2u + buf[1]);
    W(WHITE_END) = T_END - T_ADDRESS;
}

static void edges(void)
{
    marker();                                         /* RXEN at 2000 us, READY at about 2041; a long packet began at 2012, a good one comes at 3500 */
    LISTEN_1M();
    clear_events();
    RADIO_PACKETPTR = PTR(buf);
    RADIO_SHORTS = S_ONE;
    go_at(A(RADIO_TASKS_RXEN), t0 + US(2000));
    GOT;
    W(BEFORE_READY_ID) = buf[2];
    W(BEFORE_READY_AT) = T_ADDRESS - t0;

    marker();                                         /* RXEN at 2000 us; the packet begins at 2050, READY was at about 2041 */
    LISTEN_1M();
    clear_events();
    RADIO_PACKETPTR = PTR(buf);
    RADIO_SHORTS = S_ONE;
    go_at(A(RADIO_TASKS_RXEN), t0 + US(2000));
    GOT;
    PPI_CHENCLR = 1u << 5;
    W(AFTER_READY_ID) = buf[2];
    W(AFTER_READY_STATUS) = RADIO_CRCSTATUS;

    marker();                                         /* 20 octets on the air, MAXLEN 10 */
    LISTEN_1M();
    RADIO_PCNF1 = P1(10, 0, 3, 0, 1);
    listen(0);
    GOT;
    W(MAXLEN_STATUS) = RADIO_CRCSTATUS;
    W(MAXLEN_PDUSTAT) = RADIO_PDUSTAT & 1u;
    W(MAXLEN_LENGTH) = buf[1];
    W(MAXLEN_RAM) = fnv(buf, 12);
    W(MAXLEN_GUARD) = word(buf + 12);
    W(MAXLEN_RXCRC) = RADIO_RXCRC;
    W(MAXLEN_TIME) = T_END - T_ADDRESS;

    marker();                                         /* the same, but octets 10 to 12 happen to be the CRC of what comes before them */
    LISTEN_1M();
    RADIO_PCNF1 = P1(10, 0, 3, 0, 1);
    listen(0);
    GOT;
    W(MAXLEN_MATCH_STATUS) = RADIO_CRCSTATUS;
}

static void logical_setup(uint32_t on)
{
    LISTEN_1M();
    RADIO_BASE0 = 0xA3A2A100u;
    RADIO_BASE1 = 0xB3B2B100u;
    RADIO_PREFIX0 = 0xC3C2C1C0u;
    RADIO_PREFIX1 = 0xC7C6C5C4u;
    RADIO_RXADDRESSES = on;
}
static void logical(void)
{
    uint32_t match = 0, ids = 0;
    for (uint32_t n = 0; n < 8; n++) {
        marker();
        logical_setup(0xFF);
        listen(0);
        GOT;
        match |= (RADIO_RXMATCH & 15u) << (4u * n);
        ids |= (buf[2] & 15u) << (4u * n);
    }
    W(LOGICAL_RXMATCH) = match;
    W(LOGICAL_IDS) = ids;
    marker();                                         /* address 5 is switched off: its packet passes by, the one for 6 is taken */
    logical_setup(0xFFu & ~(1u << 5));
    listen(0);
    GOT;
    W(LOGICAL_OFF_ID) = buf[2];
    W(LOGICAL_OFF_RXMATCH) = RADIO_RXMATCH;
}

static void counters(void)
{
    marker();                                         /* RSSISTART by hand, well inside a long packet at -83 dBm */
    LISTEN_1M();
    listen(0);
    WAIT(RADIO_EVENTS_ADDRESS);
    pause_us(100);
    RADIO_TASKS_RSSISTART = 1;
    WAIT(RADIO_EVENTS_RSSIEND);
    W(RSSI_TASK_END) = RADIO_EVENTS_END;
    W(RSSI_TASK) = RADIO_RSSISAMPLE;
    GOT;

    marker();                                         /* BCMATCH at 64 bits, then at 128 in the same packet */
    LISTEN_1M();
    RADIO_BCC = 64;
    listen(S_ADDRESS_BCSTART);
    WAIT(RADIO_EVENTS_BCMATCH);
    W(BC_RAM) = fnv(buf, 8);                          /* header and the sender's address are in RAM by now */
    W(BC_FIRST) = TIMER_CC(TIMER4, 0u) - TIMER_CC(TIMER4, 1u);
    RADIO_EVENTS_BCMATCH = 0;
    RADIO_BCC = 128;
    WAIT(RADIO_EVENTS_BCMATCH);
    W(BC_SECOND) = TIMER_CC(TIMER4, 0u) - TIMER_CC(TIMER4, 1u);
    GOT;

    marker();                                         /* the same with BCSTOP in between: no second match */
    LISTEN_1M();
    RADIO_BCC = 64;
    listen(S_ADDRESS_BCSTART);
    WAIT(RADIO_EVENTS_BCMATCH);
    RADIO_TASKS_BCSTOP = 1;
    RADIO_EVENTS_BCMATCH = 0;
    RADIO_BCC = 128;
    GOT;
    W(BC_STOPPED) = RADIO_EVENTS_BCMATCH;
    W(BC_STOPPED_STATUS) = RADIO_CRCSTATUS;
}

static void device(uint32_t low, uint32_t dacnf)
{
    marker();
    ble(BLE_1M, 2426, 38, ADV_AA, ADV_CRC, RU_FAST);
    for (uint32_t n = 0; n < 8; n++) {
        RADIO_DAB(n) = 0x11111111u * n;
        RADIO_DAP(n) = 0x1111u * n;
    }
    RADIO_DAB(3) = low;                               /* C1:A2:A3:A4:A5:A6 */
    RADIO_DAP(3) = 0xC1A2u;
    RADIO_DACNF = dacnf;
    listen(0);
    GOT;
}
#define DEV_RESULT (RADIO_EVENTS_DEVMATCH | RADIO_EVENTS_DEVMISS << 1)
static void devices(void)       /* each time the sample packet with AdvA C1A2A3A4A5A6, TxAdd 1 (S0 bit 6) */
{
    device(0xA3A4A5A6u, 0xFFu | 1u << (8 + 3));
    W(DEV_HIT) = DEV_RESULT;
    W(DEV_INDEX) = RADIO_DAI;
    W(DEV_HIT_INT_LINE) = irq_scan(0x40001000u, IRQ_RADIO, 1u << 5 | 1u << 6);
    device(0xA3A4A5A6u, 0xFFu);                       /* entry 3 asks for a public address */
    W(DEV_TXADD) = DEV_RESULT;
    device(0xA3A4A5A7u, 0xFFu | 1u << (8 + 3));       /* one bit off */
    W(DEV_OTHER) = DEV_RESULT;
    W(DEV_MISS_INT_LINE) = irq_scan(0x40001000u, IRQ_RADIO, 1u << 5 | 1u << 6);
    device(0xA3A4A5A6u, 0xF7u | 1u << (8 + 3));       /* entry 3 is off, the others are on */
    W(DEV_NOT_ENABLED) = DEV_RESULT;
}

static void stopping(void)
{
    marker();                                         /* STOP while listening: the packet at 1000 us passes by; START again without a ramp-up */
    LISTEN_1M();
    listen(0);
    WAIT(RADIO_EVENTS_READY);
    pause_us(50);
    RADIO_TASKS_STOP = 1;
    pause_us(20);
    W(STOP_STATE) = RADIO_STATE;
    until(t4, 3000);
    W(STOP_ADDRESS) = RADIO_EVENTS_ADDRESS;
    W(STOP_DISABLED) = RADIO_EVENTS_DISABLED;
    clear_events();
    RADIO_TASKS_START = 1;
    GOT;
    W(STOP_AGAIN_ID) = buf[2];
    W(STOP_AGAIN_READY) = RADIO_EVENTS_READY;

    marker();                                         /* DISABLE while listening */
    LISTEN_1M();
    listen(0);
    timer16(TIMER0);
    TIMER_TASKS_STOP(TIMER0) = 1;
    WAIT(RADIO_EVENTS_READY);
    pause_us(50);
    PPI_FORK(4) = A(TIMER_TASKS_STOP(TIMER0));        /* TIMER0 measures from DISABLE to DISABLED */
    TIMER_TASKS_CLEAR(TIMER0) = 1;
    TIMER_TASKS_START(TIMER0) = 1;
    RADIO_TASKS_DISABLE = 1;
    GOT;
    pause_us(2);
    TIMER_TASKS_CAPTURE(TIMER0, 0u) = 1;
    W(OFF_TIME) = TIMER_CC(TIMER0, 0u);
    PPI_FORK(4) = 0;
    W(OFF_STATE) = RADIO_STATE;
    until(t4, 3000);
    W(OFF_ADDRESS) = RADIO_EVENTS_ADDRESS;
    W(OFF_END) = RADIO_EVENTS_END;

    LISTEN_1M();                                      /* DISABLE during the ramp-up */
    RADIO_MODECNF0 = RU_DEFAULT;
    listen(0);
    pause_us(20);
    RADIO_TASKS_DISABLE = 1;
    GOT;
    W(OFF_RAMP_DISABLED) = RADIO_EVENTS_DISABLED;
    pause_us(300);
    W(OFF_RAMP_STATE) = RADIO_STATE | RADIO_EVENTS_READY << 8;
}

static void chained(void)
{
    marker();                                         /* END to START: two packets 300 us apart, each into its own buffer */
    LISTEN_1M();
    fill(buf2, 0xA5, 32);
    fill(buf3, 0xA5, 32);
    clear_events();
    RADIO_PACKETPTR = PTR(buf);
    RADIO_SHORTS = S_READY_START | S_END_START;
    RADIO_TASKS_RXEN = 1;
    WAIT(RADIO_EVENTS_ADDRESS);
    RADIO_PACKETPTR = PTR(buf2);
    RADIO_EVENTS_READY = 0;
    WAIT(RADIO_EVENTS_END);
    RADIO_EVENTS_END = 0;
    RADIO_EVENTS_ADDRESS = 0;
    WAIT(RADIO_EVENTS_ADDRESS);
    RADIO_PACKETPTR = PTR(buf3);
    WAIT(RADIO_EVENTS_END);
    pause_us(20);
    W(ES_STATE) = RADIO_STATE;
    RADIO_SHORTS = 0;
    RADIO_TASKS_DISABLE = 1;
    WAIT(RADIO_EVENTS_DISABLED);
    W(ES_FIRST) = fnv(buf, 12);
    W(ES_SECOND) = fnv(buf2, 12);
    W(ES_READY) = RADIO_EVENTS_READY;

    marker();                                         /* no shortcut: STATE at each step */
    LISTEN_1M();
    clear_events();
    RADIO_PACKETPTR = PTR(buf);
    RADIO_TASKS_RXEN = 1;
    pause_us(5);
    W(ST_RAMP) = RADIO_STATE;
    WAIT(RADIO_EVENTS_READY);
    until(t4, 2500);                                  /* a packet at 1000 us finds no START */
    W(ST_IDLE) = RADIO_STATE;
    W(ST_IDLE_ADDRESS) = RADIO_EVENTS_ADDRESS;
    RADIO_TASKS_START = 1;
    pause_us(20);
    W(ST_LISTEN) = RADIO_STATE;
    WAIT(RADIO_EVENTS_END);
    pause_us(20);
    W(ST_AFTER_END) = RADIO_STATE;
    RADIO_TASKS_DISABLE = 1;
    WAIT(RADIO_EVENTS_DISABLED);

    marker();                                         /* RXREADY to START instead of READY to START */
    LISTEN_1M();
    clear_events();
    RADIO_PACKETPTR = PTR(buf);
    RADIO_SHORTS = S_RXREADY_START | S_END_DISABLE;
    RADIO_TASKS_RXEN = 1;
    GOT;
    W(RXREADY_START_ID) = buf[2];
}

static void layouts(void)
{
    marker();                                         /* S1INCL: the payload starts one octet later in RAM */
    LISTEN_1M();
    RADIO_PCNF0 = P0(8, 1, 0, 1, 0);
    listen(0);
    GOT;
    W(S1INCL_STATUS) = RADIO_CRCSTATUS;
    buf[2] = 0;                                       /* what the radio puts into an S1 that isn't on the air isn't said */
    W(S1INCL_RAM) = fnv(buf, 8);

    marker();                                         /* LENGTH 6 bits, S1 2 bits */
    LISTEN_1M();
    RADIO_PCNF0 = P0(6, 1, 2, 0, 0);
    listen(0);
    GOT;
    W(S1_STATUS) = RADIO_CRCSTATUS;
    W(S1_RAM) = fnv(buf, 8);

    marker();
    LISTEN_1M();
    listen(0);
    GOT;
    W(LEN0_PAYLOAD) = RADIO_EVENTS_PAYLOAD;
    W(LEN0_TIME) = T_END - T_ADDRESS;
    W(LEN0_STATUS) = RADIO_CRCSTATUS;

    marker();                                         /* big endian, no whitening, CRC-16 that counts the address in */
    LISTEN_1M();
    RADIO_PCNF1 = P1(255, 0, 3, 1, 0);
    RADIO_CRCCNF = 2;
    RADIO_CRCPOLY = 0x11021u;
    RADIO_CRCINIT = 0xFFFF;
    listen(0);
    GOT;
    W(BIG_RAM) = fnv(buf, 7);
    W(BIG_STATUS) = RADIO_CRCSTATUS;
    W(BIG_RXCRC) = RADIO_RXCRC;

    marker();                                         /* the longest Bluetooth packet: 255 octets of payload */
    LISTEN_1M();
    listen(0);
    GOT;
    W(LONG_STATUS) = RADIO_CRCSTATUS;
    W(LONG_RAM) = fnv(buf, 257);
    W(LONG_TIME) = T_END - T_ADDRESS;
}

int main(void)
{
    number = 0;
    start_all();
    good();
    bad();
    edges();
    logical();
    counters();
    devices();
    stopping();
    chained();
    layouts();
    done();
    return 0;
}
