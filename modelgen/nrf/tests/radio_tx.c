/* nRF52840 RADIO, transmit side. What the partner must hear is in radio_tx.expected.json, written by make_air.py.
   Times are ticks of 1/16 us, captured by PPI into TIMER3. T1..T4 are four ordinary packets: fast and default ramp-up at 1M, then at 2M. */
#include <stdint.h>
#define WORDS(X) \
    X(RST_FREQUENCY) X(RST_RAMP) X(RST_DATAWHITEIV) X(RST_STATE) X(RST_POWER) X(RST_ZEROS) X(TASK_ZERO_STATE) \
    X(T1_READY) X(T1_ADDRESS) X(T1_PAYLOAD) X(T1_END) X(T1_DISABLED) X(T1_TXREADY) X(T1_RXREADY) X(T1_CRCOK) X(T1_PHYEND) \
    X(T2_READY) X(T2_ADDRESS) X(T2_PAYLOAD) X(T2_END) X(T2_DISABLED) \
    X(T3_READY) X(T3_ADDRESS) X(T3_PAYLOAD) X(T3_END) X(T3_DISABLED) \
    X(T4_READY) X(T4_ADDRESS) X(T4_PAYLOAD) X(T4_END) X(T4_DISABLED) \
    X(ST_RAMP) X(ST_IDLE) X(ST_IDLE_ADDRESS) X(ST_SENDING) X(ST_AFTER_END) X(ST_NOT_DISABLED) X(ST_SECOND_READY) X(ST_SECOND_ADDRESS) \
    X(ST_DISABLING) X(ST_OFF) X(ST_IDLE_TO_OFF) \
    X(SH_TXREADY_START) X(SH_NONE_DISABLED) X(SH_END_START_READY) X(SH_DISABLED_TXEN) X(SH_BCMATCH) X(SH_BCMATCH_OFF) \
    X(IV_BIT6) X(LEN0_ADDRESS_END) X(LEN0_PAYLOAD) \
    X(CUT_DISABLED) X(CUT_END) X(CUT_PAYLOAD) X(CUT_STATE) X(RAMP_CUT_DISABLED) X(RAMP_CUT_READY) X(RAMP_CUT_STATE) \
    X(INT_SET) X(INT_CLR) X(INT_ZERO) X(INT_LINE) X(INT_CALLS) X(INT_MASKED) \
    X(PWR_FREQUENCY) X(PWR_RAMP) X(PWR_DATAWHITEIV) X(PWR_ZEROS) X(PWR_END)
/* nrf_test.h declares every handler as a weak alias, which can't be defined again in the same file: give its declaration another name */
void IRQ1_Handler(void);
#define IRQ1_Handler(x) spare_irq1_(x)
#include "nrf_test.h"
#undef IRQ1_Handler
#include "nrf_air.h"

static volatile uint8_t buf[260], buf2[260];
static volatile uint32_t calls;

void IRQ1_Handler(void)
{
    if (RADIO_EVENTS_END) {
        RADIO_EVENTS_END = 0;
        (void)RADIO_EVENTS_END;
        calls++;
    }
}

/* one packet from `p`, started by the timer, and wait until the radio is off */
static void fly(const volatile uint8_t *p)
{
    clear_events();
    RADIO_PACKETPTR = PTR(p);
    RADIO_SHORTS = S_ONE;
    go_soon(A(RADIO_TASKS_TXEN));
    WAIT(RADIO_EVENTS_DISABLED);
}
#define TIMES(n) do { W(n##_READY) = T_READY - T_GO; W(n##_ADDRESS) = T_ADDRESS - T_READY; W(n##_PAYLOAD) = T_PAYLOAD - T_ADDRESS; \
        W(n##_END) = T_END - T_PAYLOAD; W(n##_DISABLED) = T_DISABLED - T_END; } while (0)

static uint32_t zeros(void)     /* registers whose reset value is 0 */
{
    return RADIO_PCNF0 | RADIO_PCNF1 | RADIO_CRCCNF | RADIO_CRCPOLY | RADIO_CRCINIT | RADIO_TIFS | RADIO_TXADDRESS | RADIO_RXADDRESSES
        | RADIO_BCC | RADIO_DACNF | RADIO_MODE | RADIO_SHORTS | RADIO_INTENSET | RADIO_BASE0 | RADIO_PREFIX1;
}

/* the specification's sample PDUs, as they sit in RAM */
static const uint8_t adv[] = {0x42, 0x09, 0xa6, 0xa5, 0xa4, 0xa3, 0xa2, 0xc1, 0x01, 0x02, 0x03};                     /* Part C 4.2.1 */
static const uint8_t data[] = {0x16, 0x05, 0x01, 0x02, 0x03, 0x04, 0x05};                                            /* 4.3.1 */
static const uint8_t chmap[] = {0x3b, 0x08, 0x85, 0x01, 0xdb, 0xff, 0xff, 0xff, 0x01, 0x21, 0x43};                   /* 4.3.2, third octet is S1 */
static const uint8_t aux[] = {0x07, 0x10, 0x4a, 0x49, 0xae, 0xad, 0xac, 0xab, 0xaa, 0xa9, 0xbc, 0xea, 0xd6, 0x05, 0x07, 0x09, 0x0b, 0x0d}; /* 4.2.2 */

static void short_packet(volatile uint8_t *p, uint32_t id, uint32_t len)   /* S0=02, LENGTH, then id, id+1, ... */
{
    p[0] = 0x02;
    p[1] = (uint8_t)len;
    for (uint32_t i = 0; i < len; i++) p[2 + i] = (uint8_t)(id + i);
}

static void timing(void)
{
    ble(BLE_1M, 2426, 38, ADV_AA, ADV_CRC, RU_FAST);
    copy(buf, adv, sizeof adv);
    fly(buf);
    TIMES(T1);
    W(T1_TXREADY) = RADIO_EVENTS_TXREADY;
    W(T1_RXREADY) = RADIO_EVENTS_RXREADY;
    W(T1_CRCOK) = RADIO_EVENTS_CRCOK | RADIO_EVENTS_CRCERROR;
    W(T1_PHYEND) = RADIO_EVENTS_PHYEND;
    ble(BLE_1M, 2438, 16, 0xAA08192Bu, 0xC4C181u, RU_DEFAULT);
    copy(buf, data, sizeof data);
    fly(buf);
    TIMES(T2);
    ble(BLE_2M, 2418, 7, ADV_AA, ADV_CRC, RU_FAST);
    copy(buf, aux, sizeof aux);
    fly(buf);
    TIMES(T3);
    ble(BLE_2M, 2438, 16, 0xAA08192Bu, 0xC4C181u, RU_DEFAULT);
    copy(buf, data, sizeof data);
    fly(buf);
    TIMES(T4);
    ble(BLE_1M, 2464, 29, 0xAA173C42u, 0xCD3F6Cu, RU_FAST);
    RADIO_PCNF0 = P0(8, 1, 8, 0, 0);                  /* an S1 of 8 bits goes on the air */
    copy(buf, chmap, sizeof chmap);
    fly(buf);
}

static void states(void)        /* no shortcut at all: each step by hand */
{
    ble(BLE_1M, 2402, 37, ADV_AA, ADV_CRC, RU_FAST);
    short_packet(buf, 0x10, 30);
    short_packet(buf2, 0x11, 30);
    clear_events();
    RADIO_PACKETPTR = PTR(buf);
    RADIO_TASKS_TXEN = 1;
    pause_us(5);
    W(ST_RAMP) = RADIO_STATE;
    WAIT(RADIO_EVENTS_READY);
    pause_us(100);
    W(ST_IDLE) = RADIO_STATE;
    W(ST_IDLE_ADDRESS) = RADIO_EVENTS_ADDRESS;
    RADIO_TASKS_START = 1;
    pause_us(100);
    W(ST_SENDING) = RADIO_STATE;
    WAIT(RADIO_EVENTS_END);
    pause_us(50);
    W(ST_AFTER_END) = RADIO_STATE;
    W(ST_NOT_DISABLED) = RADIO_EVENTS_DISABLED;
    RADIO_EVENTS_END = 0;
    RADIO_EVENTS_READY = 0;
    RADIO_EVENTS_ADDRESS = 0;
    RADIO_PACKETPTR = PTR(buf2);
    RADIO_TASKS_START = 1;                            /* a second packet without a new ramp-up */
    WAIT(RADIO_EVENTS_END);
    W(ST_SECOND_READY) = RADIO_EVENTS_READY;
    W(ST_SECOND_ADDRESS) = RADIO_EVENTS_ADDRESS;
    RADIO_TASKS_DISABLE = 1;
    (void)RADIO_STATE;                                /* let the task arrive */
    W(ST_DISABLING) = RADIO_STATE;
    WAIT(RADIO_EVENTS_DISABLED);
    W(ST_OFF) = RADIO_STATE;
    clear_events();                                   /* DISABLE while idle */
    RADIO_TASKS_TXEN = 1;
    WAIT(RADIO_EVENTS_READY);
    RADIO_TASKS_DISABLE = 1;
    WAIT(RADIO_EVENTS_DISABLED);
    W(ST_IDLE_TO_OFF) = RADIO_STATE;
}

static void shortcuts(void)
{
    ble(BLE_1M, 2402, 37, ADV_AA, ADV_CRC, RU_FAST);
    /* TXREADY to START alone; the radio then stays on */
    short_packet(buf, 0x20, 6);
    clear_events();
    RADIO_PACKETPTR = PTR(buf);
    RADIO_SHORTS = S_TXREADY_START;
    RADIO_TASKS_TXEN = 1;
    WAIT(RADIO_EVENTS_END);
    W(SH_TXREADY_START) = RADIO_EVENTS_END;
    pause_us(50);
    W(SH_NONE_DISABLED) = RADIO_EVENTS_DISABLED;
    RADIO_SHORTS = 0;
    RADIO_TASKS_DISABLE = 1;
    WAIT(RADIO_EVENTS_DISABLED);
    /* END to START: two packets from two buffers; PACKETPTR may be changed once the first has started */
    short_packet(buf, 0x21, 30);
    short_packet(buf2, 0x22, 30);
    clear_events();
    RADIO_PACKETPTR = PTR(buf);
    RADIO_SHORTS = S_READY_START | S_END_START;
    RADIO_TASKS_TXEN = 1;
    WAIT(RADIO_EVENTS_ADDRESS);
    RADIO_PACKETPTR = PTR(buf2);
    RADIO_EVENTS_READY = 0;
    WAIT(RADIO_EVENTS_END);
    RADIO_SHORTS = S_END_DISABLE;                     /* the second packet is on its way: make it the last */
    WAIT(RADIO_EVENTS_DISABLED);
    W(SH_END_START_READY) = RADIO_EVENTS_READY;
    /* DISABLED to TXEN: the radio comes back by itself; with fast ramp-up TIFS has no say */
    short_packet(buf, 0x23, 6);
    clear_events();
    RADIO_TIFS = 150;
    RADIO_PACKETPTR = PTR(buf);
    RADIO_SHORTS = S_ONE | S_DISABLED_TXEN;
    RADIO_TASKS_TXEN = 1;
    WAIT(RADIO_EVENTS_DISABLED);
    {
        uint32_t t = T_DISABLED;
        RADIO_SHORTS = S_ONE;
        RADIO_EVENTS_DISABLED = 0;
        WAIT(RADIO_EVENTS_DISABLED);
        W(SH_DISABLED_TXEN) = T_READY - t;
    }
    RADIO_TIFS = 0;
    /* the bit counter also counts what is sent */
    ppi(6, A(RADIO_EVENTS_BCMATCH), A(TIMER_TASKS_CAPTURE(TIMER4, 0u)));
    ppi(7, A(RADIO_EVENTS_ADDRESS), A(TIMER_TASKS_CAPTURE(TIMER4, 1u)));
    short_packet(buf, 0x24, 10);
    clear_events();
    RADIO_BCC = 16;
    RADIO_PACKETPTR = PTR(buf);
    RADIO_SHORTS = S_ONE | S_ADDRESS_BCSTART;
    RADIO_TASKS_TXEN = 1;
    WAIT(RADIO_EVENTS_DISABLED);
    W(SH_BCMATCH) = RADIO_EVENTS_BCMATCH ? TIMER_CC(TIMER4, 0u) - TIMER_CC(TIMER4, 1u) : 0;
    short_packet(buf, 0x25, 10);                      /* the same without the shortcut: no count */
    fly(buf);
    W(SH_BCMATCH_OFF) = RADIO_EVENTS_BCMATCH;
}

static void formats(void)       /* one property each, on 2402 MHz and whitening start 37 unless said */
{
    ble(BLE_1M, 2402, 37, ADV_AA, ADV_CRC, RU_FAST);
    RADIO_DATAWHITEIV = 0x25;
    W(IV_BIT6) = RADIO_DATAWHITEIV;
    short_packet(buf, 0, 0);                          /* LENGTH 0 */
    fly(buf);
    W(LEN0_ADDRESS_END) = T_END - T_ADDRESS;
    W(LEN0_PAYLOAD) = RADIO_EVENTS_PAYLOAD;
    short_packet(buf, 0x30, 10);                      /* cut at MAXLEN; LENGTH stays 10 */
    RADIO_PCNF1 = P1(4, 0, 3, 0, 1);
    fly(buf);
    short_packet(buf, 0x31, 5);                       /* LENGTH says 2, STATLEN adds 3 */
    buf[1] = 2;
    RADIO_PCNF1 = P1(255, 3, 3, 0, 1);
    fly(buf);
    for (uint32_t i = 0; i < 6; i++) buf[i] = (uint8_t)(0x32 + i);   /* no header: six bytes by STATLEN alone */
    RADIO_PCNF0 = P0(0, 0, 0, 0, 0);
    RADIO_PCNF1 = P1(255, 6, 3, 0, 1);
    fly(buf);
    RADIO_PCNF1 = P1(255, 0, 3, 0, 1);
    short_packet(buf, 0x33, 4);                       /* S1INCL: RAM holds one more byte, the air doesn't */
    buf[2] = 0xEE;
    for (uint32_t i = 0; i < 4; i++) buf[3 + i] = (uint8_t)(0x33 + i);
    RADIO_PCNF0 = P0(8, 1, 0, 1, 0);
    fly(buf);
    buf[0] = 0x02; buf[1] = 5; buf[2] = 2;            /* LENGTH 6 bits and S1 2 bits share one octet on the air */
    for (uint32_t i = 0; i < 5; i++) buf[3 + i] = (uint8_t)(0x34 + i);
    RADIO_PCNF0 = P0(6, 1, 2, 0, 0);
    fly(buf);
    RADIO_PCNF0 = P0(8, 1, 0, 0, 0);
    short_packet(buf, 0x35, 5);                       /* big endian: most significant bit first, header too */
    RADIO_PCNF1 = P1(255, 0, 3, 1, 1);
    fly(buf);
    RADIO_PCNF1 = P1(255, 0, 3, 0, 0);                /* no whitening from here to BALEN */
    short_packet(buf, 0x36, 5);
    fly(buf);
    short_packet(buf, 0x37, 5);
    RADIO_CRCCNF = 0;
    fly(buf);
    short_packet(buf, 0x38, 5);
    RADIO_CRCCNF = 1u | 1u << 8;
    RADIO_CRCPOLY = 0x18Du;                           /* the manual's own example: x8 + x7 + x3 + x2 + 1 */
    RADIO_CRCINIT = 0xFF;
    fly(buf);
    short_packet(buf, 0x39, 5);
    RADIO_CRCCNF = 2u | 1u << 8;
    RADIO_CRCPOLY = 0x11021u;
    RADIO_CRCINIT = 0xFFFF;
    fly(buf);
    short_packet(buf, 0x3A, 5);                       /* address counted in the CRC */
    RADIO_CRCCNF = 2u;
    fly(buf);
    short_packet(buf, 0x3B, 5);
    RADIO_CRCCNF = 3u;
    RADIO_CRCPOLY = 0x00065Bu;
    RADIO_CRCINIT = ADV_CRC;
    fly(buf);
    /* other address lengths: the base's low bytes drop out */
    RADIO_CRCCNF = 3u | 1u << 8;
    RADIO_BASE0 = 0x44332211u;
    RADIO_PREFIX0 = 0x99887766u;                      /* AP0 is 0x66 */
    short_packet(buf, 0x3C, 5);
    RADIO_PCNF1 = P1(255, 0, 4, 0, 0);
    fly(buf);
    short_packet(buf, 0x3D, 5);
    RADIO_PCNF1 = P1(255, 0, 2, 0, 0);
    fly(buf);
    /* Nordic's own modes */
    RADIO_PCNF1 = P1(255, 0, 4, 0, 0);
    RADIO_CRCCNF = 2u;
    RADIO_CRCPOLY = 0x11021u;
    RADIO_CRCINIT = 0xFFFF;
    RADIO_MODE = NRF_1M;
    short_packet(buf, 0x3E, 5);
    fly(buf);
    RADIO_MODE = NRF_2M;
    short_packet(buf, 0x3F, 5);
    fly(buf);
    /* frequency: 2400 + FREQUENCY, or 2360 + FREQUENCY with MAP */
    ble(BLE_1M, 2400, 37, ADV_AA, ADV_CRC, RU_FAST);
    short_packet(buf, 0x40, 3);
    fly(buf);
    RADIO_FREQUENCY = 100;
    short_packet(buf, 0x41, 3);
    fly(buf);
    RADIO_FREQUENCY = 10u | 1u << 8;
    short_packet(buf, 0x42, 3);
    fly(buf);
}

static void addresses(void)     /* logical 0: BASE0 + AP0; 1..3: BASE1 + AP1..3; 4..7: BASE1 + AP4..7 */
{
    ble(BLE_1M, 2402, 37, ADV_AA, ADV_CRC, RU_FAST);
    RADIO_BASE0 = 0xA3A2A100u;
    RADIO_BASE1 = 0xB3B2B100u;
    RADIO_PREFIX0 = 0xC3C2C1C0u;
    RADIO_PREFIX1 = 0xC7C6C5C4u;
    for (uint32_t n = 0; n < 8; n++) {
        RADIO_TXADDRESS = n;
        short_packet(buf, 0x50 + n, 3);
        fly(buf);
    }
}

static void cut(void)           /* DISABLE 200 us after ADDRESS, by TIMER0 and the fixed channel 22 */
{
    ble(BLE_1M, 2402, 37, ADV_AA, ADV_CRC, RU_FAST);
    timer16(TIMER0);
    TIMER_TASKS_STOP(TIMER0) = 1;
    TIMER_TASKS_CLEAR(TIMER0) = 1;
    TIMER_CC(TIMER0, 1u) = US(200);
    PPI_CHENSET = 1u << 22;
    ppi(8, A(RADIO_EVENTS_ADDRESS), A(TIMER_TASKS_START(TIMER0)));
    short_packet(buf, 0x60, 100);
    fly(buf);
    pause_us(1000);                                   /* long enough for the rest of the packet, had it gone out */
    W(CUT_DISABLED) = T_DISABLED - T_ADDRESS;
    W(CUT_END) = RADIO_EVENTS_END;
    W(CUT_PAYLOAD) = RADIO_EVENTS_PAYLOAD;
    W(CUT_STATE) = RADIO_STATE;
    PPI_CHENCLR = 1u << 22 | 1u << 8;
    TIMER_TASKS_STOP(TIMER0) = 1;
    /* DISABLE during the ramp-up: nothing goes out */
    ble(BLE_1M, 2402, 37, ADV_AA, ADV_CRC, RU_DEFAULT);
    clear_events();
    RADIO_PACKETPTR = PTR(buf);
    RADIO_SHORTS = S_ONE;
    RADIO_TASKS_TXEN = 1;
    pause_us(20);
    RADIO_TASKS_DISABLE = 1;
    WAIT(RADIO_EVENTS_DISABLED);
    W(RAMP_CUT_DISABLED) = RADIO_EVENTS_DISABLED;
    pause_us(300);
    W(RAMP_CUT_READY) = RADIO_EVENTS_READY;
    W(RAMP_CUT_STATE) = RADIO_STATE;
}

#define TX_BITS (1u << 0 | 1u << 1 | 1u << 2 | 1u << 3 | 1u << 4 | 1u << 21)   /* READY ADDRESS PAYLOAD END DISABLED TXREADY */
#define NOT_TX_BITS (1u << 5 | 1u << 6 | 1u << 7 | 1u << 10 | 1u << 12 | 1u << 13 | 1u << 22)
static void interrupts(void)
{
    ble(BLE_1M, 2402, 37, ADV_AA, ADV_CRC, RU_FAST);
    RADIO_INTENSET = TX_BITS;
    W(INT_SET) = RADIO_INTENSET;
    RADIO_INTENCLR = 1u << 1;
    W(INT_CLR) = RADIO_INTENCLR;
    RADIO_INTENSET = 0;
    W(INT_ZERO) = RADIO_INTENSET;
    RADIO_INTENCLR = TX_BITS;
    short_packet(buf, 0x70, 3);
    fly(buf);
    W(INT_LINE) = irq_scan(0x40001000u, IRQ_RADIO, TX_BITS | NOT_TX_BITS);
    calls = 0;
    clear_events();
    irq_unpend(IRQ_RADIO);
    irqs_allowed();
    irq_on(IRQ_RADIO);
    short_packet(buf, 0x71, 3);
    fly(buf);                                         /* mask empty: no call */
    W(INT_MASKED) = calls;
    RADIO_EVENTS_END = 0;
    RADIO_INTENSET = 1u << 3;
    short_packet(buf, 0x72, 3);
    fly(buf);
    pause_us(5);
    W(INT_CALLS) = calls;
    RADIO_INTENCLR = 1u << 3;
    irq_off(IRQ_RADIO);
}

static void power(void)
{
    ble(BLE_1M, 2426, 38, ADV_AA, ADV_CRC, RU_FAST);
    RADIO_TIFS = 150;
    RADIO_INTENSET = 1u << 4;
    RADIO_POWER = 0;
    (void)RADIO_POWER;
    pause_us(5);
    RADIO_POWER = 1;
    pause_us(5);
    W(PWR_FREQUENCY) = RADIO_FREQUENCY;
    W(PWR_RAMP) = RADIO_MODECNF0 & 1u;
    W(PWR_DATAWHITEIV) = RADIO_DATAWHITEIV;
    W(PWR_ZEROS) = zeros();
    ble(BLE_1M, 2426, 38, ADV_AA, ADV_CRC, RU_FAST);  /* and it works again once set up */
    copy(buf, adv, sizeof adv);
    fly(buf);
    W(PWR_END) = RADIO_EVENTS_END;
}

int main(void)
{
    W(RST_FREQUENCY) = RADIO_FREQUENCY;
    W(RST_RAMP) = RADIO_MODECNF0 & 1u;                 /* only RU: erratum 248 makes DTX read wrong */
    W(RST_DATAWHITEIV) = RADIO_DATAWHITEIV;
    W(RST_STATE) = RADIO_STATE;
    W(RST_POWER) = RADIO_POWER;
    W(RST_ZEROS) = zeros();
    start_all();
    RADIO_TASKS_TXEN = 0;
    pause_us(1);
    W(TASK_ZERO_STATE) = RADIO_STATE;
    timing();
    states();
    shortcuts();
    formats();
    addresses();
    cut();
    interrupts();
    power();
    done();
    return 0;
}
