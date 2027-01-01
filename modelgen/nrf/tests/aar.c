/* nRF52840 AAR: resolving a private address against a list of keys, alone and while the packet is still coming in. Sample: Core specification Vol 3 Part H D.7,
   IRK ec0234a3 57c8ad05 341010a6 0a397d9b, address 70:81:94:0D:FB:AA. ADDRPTR is set as link layers do: the address stands 3 octets after it, behind
   header, LENGTH and the spare octet. Times in ticks of 1/16 us. */
#include <stdint.h>
#define WORDS(X) \
    X(RST_ENABLE) X(DISABLED_NOTHING) X(ONE_EVENTS) X(ONE_STATUS) X(NONE_EVENTS) X(HASH_EVENTS) X(RANDOM_EVENTS) \
    X(THIRD_EVENTS) X(THIRD_STATUS) X(LAST_EVENTS) X(LAST_STATUS) X(BEYOND_EVENTS) X(TWICE_STATUS) X(OFFSET_EVENTS) X(TYPE_EVENTS) \
    X(TIME_1) X(TIME_8) X(TIME_8_FIRST) X(TIME_16) X(TIME_GROWS) X(STOP_EVENTS) X(AFTER_STOP_EVENTS) \
    X(INT_SET) X(INT_CLR) X(INT_LINE_GOOD) X(INT_LINE_BAD) X(INT_CALLS) \
    X(SHARE_CCM_RESOLVED) X(SHARE_CCM_RAM) X(SHARE_BACK_EVENTS) X(SHARE_BACK_STATUS) \
    X(AIR_EVENTS) X(AIR_STATUS) X(AIR_TIME) X(AIR_BEFORE_END) X(AIR_CRC) X(AIR_PLAIN_EVENTS) X(AIR_PLAIN_STATUS) X(AIR_OTHER_EVENTS)
/* nrf_test.h declares every handler as a weak alias, which can't be defined again in the same file: give its declaration another name */
void IRQ15_Handler(void);
#define IRQ15_Handler(x) spare_irq15_(x)
#include "nrf_test.h"
#undef IRQ15_Handler
#include "nrf_air.h"

static const uint8_t irk[] = {0xec, 0x02, 0x34, 0xa3, 0x57, 0xc8, 0xad, 0x05, 0x34, 0x10, 0x10, 0xa6, 0x0a, 0x39, 0x7d, 0x9b};
static const uint8_t address[] = {0xaa, 0xfb, 0x0d, 0x94, 0x81, 0x70};
static volatile uint8_t keys[256], packet[264], scratch[16], mark[8];
static volatile uint32_t calls;
static uint32_t number;

void IRQ15_Handler(void)
{
    if (AAR_EVENTS_END) {
        AAR_EVENTS_END = 0;
        (void)AAR_EVENTS_END;
        calls++;
    }
}

static void list(int right, int right2)     /* 16 keys; only those with these numbers are the right one */
{
    for (int n = 0; n < 16; n++)
        for (uint32_t i = 0; i < 16; i++) keys[(uint32_t)n * 16u + i] = (uint8_t)(n == right || n == right2 ? irk[i] : (uint32_t)n * 16u + i);
}
static void set_up(uint32_t n, uint32_t addrptr)
{
    AAR_ENABLE = 3;
    AAR_NIRK = n;
    AAR_IRKPTR = PTR(keys);
    AAR_ADDRPTR = addrptr;
    AAR_SCRATCHPTR = PTR(scratch);
    AAR_EVENTS_END = 0;
    AAR_EVENTS_RESOLVED = 0;
    AAR_EVENTS_NOTRESOLVED = 0;
}
#define EVENTS (AAR_EVENTS_END | AAR_EVENTS_RESOLVED << 1 | AAR_EVENTS_NOTRESOLVED << 2)
static uint32_t run(uint32_t n)
{
    set_up(n, PTR(packet));
    AAR_TASKS_START = 1;
    WAIT(AAR_EVENTS_END);
    pause_us(2);
    return EVENTS;
}
static void sample(void)
{
    packet[0] = 0x40; packet[1] = 6; packet[2] = 0;
    copy(packet + 3, address, 6);
}
/* from START (TIMER3 COMPARE5 through PPI 9) to END, both caught in TIMER4 */
static uint32_t timed(uint32_t n)
{
    set_up(n, PTR(packet));
    T_GO = now3() + US(30);
    ppi(9, A(TIMER_EVENTS_COMPARE(TIMER3, 5u)), A(AAR_TASKS_START));
    PPI_FORK(9) = A(TIMER_TASKS_CAPTURE(TIMER4, 2u));
    WAIT(AAR_EVENTS_END);
    PPI_CHENCLR = 1u << 9;
    PPI_FORK(9) = 0;
    return TIMER_CC(TIMER4, 0u) - TIMER_CC(TIMER4, 2u);
}

static void resolving(void)
{
    W(RST_ENABLE) = AAR_ENABLE;
    fill(packet, 0, sizeof packet);
    list(0, 0);
    sample();
    set_up(1, PTR(packet));
    AAR_ENABLE = 0;
    AAR_TASKS_START = 1;
    pause_us(200);
    W(DISABLED_NOTHING) = EVENTS;
    W(ONE_EVENTS) = run(1);
    W(ONE_STATUS) = AAR_STATUS;
    list(-1, -1);
    W(NONE_EVENTS) = run(16);
    list(0, 0);
    packet[3] ^= 1;                                   /* hash off by one bit */
    W(HASH_EVENTS) = run(1);
    sample();
    packet[7] ^= 1;                                   /* random part off by one bit */
    W(RANDOM_EVENTS) = run(1);
    sample();
    list(2, 2);
    W(THIRD_EVENTS) = run(4);
    W(THIRD_STATUS) = AAR_STATUS;
    list(15, 15);
    W(LAST_EVENTS) = run(16);
    W(LAST_STATUS) = AAR_STATUS;
    list(3, 3);
    W(BEYOND_EVENTS) = run(3);                        /* the right key is the fourth, only three may be tried */
    list(1, 3);
    (void)run(5);
    W(TWICE_STATUS) = AAR_STATUS;                     /* stops at the first that fits */
    list(0, 0);
    set_up(1, PTR(packet) + 1u);                      /* the address isn't where the AAR looks */
    AAR_TASKS_START = 1;
    WAIT(AAR_EVENTS_END);
    pause_us(2);
    W(OFFSET_EVENTS) = EVENTS;
    /* an address whose top two bits are 11 but whose hash fits its random part: F0:81:94 */
    packet[3] = 0x6e; packet[4] = 0x5e; packet[5] = 0xfc;
    packet[6] = 0x94; packet[7] = 0x81; packet[8] = 0xf0;
    W(TYPE_EVENTS) = run(1);
}

static void times(void)
{
    uint32_t one;
    ppi(6, A(AAR_EVENTS_END), A(TIMER_TASKS_CAPTURE(TIMER4, 0u)));
    sample();
    list(-1, -1);
    one = timed(1);
    W(TIME_1) = one;
    W(TIME_8) = timed(8);
    W(TIME_16) = timed(16);
    W(TIME_GROWS) = W(TIME_16) > one;
    list(0, 0);
    W(TIME_8_FIRST) = timed(8);                       /* found at once: the other seven aren't tried */
    /* STOP on the way, then a run that must work */
    list(15, 15);
    set_up(16, PTR(packet));
    AAR_TASKS_START = 1;
    AAR_TASKS_STOP = 1;
    pause_us(200);
    W(STOP_EVENTS) = EVENTS;
    W(AFTER_STOP_EVENTS) = run(16);
}

static void interrupts(void)
{
    AAR_INTENSET = 7;
    W(INT_SET) = AAR_INTENSET;
    AAR_INTENCLR = 2;
    W(INT_CLR) = AAR_INTENSET;
    AAR_INTENCLR = 7;
    sample();
    list(0, 0);
    (void)run(1);
    W(INT_LINE_GOOD) = irq_scan(0x4000F000u, IRQ_CCM_AAR, 7);
    list(-1, -1);
    (void)run(1);
    W(INT_LINE_BAD) = irq_scan(0x4000F000u, IRQ_CCM_AAR, 7);
    calls = 0;
    set_up(1, PTR(packet));
    irq_unpend(IRQ_CCM_AAR);
    irqs_allowed();
    irq_on(IRQ_CCM_AAR);
    AAR_INTENSET = 1;
    AAR_TASKS_START = 1;
    WAIT(calls);
    pause_us(5);
    W(INT_CALLS) = calls;
    AAR_INTENCLR = 1;
    irq_off(IRQ_CCM_AAR);
}

/* one base address, one interrupt, one start task: ENABLE says which block it is */
static volatile uint8_t cnf[36], clear[8], cipher[16], ccm_scratch[48];
static void sharing(void)
{
    static const uint8_t key[] = {0x99, 0xad, 0x1b, 0x52, 0x26, 0xa3, 0x7e, 0x3e, 0x05, 0x8e, 0x3b, 0x8e, 0x27, 0xc2, 0xc6, 0x66};
    static const uint8_t iv[] = {0x24, 0xab, 0xdc, 0xba, 0xbe, 0xba, 0xaf, 0xde};
    sample();
    list(4, 4);
    (void)run(8);
    fill(cnf, 0, sizeof cnf);
    copy(cnf, key, 16);
    cnf[24] = 1;
    copy(cnf + 25, iv, 8);
    clear[0] = 0x0f; clear[1] = 1; clear[2] = 0; clear[3] = 0x06;
    fill(cipher, 0xA5, sizeof cipher);
    AAR_ENABLE = 0;
    CCM_ENABLE = 2;
    CCM_MODE = 0;
    CCM_CNFPTR = PTR(cnf);
    CCM_INPTR = PTR(clear);
    CCM_OUTPTR = PTR(cipher);
    CCM_SCRATCHPTR = PTR(ccm_scratch);
    CCM_SHORTS = 0;
    CCM_EVENTS_ENDKSGEN = 0;
    CCM_EVENTS_ENDCRYPT = 0;
    CCM_EVENTS_ERROR = 0;
    CCM_TASKS_KSGEN = 1;                              /* the same address as the AAR's START */
    WAIT(CCM_EVENTS_ENDKSGEN);
    pause_us(200);
    W(SHARE_CCM_RESOLVED) = AAR_EVENTS_RESOLVED;      /* the same address as ENDCRYPT: nothing was encrypted or resolved yet */
    CCM_TASKS_CRYPT = 1;
    WAIT(CCM_EVENTS_ENDCRYPT);
    cipher[2] = 0;
    W(SHARE_CCM_RAM) = fnv(cipher, 8);
    CCM_ENABLE = 0;
    W(SHARE_BACK_EVENTS) = run(8);
    W(SHARE_BACK_STATUS) = AAR_STATUS;
}

/* RADIO BCMATCH starts the AAR through the fixed channel 23 when 64 bits after the access address are in: header and sender's address */
static void air(uint32_t s1incl)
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
    ble(BLE_1M, 2426, 38, ADV_AA, ADV_CRC, RU_FAST);
    RADIO_PCNF0 = P0(8, 1, 0, s1incl, 0);
    fill(packet, 0xA5, sizeof packet);
    /* without the spare octet in RAM the address is 2 octets into the packet, so ADDRPTR points one octet before it */
    set_up(3, s1incl ? PTR(packet) : PTR(packet + 1) - 1u);
    clear_events();
    RADIO_BCC = 64;
    PPI_CHENSET = 1u << 23;
    RADIO_PACKETPTR = s1incl ? PTR(packet) : PTR(packet + 1);
    RADIO_SHORTS = S_ONE | S_ADDRESS_BCSTART;
    RADIO_TASKS_RXEN = 1;
    WAIT(RADIO_EVENTS_DISABLED);
    PPI_CHENCLR = 1u << 23;
}
static void on_the_fly(void)
{
    ppi(7, A(RADIO_EVENTS_BCMATCH), A(TIMER_TASKS_CAPTURE(TIMER4, 2u)));
    list(1, 1);
    air(1);
    W(AIR_EVENTS) = EVENTS;
    W(AIR_STATUS) = AAR_STATUS;
    W(AIR_TIME) = TIMER_CC(TIMER4, 0u) - TIMER_CC(TIMER4, 2u);
    W(AIR_BEFORE_END) = (int32_t)(T4_END - TIMER_CC(TIMER4, 0u)) > 0 ? 1u : 0u;
    W(AIR_CRC) = RADIO_CRCSTATUS;
    list(2, 2);
    air(0);
    W(AIR_PLAIN_EVENTS) = EVENTS;
    W(AIR_PLAIN_STATUS) = AAR_STATUS;
    air(1);                                           /* somebody else's address */
    W(AIR_OTHER_EVENTS) = EVENTS;
}

int main(void)
{
    number = 0;
    start_all();
    resolving();
    times();
    interrupts();
    sharing();
    on_the_fly();
    done();
    return 0;
}
