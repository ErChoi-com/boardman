/* A USB HID device on a bare STM32F072 whose input report (LEN bytes) goes out in packets of 8, each byte the report's number plus its place.
   Registers and buffers by RM0091 chapter 30; no library, and nothing of boardman's. */
#include <stdint.h>
#define R(a) (*(volatile uint32_t *)(a))
#define EP(n) (*(volatile uint16_t *)(0x40005C00 + 4 * (n)))
#define USB(o) (*(volatile uint16_t *)(0x40005C00 + (o)))
#define PMA(o) (*(volatile uint16_t *)(0x40006000 + (o)))
enum { CNTR = 0x40, ISTR = 0x44, DADDR = 0x4C, BTABLE = 0x50, BCDR = 0x58, TX0 = 0x40, RX0 = 0x80, TX1 = 0xC0 };
extern uint32_t _estack;

static const uint8_t device[] = {18, 1, 0, 2, 0, 0, 0, 64, 0xFE, 0xCA, 1, 0, 0, 1, 0, 0, 0, 1};
static const uint8_t report[] = {0x06, 0x00, 0xFF, 0x09, 1, 0xA1, 1, 0x15, 0, 0x26, 0xFF, 0, 0x75, 8, 0x95, LEN, 0x09, 1, 0x81, 2, 0xC0};
static const uint8_t config[] = {9, 2, 34, 0, 1, 1, 0, 0x80, 50, 9, 4, 0, 0, 1, 3, 0, 0, 0, 9, 0x21, 0x11, 1, 0, 1, 0x22, sizeof report, 0, 7, 5, 0x81, 3, 8, 0, 1};
static const uint8_t *next;
static int left = -1, address, number, sent;

static void state(int n, int shift, int want)       /* the STAT bits change where 1 is written */
{
    uint16_t e = EP(n);
    EP(n) = (e & 0x070F) | 0x8080 | (((e >> shift & 3) ^ want) << shift);
}
static void put(int n, int at, int length)          /* next[0..length) into the packet memory, and go */
{
    for (int i = 0; i < length; i += 2) PMA(at + i) = next[i] | (i + 1 < length ? next[i + 1] << 8 : 0);
    PMA(8 * n + 2) = length; next += length; state(n, 4, 3);
}
static void send0(void)
{
    int length = left > 64 ? 64 : left;
    left = length == 64 && left > 64 ? left - 64 : -1;
    put(0, TX0, length);
}
static void send1(void)
{
    static uint8_t all[LEN];
    int length = LEN - sent > 8 ? 8 : LEN - sent;
    for (int i = 0; i < LEN; i++) all[i] = number + i;
    next = all + sent; put(1, TX1, length);
    sent += length;
    if (sent == LEN) { sent = 0; number++; }
}
static void setup(void)
{
    uint16_t request = PMA(RX0), value = PMA(RX0 + 2), index = PMA(RX0 + 6);
    int length = 0;
    next = device;
    if (request == 0x0680) { next = value >> 8 == 1 ? device : config; length = value >> 8 == 1 ? sizeof device : value >> 8 == 2 ? sizeof config : 0; }
    if (request == 0x0681) { next = report; length = sizeof report; }
    if (request == 0x0500) address = value;
    left = length < index ? length : index;
    send0();
    if (request == 0x0900) {                        /* SET_CONFIGURATION: the report's endpoint starts */
        PMA(8) = TX1; EP(1) = 0x0601; send1();
    }
}
void Reset_Handler(void)
{
    left = -1; address = number = sent = 0;
    R(0x40021034) |= 1 << 16; while (!(R(0x40021034) & 1 << 17)) { }        /* HSI48 */
    R(0x4002101C) |= 1 << 23;
    USB(CNTR) = 1; USB(CNTR) = 0; USB(ISTR) = 0; USB(BCDR) = 0x8000;
    for (;;) {
        uint16_t now = USB(ISTR);
        if (now & 0x0400) {                         /* the bus's reset */
            USB(ISTR) = (uint16_t)~0x0400; USB(BTABLE) = 0;
            PMA(0) = TX0; PMA(2) = 0; PMA(4) = RX0; PMA(6) = 0x8400;
            EP(0) = 0x0200; state(0, 12, 3); state(0, 4, 2); USB(DADDR) = 0x80;
        }
        if (!(now & 0x8000)) continue;
        int n = now & 15;
        uint16_t e = EP(n);
        if (e & 0x8000) {
            EP(n) = e & 0x070F & 0x7FFF | 0x0080;
            if (e & 0x0800) setup();
            state(n, 12, 3);
        }
        if (e & 0x0080) {
            EP(n) = e & 0x070F | 0x8000;
            if (n) send1();
            else if (address) { USB(DADDR) = 0x80 | address; address = 0; }
            else if (left > 0) send0();
        }
    }
}
__attribute__((section(".isr_vector"), used)) const void *vectors[48] = {&_estack, Reset_Handler};
