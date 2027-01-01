/* USBD of the nRF52840, from the product specification's chapter USBD. The host is the partner in the JSON's `usb` list (CONTRACT.md, "USB partner").
   A vendor request 0x40 <step> 0 0 0 0 0 0 tells this program what to set up; it does so before it lets the status stage through, so the host's next token always meets a known state.
   Erratum 187 and 171 (undocumented writes before ENABLE) concern a start after a soft reset or new firmware and sleeping while the module powers up: start this run from power-on.
   Erratum 199: no task is sent while a DMA transfer runs. */
#define WORDS(X) X(BEFORE_ENABLE) X(READY_CAUSE) X(READY_CLEARED) X(RESET_EPINEN) X(RESET_EPOUTEN) X(RESET_STATE) X(NOTHING_BEFORE_PULLUP) \
    X(BUS_RESETS) X(SETUP_LOW) X(SETUP_HIGH) X(EP0IN_EPSTATUS) X(EP0IN_EPSTATUS_CLEARED) X(EP0IN_AMOUNT) X(SETADDR_EP0SETUP) X(ADDRESS) X(LONG_READ_DONE) X(SHORT_READ_DONE) \
    X(EP0OUT_EPSTATUS) X(EP0OUT_SIZE) X(EP0OUT_AMOUNT) X(EP0OUT_DATA) X(EP0OUT_SHORTS_DATA) X(EP0OUT_LONG_SUM) \
    X(EPIN1_DATASTATUS) X(EPIN1_DATASTATUS_CLEARED) X(EPIN1_AMOUNT) X(EPDATA_BITS) X(EPDATA_IN) X(EPDATA_OUT) \
    X(EPOUT1_SIZE) X(EPOUT1_EPSTATUS) X(EPOUT1_AMOUNT) X(EPOUT1_DATA0) X(EPOUT1_DATA1) X(EPOUT1_GUARD) X(EPOUT1_SIZE2) X(EPOUT1_DATA2) \
    X(HALTED_IN1_BEFORE) X(HALTED_IN1) X(HALTED_IN1_AFTER) X(HALTED_OUT2) X(TOGGLE_DATA0) X(TOGGLE_DATA1) \
    X(SOF_GAP_US) X(FRAMES) X(SUSPEND_CAUSE) X(SUSPEND_US) X(SUSPEND_SOFS) X(LOWPOWER_SET) X(RESUME_CAUSE) X(WAKEUP_CAUSE) X(CAUSES_CLEARED) \
    X(AGAIN_ADDRESS) X(AGAIN_EPINEN) X(AGAIN_EPOUTEN) X(AGAIN_HALTED) X(SETUPS) X(INT_BITS) X(HANDLER_BEFORE) X(HANDLER_RUNS) X(ENABLE_OFF) X(FINISHED)
#include "nrf_test.h"
/* ---- helpers, the same text in every file of this set so that each compiles alone ---- */
#define CLK   0x40000000u
#define PPI   0x4001F000u
#define TMR   0x4001A000u   /* TIMER3: free running, 16 MHz, 32 bits; CC[5] is read by the CPU, CC[0..4] are captured over PPI */
#define CNT   0x4001B000u   /* TIMER4: counts one event; compare 0 and 1 mark its n1-th and n2-th */
#define GPIO(p) (0x50000000u + 0x300u * ((p) / 32u))
#define OUTSET(p) R32(GPIO(p) + 0x508u) = 1u << ((p) % 32u)
#define OUTCLR(p) R32(GPIO(p) + 0x50Cu) = 1u << ((p) % 32u)
#define PIN_IN(p) ((R32(GPIO(p) + 0x510u) >> ((p) % 32u)) & 1u)
#define PIN_CNF(p) R32(GPIO(p) + 0x700u + 4u * ((p) % 32u))   /* DIR 0, INPUT 1 (1 = off), PULL 3:2 (1 down, 3 up), DRIVE 10:8 (6 = S0D1), SENSE 17:16 (2 high, 3 low) */
#define CAPTURE(n) (TMR + 0x40u + 4u * (n))
#define CC(n) R32(TMR + 0x540u + 4u * (n))
static inline void hfxo_on(void) { R32(CLK + 0x100u) = 0; R32(CLK) = 1; WAIT(R32(CLK + 0x100u)); }
static inline void clock_on(void)
{
    R32(TMR + 0x004u) = 1; R32(TMR + 0x504u) = 0; R32(TMR + 0x508u) = 3; R32(TMR + 0x510u) = 0; R32(TMR + 0x00Cu) = 1; R32(TMR) = 1;
}
static inline uint32_t now(void) { R32(CAPTURE(5)) = 1; return CC(5); }
static inline void sleep_us(uint32_t us) { uint32_t t = now(); while (now() - t < us * 16u) { } }
static inline uint32_t in_us(uint32_t ticks) { return (ticks + 8u) / 16u; }
static inline void ppi(uint32_t ch, uint32_t event, uint32_t task)
{
    R32(PPI + 0x510u + 8u * ch) = event; R32(PPI + 0x514u + 8u * ch) = task; R32(PPI + 0x504u) = 1u << ch;
}
static inline void ppi_off(uint32_t ch) { R32(PPI + 0x508u) = 1u << ch; }
/* Count `event` from now on; CC[3] and CC[4] get the time of its n1-th and n2-th occurrence. PPI channels 14 to 16. */
static inline void count_from_here(uint32_t event, uint32_t n1, uint32_t n2)
{
    ppi_off(14);
    R32(CNT + 0x004u) = 1; R32(CNT + 0x504u) = 1; R32(CNT + 0x508u) = 3; R32(CNT + 0x00Cu) = 1;
    R32(CNT + 0x540u) = n1; R32(CNT + 0x544u) = n2; R32(CNT + 0x140u) = 0; R32(CNT + 0x144u) = 0; R32(CNT) = 1;
    ppi(15, CNT + 0x140u, CAPTURE(3)); ppi(16, CNT + 0x144u, CAPTURE(4)); ppi(14, event, CNT + 0x008u);
}
static inline uint32_t counted(void) { R32(CNT + 0x054u) = 1; return R32(CNT + 0x554u); }
static inline uint32_t count_reached_2(void) { return R32(CNT + 0x144u); }
static inline uint32_t count_gap(void) { return CC(4) - CC(3); }
/* For each bit whose event is set now: INTENSET alone makes the interrupt pending, INTENCLR ends that, and both read the mask. Returns the bits for which all held. */
static inline uint32_t int_bits(uint32_t base, int irq, uint32_t bits)
{
    uint32_t good = 0;
    irq_off(irq); R32(base + 0x308u) = 0xFFFFFFFFu;
    for (uint32_t b = 0; b < 32; b++) {
        uint32_t m = 1u << b, on = 0, off = 0;
        if (!(bits & m)) continue;
        (void)R32(base + 0x304u); irq_unpend(irq);
        R32(base + 0x304u) = m;
        uint32_t ok = R32(base + 0x304u) == m && R32(base + 0x308u) == m;
        for (int i = 0; i < 40; i++) on |= irq_pending(irq);
        R32(base + 0x308u) = m;
        ok = ok && R32(base + 0x304u) == 0;
        irq_unpend(irq);
        for (int i = 0; i < 40; i++) off |= irq_pending(irq);
        if (ok && on && !off) good |= m;
    }
    return good;
}
/* Vectors in RAM: nrf_test.h's weak IRQ<n>_Handler can't be defined a second time in the file that includes it. index 3 is HardFault, 16 + n is interrupt n. */
static inline void set_vector(uint32_t index, void (*handler)(void))
{
    static volatile uint32_t table[64] __attribute__((aligned(256)));
    if (R32(0xE000ED08u) != (uint32_t)(uintptr_t)table) {
        for (uint32_t i = 0; i < 64; i++) table[i] = R32(4u * i);
        __asm volatile("dsb"); R32(0xE000ED08u) = (uint32_t)(uintptr_t)table; __asm volatile("dsb\n isb");
    }
    table[index] = (uint32_t)(uintptr_t)handler; __asm volatile("dsb");
}
/* ---- end of helpers ---- */
#define USB 0x40027000u
#define T_STARTEPIN(n)  R32(USB + 0x004u + 4u * (n))
#define T_STARTEPOUT(n) R32(USB + 0x028u + 4u * (n))
#define T_EP0RCVOUT R32(USB + 0x04Cu)
#define T_EP0STATUS R32(USB + 0x050u)
#define T_EP0STALL  R32(USB + 0x054u)
#define EVENT(bit)  R32(USB + 0x100u + 4u * (bit))      /* an event's interrupt bit is its place in the list of events */
enum { USBRESET = 0, STARTED = 1, ENDEPIN0 = 2, ENDEPIN1 = 3, EP0DATADONE = 10, ENDEPOUT0 = 12, ENDEPOUT1 = 13, SOF = 21, USBEVENT = 22, EP0SETUP = 23, EPDATA = 24 };
#define SHORTS      R32(USB + 0x200u)
#define EVENTCAUSE  R32(USB + 0x400u)
#define HALTED_IN(n)  R32(USB + 0x420u + 4u * (n))
#define HALTED_OUT(n) R32(USB + 0x444u + 4u * (n))
#define EPSTATUS    R32(USB + 0x468u)
#define EPDATASTATUS R32(USB + 0x46Cu)
#define USBADDR     R32(USB + 0x470u)
#define SETUP_BYTE(n) (R32(USB + 0x480u + 4u * (n)) & 0xFFu)
#define SIZE_EPOUT(n) R32(USB + 0x4A0u + 4u * (n))
#define ENABLE      R32(USB + 0x500u)
#define USBPULLUP   R32(USB + 0x504u)
#define DTOGGLE     R32(USB + 0x50Cu)
#define EPINEN      R32(USB + 0x510u)
#define EPOUTEN     R32(USB + 0x514u)
#define EPSTALL     R32(USB + 0x518u)
#define FRAMECNTR   R32(USB + 0x520u)
#define LOWPOWER    R32(USB + 0x52Cu)
#define EPIN_PTR(n)    R32(USB + 0x600u + 0x14u * (n))
#define EPIN_MAXCNT(n) R32(USB + 0x604u + 0x14u * (n))
#define EPIN_AMOUNT(n) R32(USB + 0x608u + 0x14u * (n))
#define EPOUT_PTR(n)    R32(USB + 0x700u + 0x14u * (n))
#define EPOUT_MAXCNT(n) R32(USB + 0x704u + 0x14u * (n))
#define EPOUT_AMOUNT(n) R32(USB + 0x708u + 0x14u * (n))
enum { C_SUSPEND = 1 << 8, C_RESUME = 1 << 9, C_WUALLOWED = 1 << 10, C_READY = 1 << 11 };
enum { S_EP0DATADONE_STARTEPIN0 = 1, S_EP0DATADONE_STARTEPOUT0 = 2, S_EP0DATADONE_EP0STATUS = 4, S_ENDEPOUT0_EP0STATUS = 8, S_ENDEPOUT0_EP0RCVOUT = 16 };
#define IN_EP 0x80u
#define A(p) ((uint32_t)(uintptr_t)(p))

static volatile uint8_t in0[80] __attribute__((aligned(4))), in1[8] __attribute__((aligned(4))), out[80] __attribute__((aligned(4)));
static volatile uint32_t handler_runs;
static uint32_t seen, int_good, resets, setups, longs, sofs, sofs_at_suspend, finished;
static void on_irq(void) { handler_runs++; R32(USB + 0x308u) = 0xFFFFFFFFu; EVENT(SOF) = 0; (void)EVENT(SOF); }

/* Event set? Then clear it; the first time, look at its interrupt bit too. */
static uint32_t take(uint32_t bit)
{
    if (!EVENT(bit)) return 0;
    if (!(seen >> bit & 1u)) { seen |= 1u << bit; int_good |= int_bits(USB, 39, 1u << bit); }
    EVENT(bit) = 0; (void)EVENT(bit);
    return 1;
}
static void await(uint32_t bit) { WAIT(EVENT(bit)); take(bit); }
static uint32_t four(volatile uint8_t *p) { return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 | (uint32_t)p[2] << 8 | p[3]; }
static void clear_out(void) { for (uint32_t i = 0; i < 80; i++) out[i] = 0xEE; }

static void dma_in(uint32_t n, volatile uint8_t *from, uint32_t len) { EPIN_PTR(n) = A(from); EPIN_MAXCNT(n) = len; T_STARTEPIN(n) = 1; await(STARTED); await(ENDEPIN0 + n); }
static void dma_out(uint32_t n, volatile uint8_t *to, uint32_t len) { EPOUT_PTR(n) = A(to); EPOUT_MAXCNT(n) = len; T_STARTEPOUT(n) = 1; await(STARTED); await(ENDEPOUT0 + n); }
static uint32_t toggle(uint32_t ep, uint32_t value) { DTOGGLE = ep; DTOGGLE = ep | value << 8; DTOGGLE = ep; return DTOGGLE >> 8 & 3u; }

static void get_descriptor(uint32_t type, uint32_t length)
{
    if (type == 1) {                                /* 18 bytes, status stage by shortcut */
        uint32_t n = length < 18 ? length : 18;
        for (uint32_t i = 0; i < 18; i++) in0[i] = (uint8_t)(0xD0u + i);
        EPSTATUS = 0xFFFFFFFFu; SHORTS = S_EP0DATADONE_EP0STATUS;
        dma_in(0, in0, n);
        if (!W(EP0IN_AMOUNT)) { W(EP0IN_EPSTATUS) = EPSTATUS; EPSTATUS = 1; W(EP0IN_EPSTATUS_CLEARED) = EPSTATUS; W(EP0IN_AMOUNT) = EPIN_AMOUNT(0); }
        await(EP0DATADONE); SHORTS = 0;
    } else {                                        /* 80 bytes in two packets: by hand, the second time by shortcut */
        for (uint32_t i = 0; i < 80; i++) in0[i] = (uint8_t)i;
        dma_in(0, in0, 64);
        if (longs++ == 0) {
            await(EP0DATADONE);
            dma_in(0, in0 + 64, 16); await(EP0DATADONE); T_EP0STATUS = 1; W(LONG_READ_DONE) = 1;
        } else {
            EPIN_PTR(0) = A(in0 + 64); EPIN_MAXCNT(0) = 16; SHORTS = S_EP0DATADONE_STARTEPIN0;
            WAIT(EVENT(EP0DATADONE)); SHORTS = 0; EVENT(EP0DATADONE) = 0;
            await(STARTED); await(ENDEPIN0); await(EP0DATADONE); T_EP0STATUS = 1; W(SHORT_READ_DONE) = 1;
        }
    }
}

static void step(uint32_t code)
{
    uint32_t x = 0;
    switch (code) {
    case 0x02:                                      /* 10 bytes come, all by hand */
        clear_out(); EPSTATUS = 0xFFFFFFFFu; T_EP0RCVOUT = 1; await(EP0DATADONE); W(EP0OUT_SIZE) = SIZE_EPOUT(0);
        dma_out(0, out, 10); W(EP0OUT_EPSTATUS) = EPSTATUS; W(EP0OUT_AMOUNT) = EPOUT_AMOUNT(0); W(EP0OUT_DATA) = four(out) ^ four(out + 4) ^ four(out + 8);
        break;
    case 0x51:                                      /* 6 bytes come, all by shortcut */
        clear_out(); EPOUT_PTR(0) = A(out); EPOUT_MAXCNT(0) = 6; SHORTS = S_EP0DATADONE_STARTEPOUT0 | S_ENDEPOUT0_EP0STATUS; T_EP0RCVOUT = 1;
        await(ENDEPOUT0); SHORTS = 0; take(STARTED); take(EP0DATADONE); W(EP0OUT_SHORTS_DATA) = four(out) ^ four(out + 4);
        return;
    case 0x52:                                      /* 70 bytes come, the second packet is allowed by shortcut */
        clear_out(); T_EP0RCVOUT = 1; await(EP0DATADONE); SHORTS = S_ENDEPOUT0_EP0RCVOUT; dma_out(0, out, 64); SHORTS = 0;
        await(EP0DATADONE); dma_out(0, out + 64, 6);
        for (uint32_t i = 0; i < 80; i++) x += out[i] * (i + 1u);
        W(EP0OUT_LONG_SUM) = x;
        break;
    case 0x7F: T_EP0STALL = 1; return;
    case 0x11: for (uint32_t i = 0; i < 8; i++) in1[i] = (uint8_t)(0x11u + i);
        dma_in(1, in1, 8); W(EPIN1_AMOUNT) = EPIN_AMOUNT(1); break;
    case 0x12: in1[0] = 0x21; in1[1] = 0x22; in1[2] = 0x23; dma_in(1, in1, 3); break;
    case 0x13: for (uint32_t i = 0; i < 4; i++) in1[i] = (uint8_t)(0x31u + i); dma_in(1, in1, 4); break;
    case 0x21: SIZE_EPOUT(1) = 0; break;
    case 0x22: clear_out(); EPSTATUS = 0xFFFFFFFFu; W(EPOUT1_SIZE) = SIZE_EPOUT(1); dma_out(1, out, SIZE_EPOUT(1)); W(EPOUT1_EPSTATUS) = EPSTATUS; W(EPOUT1_AMOUNT) = EPOUT_AMOUNT(1);
        W(EPOUT1_DATA0) = four(out); W(EPOUT1_DATA1) = four(out + 4); W(EPOUT1_GUARD) = out[8]; break;
    case 0x23: clear_out(); W(EPOUT1_SIZE2) = SIZE_EPOUT(1); dma_out(1, out, SIZE_EPOUT(1)); W(EPOUT1_DATA2) = four(out) ^ (uint32_t)out[4]; break;
    case 0x30: W(HALTED_IN1_BEFORE) = HALTED_IN(1); EPSTALL = 0x100u | IN_EP | 1u; break;
    case 0x31: W(HALTED_IN1) = HALTED_IN(1); EPSTALL = IN_EP | 1u; W(HALTED_IN1_AFTER) = HALTED_IN(1);
        W(TOGGLE_DATA1) = toggle(IN_EP | 1u, 2); W(TOGGLE_DATA0) = toggle(IN_EP | 1u, 1);
        for (uint32_t i = 0; i < 8; i++) in1[i] = (uint8_t)(0x41u + i);
        dma_in(1, in1, 8); break;
    case 0x32: EPSTALL = 0x100u | 2u; break;
    case 0x33: W(HALTED_OUT2) = HALTED_OUT(2); break;
    case 0x41:                                      /* seven frames */
        T_EP0STATUS = 1; take(SOF); count_from_here(USB + 0x154u, 2, 7); WAIT(EVENT(SOF)); x = FRAMECNTR;
        for (int i = 0; i < 5; i++) { EVENT(SOF) = 0; (void)EVENT(SOF); WAIT(EVENT(SOF)); }
        W(FRAMES) = (FRAMECNTR - x) & 0x7FFu; WAIT(count_reached_2()); W(SOF_GAP_US) = in_us(count_gap());
        set_vector(16 + 39, on_irq); irq_unpend(39); irqs_allowed(); irq_on(39); sleep_us(5); W(HANDLER_BEFORE) = handler_runs;
        R32(USB + 0x304u) = 1u << SOF; sleep_us(5); W(HANDLER_RUNS) = handler_runs; irq_off(39);
        return;
    case 0x40: ppi(0, USB + 0x154u, CAPTURE(0)); ppi(1, USB + 0x158u, CAPTURE(1)); break;
    case 0x60: finished = 1; break;
    default: break;                                 /* 0x10, 0x20: nothing to set up */
    }
    T_EP0STATUS = 1;
}

static void setup(void)
{
    uint32_t type = SETUP_BYTE(0), request = SETUP_BYTE(1);
    EVENT(EP0DATADONE) = 0;
    if (type == 0x00 && request == 5) { W(SETADDR_EP0SETUP) = 1; return; }      /* the module answers this one itself */
    if (setups++ == 0) {
        W(SETUP_LOW) = type | request << 8 | SETUP_BYTE(2) << 16 | SETUP_BYTE(3) << 24;
        W(SETUP_HIGH) = SETUP_BYTE(4) | SETUP_BYTE(5) << 8 | SETUP_BYTE(6) << 16 | SETUP_BYTE(7) << 24;
    }
    if (setups == 2) W(ADDRESS) = USBADDR;
    if (type == 0x80 && request == 6) get_descriptor(SETUP_BYTE(3), SETUP_BYTE(6));
    else if (type == 0x80 && request == 0) { in0[0] = 1; in0[1] = 0; SHORTS = S_EP0DATADONE_EP0STATUS; dma_in(0, in0, 2); await(EP0DATADONE); SHORTS = 0; }
    else if (type == 0x00 && request == 9) { EPINEN = 3; EPOUTEN = 7; toggle(IN_EP | 1u, 1); toggle(1, 1); toggle(2, 1); T_EP0STATUS = 1; }
    else if (type == 0x40) step(request);
    else T_EP0STALL = 1;
}

static void usb_event(void)
{
    uint32_t c = EVENTCAUSE;
    EVENTCAUSE = c;
    if (c & C_SUSPEND) { ppi_off(0); ppi_off(1); W(SUSPEND_CAUSE) = c; W(SUSPEND_US) = in_us(CC(1) - CC(0)); take(SOF); sofs_at_suspend = sofs; LOWPOWER = 1; W(LOWPOWER_SET) = LOWPOWER; }
    if (c & C_RESUME) { W(RESUME_CAUSE) = c; if (EVENT(SOF)) sofs++; W(SUSPEND_SOFS) = sofs - sofs_at_suspend; LOWPOWER = 0; (void)LOWPOWER; }
    if (c & C_WUALLOWED) W(WAKEUP_CAUSE) = c & C_WUALLOWED;
    W(CAUSES_CLEARED) |= EVENTCAUSE & c;
}

int main(void)
{
    handler_runs = 0; seen = int_good = resets = setups = longs = sofs = sofs_at_suspend = finished = 0;
    hfxo_on(); clock_on();
    WAIT(R32(0x40000438u) & 1u);                    /* POWER USBREGSTATUS.VBUSDETECT */
    W(BEFORE_ENABLE) = ENABLE | USBPULLUP << 1;
    ENABLE = 1; WAIT(EVENT(USBEVENT)); EVENT(USBEVENT) = 0; W(READY_CAUSE) = EVENTCAUSE; EVENTCAUSE = C_READY; W(READY_CLEARED) = EVENTCAUSE;
    WAIT(R32(0x40000438u) & 2u);                    /* OUTPUTRDY */
    W(RESET_EPINEN) = EPINEN; W(RESET_EPOUTEN) = EPOUTEN;
    W(RESET_STATE) = USBADDR | SIZE_EPOUT(0) | SIZE_EPOUT(1) | EPSTATUS | EPDATASTATUS | LOWPOWER | SHORTS | HALTED_IN(1) | HALTED_OUT(2) | EPIN_MAXCNT(1) | EPOUT_MAXCNT(1);
    sleep_us(5000); W(NOTHING_BEFORE_PULLUP) = EVENT(USBRESET) | EVENT(SOF) | EVENT(EP0SETUP) | EVENT(USBEVENT);
    USBPULLUP = 1;

    uint32_t t = now();
    while (!finished && now() - t < 3000000u * 16u) {
        if (take(USBRESET) && ++resets == 2) { W(AGAIN_ADDRESS) = USBADDR; W(AGAIN_EPINEN) = EPINEN; W(AGAIN_EPOUTEN) = EPOUTEN; W(AGAIN_HALTED) = HALTED_OUT(2); }
        if (take(USBEVENT)) usb_event();
        if (take(SOF)) sofs++;
        if (take(EPDATA)) {
            uint32_t s = EPDATASTATUS;
            EPDATASTATUS = s;
            if (!W(EPDATA_BITS)) { W(EPIN1_DATASTATUS) = s; W(EPIN1_DATASTATUS_CLEARED) = EPDATASTATUS; }
            W(EPDATA_BITS) |= s; W(EPDATA_IN) += s >> 1 & 1u; W(EPDATA_OUT) += s >> 17 & 1u;
        }
        if (take(EP0SETUP)) setup();
    }
    W(FINISHED) = finished; W(BUS_RESETS) = resets; W(SETUPS) = setups; W(INT_BITS) = int_good;
    sleep_us(1000);                                 /* the last status stage */
    USBPULLUP = 0; sleep_us(3000); ENABLE = 0; WAIT(!ENABLE); W(ENABLE_OFF) = ENABLE;
    done();
    return 0;
}
