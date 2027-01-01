/* nRF52840 RADIO, Bluetooth LE Coded PHY: only what the manual and the specification settle. Packet: the specification's reference packet (Vol 6 Part C 2.1).
   Ramp-up, disable and receive delays on Coded aren't in the manual and aren't checked. The partner's bytes leave out CI and the TERM fields. */
#include <stdint.h>
#define WORDS(X) \
    X(S8_TIME) X(S8_PHYEND) X(S2_TIME) X(S2_PHYEND) \
    X(RX8_STATUS) X(RX8_RAM) X(RX8_RATE) X(RX2_STATUS) X(RX2_RAM) X(RX2_RATE) X(RX8_IN_500K_STATUS) X(RX8_IN_500K_RATE)
#include "nrf_test.h"
#include "nrf_air.h"

static const uint8_t reference[] = {0x00, 0x03, 0x42, 0x4c, 0x45};
static volatile uint8_t buf[300], mark[8];

static void coded(uint32_t mode)
{
    ble(mode, 2402, 37, ADV_AA, ADV_CRC, RU_FAST);
    RADIO_PCNF0 = P0(8, 1, 0, 0, 3) | 2u << 22 | 3u << 29;    /* long preamble, CILEN 2, TERMLEN 3 */
}
static void send(uint32_t mode)
{
    coded(mode);
    copy(buf, reference, sizeof reference);
    clear_events();
    RADIO_PACKETPTR = PTR(buf);
    RADIO_SHORTS = S_READY_START | S_PHYEND_DISABLE;
    RADIO_TASKS_TXEN = 1;
    WAIT(RADIO_EVENTS_DISABLED);
}
static void receive(uint32_t mode, uint32_t id)
{
    ble(BLE_1M, 2402, 37, ADV_AA, ADV_CRC, RU_FAST);
    mark[0] = 0x02;
    mark[1] = 1;
    mark[2] = (uint8_t)id;
    clear_events();
    RADIO_PACKETPTR = PTR(mark);
    RADIO_SHORTS = S_ONE;
    RADIO_TASKS_TXEN = 1;
    WAIT(RADIO_EVENTS_DISABLED);
    coded(mode);
    fill(buf, 0xA5, 32);
    clear_events();
    RADIO_PACKETPTR = PTR(buf);
    RADIO_SHORTS = S_READY_START;
    RADIO_TASKS_RXEN = 1;
    WAIT(RADIO_EVENTS_END);
    pause_us(50);
}
static void off(void)
{
    RADIO_EVENTS_DISABLED = 0;
    RADIO_TASKS_DISABLE = 1;
    WAIT(RADIO_EVENTS_DISABLED);
}

int main(void)
{
    start_all();
    ppi(6, A(RADIO_EVENTS_PHYEND), A(TIMER_TASKS_CAPTURE(TIMER3, 3u)));       /* PHYEND in place of END */
    PPI_CHENCLR = 1u << 3;
    send(BLE_LR125K);
    W(S8_TIME) = T_END - T_READY;
    W(S8_PHYEND) = RADIO_EVENTS_PHYEND;
    send(BLE_LR500K);
    W(S2_TIME) = T_END - T_READY;
    W(S2_PHYEND) = RADIO_EVENTS_PHYEND;
    receive(BLE_LR125K, 1);
    W(RX8_STATUS) = RADIO_CRCSTATUS;
    W(RX8_RAM) = fnv(buf, 5);
    W(RX8_RATE) = RADIO_PDUSTAT >> 1 & 3u;
    off();
    receive(BLE_LR125K, 2);                           /* the receiver finds the rate by itself */
    W(RX2_STATUS) = RADIO_CRCSTATUS;
    W(RX2_RAM) = fnv(buf, 5);
    W(RX2_RATE) = RADIO_PDUSTAT >> 1 & 3u;
    off();
    receive(BLE_LR500K, 3);
    W(RX8_IN_500K_STATUS) = RADIO_CRCSTATUS;
    W(RX8_IN_500K_RATE) = RADIO_PDUSTAT >> 1 & 3u;
    off();
    done();
    return 0;
}
