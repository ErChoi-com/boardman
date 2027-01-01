/* nRF52840 CCM: Bluetooth's AES-CCM on packets in RAM and while the RADIO sends or receives. Samples: Core specification Vol 6 Part C 1 (session key, IV, four
   packets). A packet in RAM: header, LENGTH, one spare octet, payload, MIC. *_RAM words are FNV-1a over the packet with the spare octet set to 0,
   since the manual doesn't say what the CCM puts there. Times in ticks of 1/16 us. */
#include <stdint.h>
#define WORDS(X) \
    X(RST_MODE) X(RST_MAXPACKETSIZE) X(RST_ENABLE) X(DISABLED_NOTHING) X(TASK_ORDER) X(NO_SHORT_ENDCRYPT) \
    X(KEYSTREAM_TIME) X(ENCRYPT_TIME) X(DECRYPT_TIME) X(ERROR_EVENT) \
    X(ENC_RSP1_RAM) X(ENC_RSP1_WORD) X(ENC_RSP2_RAM) X(ENC_DATA1_RAM) X(ENC_DATA2_RAM) \
    X(DEC_RSP1_MIC) X(DEC_RSP1_RAM) X(DEC_RSP2_MIC) X(DEC_RSP2_RAM) X(DEC_DATA1_MIC) X(DEC_DATA1_RAM) X(DEC_DATA2_MIC) X(DEC_DATA2_RAM) \
    X(BAD_PAYLOAD_MIC) X(BAD_MIC_MIC) X(BAD_LLID_MIC) X(OTHER_SN_MIC) X(BAD_COUNTER_MIC) X(BAD_DIRECTION_MIC) X(BAD_KEY_MIC) X(IGNORED_BITS_MIC) X(BAD_ENDCRYPT) \
    X(EMPTY_ENC_END) X(EMPTY_ENC_LENGTH) X(EMPTY_ENC_GUARD) X(EMPTY_DEC_MIC) X(EMPTY_DEC_LENGTH) X(SHORT_MIC) X(SHORT_END) \
    X(LONG_ENC_RAM) X(LONG_DEC_MIC) X(LONG_DEC_RAM) X(MID_ENC_RAM) X(MID_DEC_MIC) X(SCRATCH_GUARD) X(BIG_COUNTER_RAM) \
    X(INT_SET) X(INT_CLR) X(INT_LINE) X(INT_CALLS) \
    X(RX_1M_MIC) X(RX_1M_ENDCRYPT) X(RX_1M_IN_TIME) X(RX_1M_RAM) X(RX_1M_STATUS) X(RX_BAD_MIC) X(RX_BAD_STATUS) X(RX_2M_MIC) X(RX_2M_IN_TIME) X(RX_2M_RAM) \
    X(RX_ONE_MIC) X(RX_ONE_IN_TIME) X(RX_ONE_RAM) X(RX_EMPTY_MIC) X(RX_EMPTY_LENGTH) X(RX_LONG_MIC) X(RX_LONG_IN_TIME) X(RX_LONG_RAM) \
    X(TX_ENDCRYPT) X(TX_RAM) X(TX_LONG_ENDCRYPT)
/* nrf_test.h declares every handler as a weak alias, which can't be defined again in the same file: give these two declarations another name */
void IRQ1_Handler(void);
void IRQ15_Handler(void);
#define IRQ1_Handler(x) spare_irq1_(x)
#define IRQ15_Handler(x) spare_irq15_(x)
#include "nrf_test.h"
#undef IRQ1_Handler
#undef IRQ15_Handler
#include "nrf_air.h"

static const uint8_t key[] = {0x99, 0xad, 0x1b, 0x52, 0x26, 0xa3, 0x7e, 0x3e, 0x05, 0x8e, 0x3b, 0x8e, 0x27, 0xc2, 0xc6, 0x66};
static const uint8_t iv[] = {0x24, 0xab, 0xdc, 0xba, 0xbe, 0xba, 0xaf, 0xde};
static const uint8_t rsp1[] = {0x0f, 1, 0, 0x06}, rsp2[] = {0x07, 1, 0, 0x06};
static const uint8_t data1[] = {0x0e, 27, 0, 0x17, 0x00, 0x63, 0x64, 0x65, 0x66, 0x67, 0x68, 0x69, 0x6a, 0x6b, 0x6c, 0x6d, 0x6e, 0x6f, 0x70, 0x71,
    0x31, 0x32, 0x33, 0x34, 0x35, 0x36, 0x37, 0x38, 0x39, 0x30};
static const uint8_t data2[] = {0x06, 27, 0, 0x17, 0x00, 0x37, 0x36, 0x35, 0x34, 0x33, 0x32, 0x31, 0x30, 0x41, 0x42, 0x43, 0x44, 0x45, 0x46, 0x47,
    0x48, 0x49, 0x4a, 0x4b, 0x4c, 0x4d, 0x4e, 0x4f, 0x50, 0x51};
static volatile uint8_t cnf[36], in[264], out[264], keep[264], scratch[300], mark[8];
static volatile uint32_t calls, mic_at_end, crypt_at_end, ends;
static uint32_t number;

void IRQ1_Handler(void)                 /* RADIO END: is the packet already decrypted and judged? */
{
    if (RADIO_EVENTS_END) {
        mic_at_end = CCM_MICSTATUS;
        crypt_at_end = CCM_EVENTS_ENDCRYPT;
        ends++;
        RADIO_EVENTS_END = 0;
        (void)RADIO_EVENTS_END;
    }
}
void IRQ15_Handler(void)
{
    if (CCM_EVENTS_ENDCRYPT) {
        CCM_EVENTS_ENDCRYPT = 0;
        (void)CCM_EVENTS_ENDCRYPT;
        calls++;
    }
}

enum { ENCRYPT = 0, DECRYPT = 1, RATE_2M = 1 << 16, EXTENDED = 1 << 24 };
static void settings(uint32_t counter, uint32_t to_peripheral)
{
    fill(cnf, 0, sizeof cnf);
    copy(cnf, key, 16);
    for (uint32_t i = 0; i < 4; i++) cnf[16 + i] = (uint8_t)(counter >> (8u * i));
    cnf[24] = (uint8_t)to_peripheral;
    copy(cnf + 25, iv, 8);
}
static void set_up(uint32_t mode, uint32_t shorts)
{
    CCM_ENABLE = 2;
    CCM_MODE = mode;
    CCM_MAXPACKETSIZE = 251;
    CCM_CNFPTR = PTR(cnf);
    CCM_INPTR = PTR(in);
    CCM_OUTPTR = PTR(out);
    CCM_SCRATCHPTR = PTR(scratch);
    CCM_SHORTS = shorts;
    CCM_EVENTS_ENDKSGEN = 0;
    CCM_EVENTS_ENDCRYPT = 0;
    CCM_EVENTS_ERROR = 0;
}
/* in[] holds the packet already */
static void crypt(uint32_t mode)
{
    fill(out, 0xA5, sizeof out);
    set_up(mode, 1);
    CCM_TASKS_KSGEN = 1;
    WAIT(CCM_EVENTS_ENDCRYPT);
}
static uint32_t ram(volatile uint8_t *p, uint32_t payload) { p[2] = 0; return fnv(p, 3u + payload); }
static void encrypted_to_in(uint32_t n) { for (uint32_t i = 0; i < n; i++) in[i] = out[i]; }

static void first_things(void)
{
    W(RST_MODE) = CCM_MODE;
    W(RST_MAXPACKETSIZE) = CCM_MAXPACKETSIZE;
    W(RST_ENABLE) = CCM_ENABLE;
    settings(0, 1);
    copy(in, rsp1, sizeof rsp1);
    set_up(ENCRYPT, 1);
    CCM_ENABLE = 0;
    CCM_TASKS_KSGEN = 1;
    pause_us(200);
    W(DISABLED_NOTHING) = CCM_EVENTS_ENDKSGEN | CCM_EVENTS_ENDCRYPT << 1;
    /* without the shortcut CRYPT waits for its own task */
    fill(out, 0xA5, sizeof out);
    set_up(ENCRYPT, 0);
    CCM_TASKS_KSGEN = 1;
    WAIT(CCM_EVENTS_ENDKSGEN);
    pause_us(200);
    W(NO_SHORT_ENDCRYPT) = CCM_EVENTS_ENDCRYPT | (uint32_t)(out[3] != 0xA5) << 1;
    CCM_TASKS_CRYPT = 1;
    WAIT(CCM_EVENTS_ENDCRYPT);
    W(TASK_ORDER) = ram(out, 5);
    /* times: TIMER3 COMPARE5 starts KSGEN through PPI 9 */
    ppi(6, A(CCM_EVENTS_ENDKSGEN), A(TIMER_TASKS_CAPTURE(TIMER4, 0u)));
    ppi(7, A(CCM_EVENTS_ENDCRYPT), A(TIMER_TASKS_CAPTURE(TIMER4, 1u)));
    settings(1, 1);
    copy(in, data1, sizeof data1);
    fill(out, 0xA5, sizeof out);
    set_up(ENCRYPT, 1);
    T_GO = now3() + US(50);
    ppi(9, A(TIMER_EVENTS_COMPARE(TIMER3, 5u)), A(CCM_TASKS_KSGEN));
    PPI_FORK(9) = A(TIMER_TASKS_CAPTURE(TIMER4, 2u));
    WAIT(CCM_EVENTS_ENDCRYPT);
    PPI_CHENCLR = 1u << 9;
    PPI_FORK(9) = 0;
    W(KEYSTREAM_TIME) = TIMER_CC(TIMER4, 0u) - TIMER_CC(TIMER4, 2u);
    W(ENCRYPT_TIME) = TIMER_CC(TIMER4, 1u) - TIMER_CC(TIMER4, 0u);
    W(ERROR_EVENT) = CCM_EVENTS_ERROR;
    encrypted_to_in(34);
    crypt(DECRYPT);
    W(DECRYPT_TIME) = TIMER_CC(TIMER4, 1u) - TIMER_CC(TIMER4, 0u);
}

static void sample(const uint8_t *packet, uint32_t n, uint32_t counter, uint32_t dir, uint32_t *enc, uint32_t *mic, uint32_t *dec)
{
    settings(counter, dir);
    copy(in, packet, 3u + n);
    crypt(ENCRYPT);
    *enc = ram(out, n + 4u);
    encrypted_to_in(3u + n + 4u);
    crypt(DECRYPT);
    *mic = CCM_MICSTATUS;
    *dec = ram(out, n);
}
static void samples(void)
{
    uint32_t e, m, d;
    sample(rsp1, 1, 0, 1, &e, &m, &d);
    W(ENC_RSP1_RAM) = e; W(DEC_RSP1_MIC) = m; W(DEC_RSP1_RAM) = d;
    W(ENC_RSP1_WORD) = word(in + 3);                  /* cipher octet and three of the MIC, to be read by eye */
    sample(rsp2, 1, 0, 0, &e, &m, &d);
    W(ENC_RSP2_RAM) = e; W(DEC_RSP2_MIC) = m; W(DEC_RSP2_RAM) = d;
    sample(data1, 27, 1, 1, &e, &m, &d);
    W(ENC_DATA1_RAM) = e; W(DEC_DATA1_MIC) = m; W(DEC_DATA1_RAM) = d;
    sample(data2, 27, 1, 0, &e, &m, &d);
    W(ENC_DATA2_RAM) = e; W(DEC_DATA2_MIC) = m; W(DEC_DATA2_RAM) = d;
}

static void load_data1(void)            /* data1 as it comes off the air, still encrypted, and its settings */
{
    settings(1, 1);
    for (uint32_t i = 0; i < 34; i++) in[i] = keep[i];
}
static void bad(void)
{
    settings(1, 1);
    copy(in, data1, sizeof data1);
    crypt(ENCRYPT);
    for (uint32_t i = 0; i < 34; i++) keep[i] = out[i];
    load_data1();
    in[10] ^= 0x04;
    crypt(DECRYPT);
    W(BAD_PAYLOAD_MIC) = CCM_MICSTATUS;
    W(BAD_ENDCRYPT) = CCM_EVENTS_ENDCRYPT;
    load_data1();
    in[0] ^= 0x1C;                                    /* NESN, SN and MD aren't protected: still good */
    crypt(DECRYPT);
    W(OTHER_SN_MIC) = CCM_MICSTATUS;
    load_data1();
    in[33] ^= 0x80;
    crypt(DECRYPT);
    W(BAD_MIC_MIC) = CCM_MICSTATUS;
    settings(1, 0);                                   /* direction 0, so that a bit 7 taken for the direction would show */
    copy(in, data2, sizeof data2);
    crypt(ENCRYPT);
    encrypted_to_in(34);
    cnf[20] |= 0x80;                                  /* bit 7 of the counter's last octet and octets 21 to 23 don't count: still good */
    cnf[21] = 0x12;
    cnf[22] = 0x34;
    cnf[23] = 0x56;
    crypt(DECRYPT);
    W(IGNORED_BITS_MIC) = CCM_MICSTATUS;
    load_data1();
    in[0] ^= 0x01;                                    /* LLID is protected */
    crypt(DECRYPT);
    W(BAD_LLID_MIC) = CCM_MICSTATUS;
    load_data1();
    cnf[16] = 2;
    crypt(DECRYPT);
    W(BAD_COUNTER_MIC) = CCM_MICSTATUS;
    load_data1();
    cnf[24] = 0;
    crypt(DECRYPT);
    W(BAD_DIRECTION_MIC) = CCM_MICSTATUS;
    load_data1();
    cnf[0] ^= 0x80;
    crypt(DECRYPT);
    W(BAD_KEY_MIC) = CCM_MICSTATUS;
}

static void lengths(void)
{
    uint32_t mic = 0, end = 0;
    settings(5, 1);
    in[0] = 0x0e; in[1] = 0; in[2] = 0;
    fill(in + 3, 0x77, 8);
    crypt(ENCRYPT);
    W(EMPTY_ENC_END) = CCM_EVENTS_ENDCRYPT;
    W(EMPTY_ENC_LENGTH) = out[0] | (uint32_t)out[1] << 8;
    W(EMPTY_ENC_GUARD) = word(out + 3);               /* no MIC is added to an empty packet */
    for (uint32_t n = 1; n <= 4; n++) {               /* too short to hold a MIC */
        in[1] = (uint8_t)n;
        crypt(DECRYPT);
        mic |= CCM_MICSTATUS << n;
        end |= CCM_EVENTS_ENDCRYPT << n;
    }
    W(SHORT_MIC) = mic;
    W(SHORT_END) = end;
    in[1] = 0;                                        /* an empty packet counts as good, and after four failures that shows */
    crypt(DECRYPT);
    W(EMPTY_DEC_MIC) = CCM_MICSTATUS;
    W(EMPTY_DEC_LENGTH) = out[0] | (uint32_t)out[1] << 8;

    settings(6, 0);                                   /* 251 octets: LENGTH mode extended */
    in[0] = 0x02; in[1] = 251; in[2] = 0;
    for (uint32_t i = 0; i < 251; i++) in[3 + i] = (uint8_t)(i * 7u + 1u);
    crypt(ENCRYPT | EXTENDED);
    W(LONG_ENC_RAM) = ram(out, 255);
    encrypted_to_in(258);
    crypt(DECRYPT | EXTENDED);
    W(LONG_DEC_MIC) = CCM_MICSTATUS;
    W(LONG_DEC_RAM) = ram(out, 251);
    in[0] = 0x02; in[1] = 60; in[2] = 0;              /* 60 octets with MAXPACKETSIZE 60; only 16 + 60 octets of scratch may be used */
    for (uint32_t i = 0; i < 60; i++) in[3 + i] = (uint8_t)(i * 5u + 2u);
    fill(out, 0xA5, sizeof out);
    fill(scratch, 0xA5, sizeof scratch);
    set_up(ENCRYPT | EXTENDED, 1);
    CCM_MAXPACKETSIZE = 60;
    CCM_TASKS_KSGEN = 1;
    WAIT(CCM_EVENTS_ENDCRYPT);
    W(MID_ENC_RAM) = ram(out, 64);
    encrypted_to_in(67);
    set_up(DECRYPT | EXTENDED, 1);
    CCM_MAXPACKETSIZE = 60;
    CCM_TASKS_KSGEN = 1;
    WAIT(CCM_EVENTS_ENDCRYPT);
    W(MID_DEC_MIC) = CCM_MICSTATUS;
    W(SCRATCH_GUARD) = word(scratch + 76);
    /* a packet counter that uses all 39 bits: 0x7BCDEF1234 */
    settings(0xCDEF1234u, 1);
    cnf[20] = 0x7B;
    copy(in, rsp1, sizeof rsp1);
    crypt(ENCRYPT);
    W(BIG_COUNTER_RAM) = ram(out, 5);
}

static void interrupts(void)
{
    CCM_INTENSET = 3;
    W(INT_SET) = CCM_INTENSET;
    CCM_INTENCLR = 1;
    W(INT_CLR) = CCM_INTENSET;
    CCM_INTENCLR = 3;
    settings(0, 1);
    copy(in, rsp1, sizeof rsp1);
    crypt(ENCRYPT);
    W(INT_LINE) = irq_scan(0x4000F000u, IRQ_CCM_AAR, 3);
    calls = 0;
    CCM_EVENTS_ENDCRYPT = 0;
    CCM_EVENTS_ENDKSGEN = 0;
    irq_unpend(IRQ_CCM_AAR);
    irqs_allowed();
    irq_on(IRQ_CCM_AAR);
    CCM_INTENSET = 2;
    fill(out, 0xA5, 16);
    set_up(ENCRYPT, 1);
    CCM_TASKS_KSGEN = 1;
    WAIT(calls);
    pause_us(5);
    W(INT_CALLS) = calls;
    CCM_INTENCLR = 2;
    irq_off(IRQ_CCM_AAR);
}

/* ---- with the RADIO. Packets on 2438 MHz, whitening start 16. S1INCL makes the radio leave the spare octet the CCM wants. */
static void link(uint32_t mode, uint32_t ramp)
{
    ble(mode, 2438, 16, 0xAA08192Bu, 0xC4C181u, ramp);
    RADIO_PCNF0 = P0(8, 1, 0, 1, mode == BLE_2M ? 1 : 0);
}
/* READY starts the key stream (fixed channel 24), ADDRESS the decryption (25); the answer is read in END's interrupt */
static void air_rx(uint32_t mode, uint32_t ccm_mode)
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
    link(mode, RU_FAST);
    fill(in, 0xA5, sizeof in);
    fill(out, 0xA5, sizeof out);
    set_up(ccm_mode, 0);
    clear_events();
    mic_at_end = 9;
    crypt_at_end = 9;
    ends = 0;
    PPI_CHENSET = 1u << 24 | 1u << 25;
    irq_unpend(IRQ_RADIO);
    RADIO_INTENSET = 1u << 3;
    irq_on(IRQ_RADIO);
    RADIO_PACKETPTR = PTR(in);
    RADIO_SHORTS = S_ONE;
    RADIO_TASKS_RXEN = 1;
    WAIT(ends);
    WAIT(RADIO_EVENTS_DISABLED);
    PPI_CHENCLR = 1u << 24 | 1u << 25;
    RADIO_INTENCLR = 1u << 3;
    irq_off(IRQ_RADIO);
}
/* ENDCRYPT (TIMER4 CC1) not later than END (TIMER4 CC4) */
#define IN_TIME ((int32_t)(T4_END - TIMER_CC(TIMER4, 1u)) >= 0 ? 1u : 0u)

static void with_radio(void)
{
    irqs_allowed();
    settings(1, 1);
    air_rx(BLE_1M, DECRYPT);                          /* data1, 27 octets and MIC */
    W(RX_1M_MIC) = mic_at_end;
    W(RX_1M_ENDCRYPT) = crypt_at_end;
    W(RX_1M_IN_TIME) = IN_TIME;
    W(RX_1M_RAM) = ram(out, 27);
    W(RX_1M_STATUS) = RADIO_CRCSTATUS;
    air_rx(BLE_1M, DECRYPT);                          /* a bad MIC under a good CRC */
    W(RX_BAD_MIC) = mic_at_end;
    W(RX_BAD_STATUS) = RADIO_CRCSTATUS;
    air_rx(BLE_2M, DECRYPT | RATE_2M);                /* data1 at 2M */
    W(RX_2M_MIC) = mic_at_end;
    W(RX_2M_IN_TIME) = IN_TIME;
    W(RX_2M_RAM) = ram(out, 27);
    settings(0, 1);
    air_rx(BLE_1M, DECRYPT);                          /* rsp1: one octet */
    W(RX_ONE_MIC) = mic_at_end;
    W(RX_ONE_IN_TIME) = IN_TIME;
    W(RX_ONE_RAM) = ram(out, 1);
    air_rx(BLE_1M, DECRYPT);                          /* an empty packet */
    W(RX_EMPTY_MIC) = mic_at_end;
    W(RX_EMPTY_LENGTH) = out[0] | (uint32_t)out[1] << 8;
    settings(6, 0);
    air_rx(BLE_1M, DECRYPT | EXTENDED);               /* 251 octets; the key stream had about 1 ms */
    W(RX_LONG_MIC) = mic_at_end;
    W(RX_LONG_IN_TIME) = IN_TIME;
    W(RX_LONG_RAM) = ram(out, 251);

    /* transmit: the radio reads OUTPTR's buffer while the CCM still fills it */
    settings(1, 1);
    link(BLE_1M, RU_FAST);
    copy(in, data1, sizeof data1);
    fill(out, 0xA5, sizeof out);
    set_up(ENCRYPT, 1);
    clear_events();
    PPI_CHENSET = 1u << 24;
    RADIO_PACKETPTR = PTR(out);
    RADIO_SHORTS = S_ONE;
    RADIO_TASKS_TXEN = 1;
    WAIT(RADIO_EVENTS_DISABLED);
    PPI_CHENCLR = 1u << 24;
    W(TX_ENDCRYPT) = CCM_EVENTS_ENDCRYPT;
    W(TX_RAM) = ram(out, 31);
    /* 2M: the key stream starts together with TXEN, 130 to 140 us ahead */
    link(BLE_2M, RU_DEFAULT);
    fill(out, 0xA5, sizeof out);
    set_up(ENCRYPT | RATE_2M, 1);
    clear_events();
    RADIO_PACKETPTR = PTR(out);
    RADIO_SHORTS = S_ONE;
    PPI_FORK(5) = A(CCM_TASKS_KSGEN);
    go_soon(A(RADIO_TASKS_TXEN));
    WAIT(RADIO_EVENTS_DISABLED);
    /* 251 octets at 1M, the same way */
    settings(6, 0);
    link(BLE_1M, RU_DEFAULT);
    in[0] = 0x02; in[1] = 251; in[2] = 0;
    for (uint32_t i = 0; i < 251; i++) in[3 + i] = (uint8_t)(i * 7u + 1u);
    fill(out, 0xA5, sizeof out);
    set_up(ENCRYPT | EXTENDED, 1);
    clear_events();
    RADIO_PACKETPTR = PTR(out);
    RADIO_SHORTS = S_ONE;
    go_soon(A(RADIO_TASKS_TXEN));
    WAIT(RADIO_EVENTS_DISABLED);
    PPI_CHENCLR = 1u << 5;
    PPI_FORK(5) = 0;
    W(TX_LONG_ENDCRYPT) = CCM_EVENTS_ENDCRYPT;
}

int main(void)
{
    number = 0;
    start_all();
    first_things();
    samples();
    bad();
    lengths();
    interrupts();
    with_radio();
    done();
    return 0;
}
