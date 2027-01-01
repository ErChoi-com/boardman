/* nRF52840 RADIO: the gap between packets. The gaps are measured on the air, by the partner (radio_tifs.expected.json); the words say that each packet was taken.
   (a) the radio keeps TIFS itself: default ramp-up, END to DISABLE and DISABLED to TXEN or RXEN.
   (b) as Zephyr's and NimBLE's link layers do: fast ramp-up, TIMER0 takes the time of END (fixed PPI channel 27) and its COMPARE0 starts TXEN (20) or RXEN (21). */
#include <stdint.h>
#define WORDS(X) \
    X(HW_1M_STATUS) X(HW_1M_IDS) X(HW_2M_STATUS) X(HW_2M_IDS) X(HW_200_STATUS) X(HW_EARLY_ID) X(HW_TXTX_END) X(HW_FAST_STATUS) \
    X(SW_1M_STATUS) X(SW_1M_IDS) X(SW_2M_STATUS) X(SW_2M_IDS) \
    X(TIMEOUT_AT) X(TIMEOUT_END) X(KEPT_STATUS) X(KEPT_ID) X(CUT_AT) X(CUT_END)
#include "nrf_test.h"
#include "nrf_air.h"

static volatile uint8_t out[16], in[300];
static uint32_t status, ids;

static void say(uint32_t id)            /* the next packet of ours */
{
    out[0] = 0x02;
    out[1] = 4;
    for (uint32_t i = 0; i < 4; i++) out[2 + i] = (uint8_t)(id + i);
}
static void note(uint32_t k)
{
    status |= RADIO_CRCSTATUS << k;
    ids |= (uint32_t)in[2] << (8u * k);
}

/* ---- (a) ours, theirs, ours, ... `n` of theirs, the last one is ours. The radio does all the timing. */
static void hardware(uint32_t mode, uint32_t ramp, uint32_t tifs, uint32_t id, uint32_t n)
{
    status = 0;
    ids = 0;
    ble(mode, 2402, 37, ADV_AA, ADV_CRC, ramp);
    RADIO_TIFS = tifs;
    say(id);
    clear_events();
    RADIO_PACKETPTR = PTR(out);
    RADIO_SHORTS = S_ONE | S_DISABLED_RXEN;
    RADIO_TASKS_TXEN = 1;
    for (uint32_t k = 0; k < n; k++) {
        WAIT(RADIO_EVENTS_DISABLED);                  /* ours is out, RXEN has followed */
        clear_events();
        fill(in, 0xA5, 16);
        RADIO_PACKETPTR = PTR(in);
        RADIO_SHORTS = S_ONE | S_DISABLED_TXEN;
        WAIT(RADIO_EVENTS_DISABLED);                  /* theirs is in, TXEN has followed */
        note(k);
        clear_events();
        say(id + 1u + k);
        RADIO_PACKETPTR = PTR(out);
        RADIO_SHORTS = S_ONE | (k + 1u < n ? S_DISABLED_RXEN : 0u);
    }
    WAIT(RADIO_EVENTS_DISABLED);
    RADIO_SHORTS = 0;
}

static void early(void)                 /* theirs begins 60 us after ours: the receiver isn't there yet. The next one, later, is heard. */
{
    ble(BLE_1M, 2402, 37, ADV_AA, ADV_CRC, RU_DEFAULT);
    RADIO_TIFS = 150;
    say(0x40);
    clear_events();
    RADIO_PACKETPTR = PTR(out);
    RADIO_SHORTS = S_ONE | S_DISABLED_RXEN;
    RADIO_TASKS_TXEN = 1;
    WAIT(RADIO_EVENTS_DISABLED);
    clear_events();
    fill(in, 0xA5, 16);
    RADIO_PACKETPTR = PTR(in);
    RADIO_SHORTS = S_ONE;
    WAIT(RADIO_EVENTS_DISABLED);
    W(HW_EARLY_ID) = in[2];
}

static void twice(void)                 /* two of ours in a row: TIFS holds between them too */
{
    ble(BLE_1M, 2402, 37, ADV_AA, ADV_CRC, RU_DEFAULT);
    RADIO_TIFS = 150;
    say(0x50);
    clear_events();
    RADIO_PACKETPTR = PTR(out);
    RADIO_SHORTS = S_ONE | S_DISABLED_TXEN;
    RADIO_TASKS_TXEN = 1;
    WAIT(RADIO_EVENTS_DISABLED);
    clear_events();
    say(0x51);
    RADIO_SHORTS = S_ONE;
    WAIT(RADIO_EVENTS_DISABLED);
    W(HW_TXTX_END) = RADIO_EVENTS_END;
}

/* ---- (b) Delays in ticks of 1/16 us, from the END event to TXEN/RXEN. Zephyr's measured figures (radio_nrf52840.h, fast ramp-up), in us:
   TXEN to first bit 40.9 (1M), 40.0 (2M); RXEN to listening 40.3; END event after the last bit: sent 0.6, received 9.4 (1M), 5.0 (2M). */
#define TX_AFTER_RX_1M 1595u            /* 150 - 9.4 - 40.9 = 99.7 us */
#define TX_AFTER_RX_2M 1680u            /* 150 - 5.0 - 40.0 = 105.0 us */
#define RX_AFTER_TX 1682u               /* 150 - 0.6 - 40.3 - 4 = 105.1 us: listening 4 us before the packet is due */
#define CH_TXEN (1u << 20)
#define CH_RXEN (1u << 21)
#define CH_DISABLE (1u << 22)
#define CH_ADDRESS (1u << 26)
#define CH_END (1u << 27)
#define T0_CC0 TIMER_CC(TIMER0, 0u)     /* TXEN or RXEN */
#define T0_CC1 TIMER_CC(TIMER0, 1u)     /* DISABLE; also catches ADDRESS through channel 26 */
#define T0_CC2 TIMER_CC(TIMER0, 2u)     /* catches END through channel 27 */
#define CH_ALL (CH_TXEN | CH_RXEN | CH_DISABLE | CH_ADDRESS | CH_END)

static void soft_first(uint32_t mode, uint32_t id)      /* ours goes out, then the receiver is set for 150 us later */
{
    ble(mode, 2402, 37, ADV_AA, ADV_CRC, RU_FAST);
    PPI_CHENCLR = CH_ALL;
    PPI_CHENSET = CH_END;
    say(id);
    clear_events();
    RADIO_PACKETPTR = PTR(out);
    RADIO_SHORTS = S_ONE;
    RADIO_TASKS_TXEN = 1;
}
static void soft_listen(void)
{
    WAIT(RADIO_EVENTS_END);
    PPI_CHENCLR = CH_TXEN;
    T0_CC0 = T0_CC2 + RX_AFTER_TX;
    PPI_CHENSET = CH_RXEN;
    WAIT(RADIO_EVENTS_DISABLED);
    clear_events();
    fill(in, 0xA5, 16);
    RADIO_PACKETPTR = PTR(in);
}
static void software(uint32_t mode, uint32_t id, uint32_t n)
{
    status = 0;
    ids = 0;
    soft_first(mode, id);
    for (uint32_t k = 0; k < n; k++) {
        soft_listen();
        WAIT(RADIO_EVENTS_END);
        PPI_CHENCLR = CH_RXEN;
        T0_CC0 = T0_CC2 + (mode == BLE_2M ? TX_AFTER_RX_2M : TX_AFTER_RX_1M);
        PPI_CHENSET = CH_TXEN;
        WAIT(RADIO_EVENTS_DISABLED);
        note(k);
        clear_events();
        say(id + 1u + k);
        RADIO_PACKETPTR = PTR(out);
    }
    WAIT(RADIO_EVENTS_DISABLED);
    PPI_CHENCLR = CH_ALL;
}

/* TIMER0 COMPARE1 closes the receiver through channel 22 when nothing comes. ADDRESS, captured into the same CC1 through channel 26, calls that off. */
static void window(uint32_t id, uint32_t us, uint32_t channels)
{
    soft_first(BLE_1M, id);
    WAIT(RADIO_EVENTS_END);
    T0_CC1 = T0_CC2 + US(us);
    PPI_CHENSET = channels;
    soft_listen();
    WAIT(RADIO_EVENTS_DISABLED);
    PPI_CHENCLR = CH_ALL;
}

int main(void)
{
    start_all();
    timer16(TIMER0);
    hardware(BLE_1M, RU_DEFAULT, 150, 0x10, 3);
    W(HW_1M_STATUS) = status;
    W(HW_1M_IDS) = ids;
    hardware(BLE_2M, RU_DEFAULT, 150, 0x20, 3);
    W(HW_2M_STATUS) = status;
    W(HW_2M_IDS) = ids;
    hardware(BLE_1M, RU_DEFAULT, 200, 0x30, 1);
    W(HW_200_STATUS) = status;
    early();
    twice();
    hardware(BLE_1M, RU_FAST, 150, 0x60, 1);          /* fast ramp-up: TIFS is not kept */
    W(HW_FAST_STATUS) = status;
    software(BLE_1M, 0x70, 3);
    W(SW_1M_STATUS) = status;
    W(SW_1M_IDS) = ids;
    software(BLE_2M, 0x80, 3);
    W(SW_2M_STATUS) = status;
    W(SW_2M_IDS) = ids;

    {
        uint32_t end;
        window(0x90, 300, CH_DISABLE);                /* no packet comes */
        end = T_END;
        W(TIMEOUT_AT) = T_DISABLED - end;
        W(TIMEOUT_END) = RADIO_EVENTS_END;
    }
    window(0x91, 230, CH_DISABLE | CH_ADDRESS);       /* ADDRESS comes at about 200 us, the limit was 230: the packet is kept */
    W(KEPT_STATUS) = RADIO_CRCSTATUS;
    W(KEPT_ID) = in[2];
    {
        uint32_t end;
        window(0x92, 230, CH_DISABLE);                /* the same without channel 26: cut off in the middle */
        end = T_END;
        W(CUT_AT) = T_DISABLED - end;
        W(CUT_END) = RADIO_EVENTS_END;
    }
    done();
    return 0;
}
