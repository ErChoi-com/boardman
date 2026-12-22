"""Write <chip>.expected.json and <chip>.sources.md and the word block of <chip>.c from the specs below.
Expectations come from the reference manuals (cited per entry); conversion results are
round(V / 3.3 * (2^bits - 1)) +- 2 LSB."""
import json, re, sys, os

T = sys.argv[1]  # tests directory
VREF = 3.3
INPUTS = {"1": 0.5, "3": 1.5, "5": 2.5}
NK = "not known"


def code(ch, bits):
    return int(round(INPUTS[str(ch)] / VREF * ((1 << bits) - 1)))


def rng(ch, bits=12, shift=0):
    c = code(ch, bits)
    return {"min": (c - 2) << shift, "max": (c + 2) << shift}


COMMON = [
    ("DONE", 0xADC0D0D0, "firmware: written last; absent if the run did not reach the end"),
    ("ERR_FIRST", 0, "firmware: first timeout code (README.md); every wait here ends per the manual sections cited in the .c"),
    ("ERR_COUNT", 0, "firmware: number of timeouts"),
    ("ERR_LAST", 0, "firmware: last timeout code"),
]

F1 = "RM0008"
f103 = COMMON + [
    ("A_CR2_RESET", 0, f"{F1} §11.12.3 p.240 (ADC_CR2 reset value 0x0000 0000)"),
    ("A_CR2_ON", 1, f"{F1} §11.3.1 p.218, §11.12.3 p.240/243 (ADON rw; only ADON written)"),
    ("B_RSTCAL_AFTER", 0, f"{F1} §11.12.3 p.242 (RSTCAL cleared by hardware once calibration registers are initialized)"),
    ("B_CR2_AFTER_CAL", 1, f"{F1} §11.4 p.223, §11.12.3 p.243 (CAL reset by hardware after calibration; ADON stays 1)"),
    ("B_DR_AFTER_CAL", NK, f"{F1} §11.4 p.223 (calibration codes are stored in ADC_DR; their value is not given)"),
    ("B_SR_AFTER_CAL", NK, f"{F1} §11.4 p.223, §11.12.1 p.237 (the manual does not say whether calibration sets any SR flag)"),
    ("C_ADON", 1, f"{F1} §11.3.1 p.218, §11.3.6 p.219 (ready = fixed tSTAB wait; no ready flag exists)"),
    ("D_EOC", 1, f"{F1} §11.3.4 p.219 (EOC set at end of conversion)"),
    ("D_STRT", 1, f"{F1} §11.12.1 p.237 (STRT set when regular conversion starts, cleared by software only)"),
    ("D_SWSTART_AFTER", 0, f"{F1} §11.12.3 p.241 (SWSTART cleared by hardware as soon as conversion starts)"),
    ("D_DATA_CH5", rng(5), f"{F1} §11.3.4 p.219, §11.5 Fig.27 p.224 (right aligned 12-bit)"),
    ("D_EOC_AFTER_READ", 0, f"{F1} §11.12.1 p.237 (EOC cleared by reading ADC_DR)"),
    ("E_DATA0_CH5", rng(5), f"{F1} §11.3.4 p.219 (single conversion of SQ1 = 5)"),
    ("E_EOC0_AFTER_READ", 0, f"{F1} §11.12.1 p.237"),
    ("E_DATA1_CH1", rng(1), f"{F1} §11.3.4 p.219 (SQ1 = 1)"),
    ("E_EOC1_AFTER_READ", 0, f"{F1} §11.12.1 p.237"),
    ("E_DATA2_CH3", rng(3), f"{F1} §11.3.4 p.219 (SQ1 = 3)"),
    ("E_EOC2_AFTER_READ", 0, f"{F1} §11.12.1 p.237"),
    ("E_EOC_AFTER_WRITE0", 0, f"{F1} §11.12.1 p.237 (EOC rc_w0: cleared by software writing 0)"),
    ("E_DATA_AFTER_WRITE0_CH3", rng(3), f"{F1} §11.12.1 p.237, §11.3.4 p.219 (clearing EOC does not change DR)"),
    ("F_TCIF1", 1, f"{F1} §13.3.3 p.278 (TCIF set at end of transfer), Table 78 p.282 (ADC1 on DMA1 channel 1)"),
    ("F_CNDTR", 0, f"{F1} §13.3.3 p.278, §13.4.4 p.287 (decremented after each transfer; 3 transfers)"),
    ("F_BUF0_CH5", rng(5), f"{F1} §11.3.8 p.221, §11.8 p.227 (scan SQ1..3 = 5,1,3; one DMA request per regular conversion)"),
    ("F_BUF1_CH1", rng(1), f"{F1} §11.3.8 p.221, §11.8 p.227"),
    ("F_BUF2_CH3", rng(3), f"{F1} §11.3.8 p.221, §11.8 p.227"),
    ("F_EOC_AFTER_DMA", NK, f"{F1} §11.12.1 p.237 (whether a DMA read of DR clears EOC is not stated)"),
    ("G_EOC", 1, f"{F1} §11.12.1 p.237 (EOC not cleared: DR not read)"),
    ("G_SR_BIT5", NK, f"{F1} §11.12.1 p.237 (no overrun flag: bit 5 is reserved; what reserved bits read is not stated)"),
    ("G_DR", rng(3), f"{F1} §11.3.4 p.219 (converted data stored in DR at each end of conversion), §11.8 p.227 (data in DR is lost without DMA)"),
    ("H_ADON_AFTER", 0, f"{F1} §11.3.1 p.218, §11.12.3 p.243"),
    ("H_EOC_SWSTART_WHILE_OFF", 0, f"{F1} §11.12.3 p.243 (ADON = 0: conversion disabled, power down)"),
    ("H_SWSTART_READBACK", NK, f"{F1} §11.12.3 p.241 (what SWSTART reads when no conversion can start is not stated)"),
    ("I_ADON_REWRITE_EOC", 1, f"{F1} §11.3.1 p.218, §11.12.3 p.243 (conversion starts when ADON holds 1 and 1 is written)"),
    ("I_ADON_REWRITE_DATA_CH3", rng(3), f"{F1} §11.3.4 p.219 (single conversion of SQ1 = 3)"),
    ("I_ADON_PLUS_ALIGN_EOC", 0, f"{F1} §11.12.3 p.243 note (if another CR2 bit changes in the same write, conversion is not triggered)"),
    ("I_LEFT_ALIGNED_CH3", rng(3, 12, 4), f"{F1} §11.5 Fig.28 p.224 (left alignment: D11..D0 at bits 15:4)"),
]

F4 = "RM0090"
f407 = COMMON + [
    ("A_CR2_RESET", 0, f"{F4} §13.13.3 p.420 (reset value 0x0000 0000)"),
    ("A_CR2_ON", 1, f"{F4} §13.3.1 p.392, §13.13.3 p.421 (only ADON written)"),
    ("B_NO_CALIBRATION", NK, f"{F4} §13 has no calibration; ADC_CR2 bits 7:2 are reserved (§13.13.3 p.420) and their read value is not stated"),
    ("C_ADON", 1, f"{F4} §13.3.1 p.392, §13.3.6 p.394 (ready = fixed tSTAB; no ready flag)"),
    ("D_EOC", 1, f"{F4} §13.3.4 p.393"),
    ("D_STRT", 1, f"{F4} §13.13.1 p.417 (STRT set at start, cleared by software)"),
    ("D_SWSTART_AFTER", 0, f"{F4} §13.13.3 p.420 (cleared by hardware as soon as conversion starts)"),
    ("D_DATA_CH5", rng(5), f"{F4} §13.3.4 p.393, §13.4 Fig.48 p.398"),
    ("D_EOC_AFTER_READ", 0, f"{F4} §13.13.1 p.417 (EOC cleared by reading ADC_DR)"),
    ("E_DATA0_CH5", rng(5), f"{F4} §13.3.8 p.395, §13.8.2 p.402 (scan, EOCS = 1: EOC after each conversion)"),
    ("E_EOC0_AFTER_READ", 0, f"{F4} §13.13.1 p.417"),
    ("E_DATA1_CH1", rng(1), f"{F4} §13.3.8 p.395, §13.8.2 p.402"),
    ("E_EOC1_AFTER_READ", 0, f"{F4} §13.13.1 p.417"),
    ("E_DATA2_CH3", rng(3), f"{F4} §13.3.8 p.395, §13.8.2 p.402"),
    ("E_EOC2_AFTER_READ", 0, f"{F4} §13.13.1 p.417"),
    ("E_OVR", 0, f"{F4} §13.8.2 p.402, §13.13.1 p.417 (each result read before the next completes: no data lost)"),
    ("E_EOC_AFTER_WRITE0", 0, f"{F4} §13.13.1 p.417 (EOC rc_w0)"),
    ("E_DATA_AFTER_WRITE0_CH1", rng(1), f"{F4} §13.13.1 p.417, §13.13.14 p.427"),
    ("F_TCIF0", 1, f"{F4} §10.3.17 p.325, Table 44 p.310 (ADC1 = DMA2 stream 0 channel 0)"),
    ("F_NDTR", 0, f"{F4} §10.3.17 p.324 step 4, §10.5.6 p.333"),
    ("F_BUF0_CH5", rng(5), f"{F4} §13.8.1 p.402 (a DMA request after each regular conversion)"),
    ("F_BUF1_CH1", rng(1), f"{F4} §13.8.1 p.402"),
    ("F_BUF2_CH3", rng(3), f"{F4} §13.8.1 p.402"),
    ("F_OVR", 0, f"{F4} §13.8.1 p.402 (DDS = 0: no request after the last transfer, which avoids an overrun)"),
    ("F_CR2_DMA_AFTER", 1, f"{F4} §13.8.1 p.402 (the DMA bit is not cleared by hardware)"),
    ("G_OVR", 1, f"{F4} §13.13.1 p.417 (data lost; detection enabled by EOCS = 1), §13.8.2 p.402"),
    ("G_EOC", 1, f"{F4} §13.13.1 p.417 (DR not read)"),
    ("G_DR", NK, f"{F4} §13.13.1 p.417, §13.8.1 p.402 (data are 'lost' but the manual does not say whether DR keeps channel 1 or holds channel 3)"),
    ("G_EOC_AFTER_READ", 0, f"{F4} §13.13.1 p.417"),
    ("G_EOC_SWSTART_WHILE_OVR", 0, f"{F4} §13.8.1 p.402 (after overrun further regular triggers are ignored), §13.8.2 p.402 (same management without DMA; recovery = clear OVR, then trigger)"),
    ("G_OVR_AFTER_CLEAR", 0, f"{F4} §13.13.1 p.417 (rc_w0)"),
    ("G_CONVERTED_WITHOUT_NEW_START", NK, f"{F4} §13.13.3 p.420 (whether an ignored SWSTART stays pending is not stated)"),
    ("G_DATA_AFTER_RECOVERY_CH3", rng(3), f"{F4} §13.8.2 p.402 (clear OVR, trigger: conversion resumes)"),
    ("H_ADON_AFTER", 0, f"{F4} §13.3.1 p.392"),
    ("H_SWSTART_READBACK", 0, f"{F4} §13.13.3 p.420 note (SWSTART can be set only when ADON = 1)"),
    ("H_EOC_SWSTART_WHILE_OFF", 0, f"{F4} §13.13.3 p.420 note (otherwise no conversion is launched)"),
    ("I_RES8_CH3", rng(3, 8), f"{F4} §13.13.2 p.418 (RES = 10: 8-bit), §13.7 p.401"),
    ("I_RES6_LEFT_CH5", rng(5, 6, 2), f"{F4} §13.4 p.398 Fig.50 (6-bit left alignment is on a byte basis: D5..D0 at bits 7:2)"),
]

G4 = "RM0440"
g431 = COMMON + [
    ("A_CR_RESET", 0x20000000, f"{G4} §21.7.3 p.681 (reset value 0x2000 0000: DEEPPWD = 1)"),
    ("A_CR_AFTER_REGULATOR", 0x10000000, f"{G4} §21.4.6 p.603 (DEEPPWD = 0, ADVREGEN = 1)"),
    ("B_CR_AFTER_CAL", 0x10000000, f"{G4} §21.4.8 p.605 (ADCAL cleared by hardware when calibration completes)"),
    ("B_CALFACT_S", NK, f"{G4} §21.4.8 p.605 (factor stored in CALFACT_S; value not given)"),
    ("B_CALFACT_D", 0, f"{G4} §21.7.22 p.703-704 (reset 0; updated only by a differential calibration), §21.4.8 p.606"),
    ("C_ADRDY", 1, f"{G4} §21.4.9 p.607 (ADRDY set once the ADC is ready)"),
    ("C_ADEN", 1, f"{G4} §21.7.3 p.684"),
    ("C_ADRDY_AFTER_W1", 0, f"{G4} §21.4.9 p.607 step 4, §21.7.1 p.678 (cleared by writing 1)"),
    ("D_EOC", 1, f"{G4} §21.4.13 p.612"),
    ("D_EOS", 1, f"{G4} §21.4.13 p.612 (sequence of length 1 complete)"),
    ("D_ADSTART_AFTER", 0, f"{G4} §21.4.15 p.613 (single mode, software trigger: cleared at EOS)"),
    ("D_DATA_CH5", rng(5), f"{G4} §21.4.26 p.637 Fig.115"),
    ("D_EOC_AFTER_READ", 0, f"{G4} §21.4.23 p.633 (EOC cleared by reading ADC_DR)"),
    ("D_EOS_AFTER_READ", 1, f"{G4} §21.4.24 p.633 (EOS cleared by software writing 1 only)"),
    ("D_EOS_AFTER_W1", 0, f"{G4} §21.4.24 p.633"),
    ("E_DATA0_CH5", rng(5), f"{G4} §21.4.11 p.609, §21.4.13 p.612 (SQ1..3 = 5,1,3)"),
    ("E_EOC0_AFTER_READ", 0, f"{G4} §21.4.23 p.633"),
    ("E_DATA1_CH1", rng(1), f"{G4} §21.4.13 p.612"),
    ("E_EOC1_AFTER_READ", 0, f"{G4} §21.4.23 p.633"),
    ("E_DATA2_CH3", rng(3), f"{G4} §21.4.13 p.612"),
    ("E_EOC2_AFTER_READ", 0, f"{G4} §21.4.23 p.633"),
    ("E_EOS", 1, f"{G4} §21.4.24 p.633"),
    ("E_OVR", 0, f"{G4} §21.4.26 p.640 (each result read before the next completes)"),
    ("E_EOC_AFTER_W1", 0, f"{G4} §21.4.23 p.633 (EOC cleared by writing 1)"),
    ("E_DATA_AFTER_W1_CH1", rng(1), f"{G4} §21.4.23 p.633, §21.7.15 p.698"),
    ("F_TCIF1", 1, f"{G4} §12.4.5 p.402-403, §13.3.2 p.419-420 (DMAMUX ch0 -> DMA1 ch1; request 5 = ADC1)"),
    ("F_CNDTR", 0, f"{G4} §12.4.5 p.402, §12.6.4 p.413"),
    ("F_BUF0_CH5", rng(5), f"{G4} §21.4.26 p.641 (a DMA request after each conversion)"),
    ("F_BUF1_CH1", rng(1), f"{G4} §21.4.26 p.641"),
    ("F_BUF2_CH3", rng(3), f"{G4} §21.4.26 p.641"),
    ("F_OVR", 0, f"{G4} §21.4.26 p.641-642 (one-shot: no request after the last transfer)"),
    ("G_OVR", 1, f"{G4} §21.4.26 p.640, §21.7.1 p.678 (new conversion completed while EOC = 1)"),
    ("G_EOC", 1, f"{G4} §21.7.1 p.678 (DR not read)"),
    ("G_DR_OVRMOD0", rng(1), f"{G4} §21.4.26 p.640, §21.7.4 p.687 (OVRMOD = 0: old data kept, new conversion discarded)"),
    ("H_ADSTP_ADSTART_AFTER", 0, f"{G4} §21.4.17 p.614-615 (ADSTP and ADSTART cleared by hardware)"),
    ("H_ADEN_AFTER_ADSTP", 1, f"{G4} §21.4.17 p.614 (ADSTP stops conversions; the ADC stays enabled, ready)"),
    ("H_CR_AFTER_ADDIS", 0x10000000, f"{G4} §21.4.9 p.607-608, §21.7.3 p.683 (ADEN and ADDIS cleared by hardware; ADVREGEN unchanged)"),
    ("H_ADRDY_AFTER_ADDIS", NK, f"{G4} §21.7.1 p.678 (ADRDY cleared by writing 1; whether it is set or cleared on disable is not stated)"),
    ("I_OVR_OVRMOD1", 1, f"{G4} §21.4.26 p.640"),
    ("I_DR_OVRMOD1", rng(3), f"{G4} §21.4.26 p.640, §21.7.4 p.687 (OVRMOD = 1: DR overwritten with the last result)"),
    ("I_RES8_CH3", rng(3, 8), f"{G4} §21.7.4 p.687 (RES in CFGR bits 4:3), §21.4.26 Fig.115 p.637"),
    ("I_RES6_LEFT_CH5", rng(5, 6, 2), f"{G4} §21.4.26 p.636 and Fig.117 p.638 (6-bit left alignment on a byte basis: bits 7:2)"),
    ("I_CALFACT_WRITTEN", NK, f"{G4} (the value written: calibrated factor with bit 0 flipped; depends on B_CALFACT_S)"),
    ("I_CALFACT_READBACK_EQ", 1, f"{G4} §21.4.8 p.605-606, §21.7.22 p.704 (CALFACT written by software while ADEN = 1, ADSTART = 0)"),
    ("I_ADEN_RIGHT_AFTER_CAL", 0, f"{G4} §21.4.9 p.607 caution (ADEN cannot be set during 4 ADC clock cycles after ADCAL clears)"),
    ("I_ADRDY_RIGHT_AFTER_CAL", 0, f"{G4} §21.4.9 p.607 (ADEN not set, so the ADC does not become ready)"),
    ("I_CR_AFTER_DEEPPWD", 0x20000000, f"{G4} §21.4.6 p.603 note (writing DEEPPWD = 1 clears ADVREGEN)"),
]

C0 = "RM0490"
c011 = COMMON + [
    ("A_CR_RESET", 0, f"{C0} §16.12.3 p.329 (reset value 0x0000 0000)"),
    ("A_CR_AFTER_REGULATOR", 0x10000000, f"{C0} §16.4.2 p.292 (ADVREGEN = 1; no ready flag, software delay)"),
    ("B_CR_AFTER_CAL", 0x10000000, f"{C0} §16.4.3 p.292-293 (ADCAL cleared by hardware at the end)"),
    ("B_EOCAL", 1, f"{C0} §16.4.3 p.293 step 3, §16.12.1 p.326"),
    ("B_CALFACT", NK, f"{C0} §16.4.3 p.293 (calibration factor minus one; value not given)"),
    ("B_DR_EQ_CALFACT", 1, f"{C0} §16.4.3 p.293 step 4 (read from DR[6:0] or CALFACT), §16.12.12 p.341, §16.12.15 p.342"),
    ("B_CALFACT_WRITTEN", NK, f"{C0} (factor + 1, capped at 0x7F; depends on B_CALFACT) §16.4.3 p.293"),
    ("B_CALFACT_READBACK_EQ", 1, f"{C0} §16.4.3 p.293, §16.12.15 p.342 (software can write CALFACT when ADEN = 1)"),
    ("C_CCRDY_MODE", 1, f"{C0} §16.4.8 p.300, §16.12.1 p.326 (CCRDY set when a CHSELRMOD change is applied)"),
    ("C_CCRDY_CHSELR", 1, f"{C0} §16.4.8 p.300, §16.12.1 p.326"),
    ("C_ADRDY", 1, f"{C0} §16.4.4 p.295"),
    ("C_ADEN", 1, f"{C0} §16.12.3 p.331"),
    ("D_EOC", 1, f"{C0} §16.4.10 p.301"),
    ("D_EOS", 1, f"{C0} §16.4.10 p.301"),
    ("D_ADSTART_AFTER", 0, f"{C0} §16.4.12 p.302, §16.12.3 p.330 (cleared at EOS in single mode, software trigger)"),
    ("D_DATA_CH5", rng(5), f"{C0} §16.6.1 Fig.43 p.309"),
    ("D_EOC_AFTER_READ", 0, f"{C0} §16.5.3 p.306 (EOC cleared by reading ADC_DR)"),
    ("D_EOS_AFTER_READ", 1, f"{C0} §16.5.4 p.306, §16.12.1 p.327 (EOS cleared by writing 1)"),
    ("D_EOS_AFTER_W1", 0, f"{C0} §16.12.1 p.327"),
    ("E_DATA0_CH5", rng(5), f"{C0} §16.4.8 p.300, §16.12.10 p.338-340 (CHSELRMOD = 1: SQ1..3 = 5,1,3, SQ4 = 1111)"),
    ("E_EOC0_AFTER_READ", 0, f"{C0} §16.5.3 p.306"),
    ("E_DATA1_CH1", rng(1), f"{C0} §16.4.8 p.300"),
    ("E_EOC1_AFTER_READ", 0, f"{C0} §16.5.3 p.306"),
    ("E_DATA2_CH3", rng(3), f"{C0} §16.4.8 p.300"),
    ("E_EOC2_AFTER_READ", 0, f"{C0} §16.5.3 p.306"),
    ("E_EOS", 1, f"{C0} §16.5.4 p.306"),
    ("E_OVR", 0, f"{C0} §16.6.2 p.309, §16.6.3 p.311"),
    ("E_EOC_AFTER_W1", 0, f"{C0} §16.5.3 p.306 (EOC cleared by writing 1)"),
    ("E_DATA_AFTER_W1_CH1", rng(1), f"{C0} §16.5.3 p.306, §16.12.12 p.341"),
    ("F_TCIF1", 1, f"{C0} §11.4.5 p.227, §12.3.2 Table 49 p.245 (request 5 = adc1_dma)"),
    ("F_CNDTR", 0, f"{C0} §11.4.5 p.227, §11.6.4 p.238"),
    ("F_BUF0_CH5", rng(5), f"{C0} §16.6.5 p.311 (a DMA request after each conversion)"),
    ("F_BUF1_CH1", rng(1), f"{C0} §16.6.5 p.311"),
    ("F_BUF2_CH3", rng(3), f"{C0} §16.6.5 p.311"),
    ("F_OVR", 0, f"{C0} §16.6.5 p.311-312"),
    ("G_OVR", 1, f"{C0} §16.6.2 p.309, §16.12.1 p.327"),
    ("G_EOC", 1, f"{C0} §16.12.1 p.327 (DR not read)"),
    ("G_DR_OVRMOD0", rng(1), f"{C0} §16.6.2 p.310, §16.12.4 p.333 (OVRMOD = 0: old data kept)"),
    ("H_ADSTP_ADSTART_AFTER", 0, f"{C0} §16.4.14 p.304"),
    ("H_ADEN_AFTER_ADSTP", 1, f"{C0} §16.4.14 p.304 (the ADC is idle, ready for a new operation)"),
    ("H_CR_AFTER_ADDIS", 0x10000000, f"{C0} §16.4.4 p.294-295, §16.12.3 p.331 (ADEN, ADDIS cleared by hardware)"),
    ("H_ADRDY_AFTER_ADDIS", NK, f"{C0} §16.4.4 p.295 step 4 (clearing ADRDY after disable is 'optional'; its state is not stated)"),
    ("I_BACKWARD0_CH5", rng(5), f"{C0} §16.4.8 p.299, §16.12.4 p.333 (CHSELRMOD = 0, SCANDIR = 1: highest channel first)"),
    ("I_BACKWARD1_CH3", rng(3), f"{C0} §16.4.8 p.299"),
    ("I_BACKWARD2_CH1", rng(1), f"{C0} §16.4.8 p.299"),
    ("I_FORWARD0_CH1", rng(1), f"{C0} §16.4.8 p.299 (SCANDIR = 0: lowest channel first)"),
    ("I_FORWARD1_CH3", rng(3), f"{C0} §16.4.8 p.299"),
    ("I_FORWARD2_CH5", rng(5), f"{C0} §16.4.8 p.299"),
    ("I_RES8_CH3", rng(3, 8), f"{C0} §16.5.2 p.305, §16.12.4 p.333 (RES in CFGR1 bits 4:3), §16.6.1 Fig.43 p.309 (8-bit right aligned in bits 7:0); see README: §16.5.2 also says the result is always 12 bits wide"),
    ("I_RES6_LEFT_CH5", rng(5, 6, 2), f"{C0} §16.6.1 Fig.43 p.309 (ALIGN = 1, RES = 11: DR[5:0] at bits 7:2)"),
    ("I_OVR_OVRMOD1", 1, f"{C0} §16.6.2 p.309"),
    ("I_DR_OVRMOD1", rng(3), f"{C0} §16.6.2 p.310 (OVRMOD = 1: DR holds the latest result)"),
    ("I_ADEN_RIGHT_AFTER_CAL", 0, f"{C0} §16.4.4 p.295 caution (ADEN cannot be set during 4 ADC clock cycles after ADCAL clears)"),
    ("I_ADRDY_RIGHT_AFTER_CAL", 0, f"{C0} §16.4.4 p.295 (ADEN not set, so the ADC does not become ready)"),
]

L1 = "RM0038"
l151 = COMMON + [
    ("A_CR2_RESET", 0, f"{L1} §12.15.3 p.293 (reset value 0x0000 0000)"),
    ("A_SR_RESET", 0, f"{L1} §12.15.1 p.289 (reset value 0x0000 0000)"),
    ("A_CR2_ON", 0x31, f"{L1} §12.15.3 p.295-296 (DELS = 011 and ADON = 1 as written; no CR2 bit is set by hardware)"),
    ("C_ADONS", 1, f"{L1} §12.3.1 p.269, §12.15.1 p.289 (ADONS = 1: ready to convert; the L1 has no calibration, so no test b)"),
    ("C_RCNR", 0, f"{L1} §12.15.1 p.289, §12.7.2 p.279 step 3 (RCNR cleared by hardware after the SQRx write)"),
    ("D_EOC", 1, f"{L1} §12.3.4 p.271, §12.15.1 p.290"),
    ("D_STRT", 1, f"{L1} §12.15.1 p.290 (set when the regular conversion starts, cleared by software)"),
    ("D_SWSTART_AFTER", 0, f"{L1} §12.15.3 p.294 (cleared by hardware as soon as the conversion starts)"),
    ("D_DATA_CH5", rng(5), f"{L1} §12.3.4 p.271, §12.4 Fig.44 p.276 (12-bit right aligned)"),
    ("D_EOC_AFTER_READ", 0, f"{L1} §12.15.1 p.290 (EOC cleared by reading ADC_DR)"),
    ("E_DATA0_CH5", rng(5), f"{L1} §12.3.8 p.273, §12.11.2 p.284-285 (scan SQ1..3 = 5, 1, 3; EOCS = 1: EOC after each conversion, §12.15.3 p.295)"),
    ("E_EOC0_AFTER_READ", 0, f"{L1} §12.15.1 p.290"),
    ("E_DATA1_CH1", rng(1), f"{L1} §12.3.8 p.273, §12.11.2 p.284-285"),
    ("E_EOC1_AFTER_READ", 0, f"{L1} §12.15.1 p.290"),
    ("E_DATA2_CH3", rng(3), f"{L1} §12.3.8 p.273, §12.11.2 p.284-285"),
    ("E_EOC2_AFTER_READ", 0, f"{L1} §12.15.1 p.290"),
    ("E_OVR", 0, f"{L1} §12.11.4 p.285 (each result read before the next one; see README item 19)"),
    ("E_EOC_AFTER_W0", 0, f"{L1} §12.15.1 p.289-290 (EOC rc_w0: cleared by writing 0)"),
    ("E_DATA_AFTER_W0_CH1", rng(1), f"{L1} §12.3.4 p.271, §12.15.17 p.305 (clearing EOC with EOCS = 0, DMA = 0 does not change DR)"),
    ("F_TCIF1", 1, f"{L1} §11.4.1 p.257-258, §11.3.7 Table 55 p.255 (ADC1 on DMA1 channel 1)"),
    ("F_CNDTR", 0, f"{L1} §11.4.4 p.260 (decremented after each transfer; 3 transfers)"),
    ("F_BUF0_CH5", rng(5), f"{L1} §12.11.1 p.284 (a DMA request after each regular conversion), §12.3.8 p.273"),
    ("F_BUF1_CH1", rng(1), f"{L1} §12.11.1 p.284"),
    ("F_BUF2_CH3", rng(3), f"{L1} §12.11.1 p.284"),
    ("F_OVR", 0, f"{L1} §12.11.1 p.284 (DDS = 0: no request after the last transfer; the 3-conversion sequence ends there)"),
    ("F_CR2_DMA_AFTER", 1, f"{L1} §12.11.1 p.284 (the DMA bit is not cleared by hardware)"),
    ("G_OVR", 1, f"{L1} §12.11.2 p.285 (EOCS = 1 enables overrun detection), §12.11.4 p.285, §12.15.1 p.290"),
    ("G_EOC", 1, f"{L1} §12.15.1 p.290 (DR not read)"),
    ("G_DR", rng(1), f"{L1} §12.11.4 p.285 (EOCS = 1: DR cannot be overwritten and holds the last valid data, channel 1)"),
    ("G_RCNR_WHILE_OVR", 0, f"{L1} §12.15.1 p.289 (RCNR is set after an SQRx write or after OVR is cleared, not when OVR is set)"),
    ("G_EOC_SWSTART_WHILE_OVR", 0, f"{L1} §12.11.1 p.284 (after an overrun further regular triggers are ignored), §12.11.2 p.285 (EOCS = 1 managed the same way); 2 = not tested because RCNR = 1"),
    ("G_OVR_AFTER_W0", 0, f"{L1} §12.15.1 p.290 (OVR cleared by software, rc_w0)"),
    ("G_RECOVER_DATA_CH3", rng(3), f"{L1} §12.11.4 p.285 (clear OVR, wait RCNR = 0, then start again), §12.7.2 p.279"),
    ("H_EOC_AFTER_SQR_STOP", 0, f"{L1} §12.7.2 p.279, §12.3.3 note p.270 (writing SQRx resets the current conversion; the ADC waits for a new start)"),
    ("H_ADONS_AFTER_OFF", 0, f"{L1} §12.3.1 p.269 (ADONS cleared once ADON = 0 is synchronized)"),
    ("H_CR2_AFTER_OFF", 0x30, f"{L1} §12.15.3 p.293-296 (DELS = 011 kept; ADON, CONT, EOCS, DMA = 0; SWSTART cleared by hardware)"),
    ("I_FREEZE_STRT_UNREAD", 0, f"{L1} §12.9 p.280 (DELS = 001: a new conversion starts only once DR is read or EOC cleared), §12.15.3 p.296"),
    ("I_FREEZE_OVR", 0, f"{L1} §12.9 p.279-280, §12.11.3 p.285 (EOCS = 0, DMA = 0: no overrun reported)"),
    ("I_FREEZE_DATA_CH3", rng(3), f"{L1} §12.3.5 p.271 (continuous conversion of SQ1 = 3)"),
    ("I_FREEZE_STRT_AFTER_READ", 1, f"{L1} §12.9 p.280 (reading DR releases the freeze), §12.15.1 p.290 (STRT set at conversion start)"),
    ("I_FREEZE_STRT_AFTER_EOC_W0", 1, f"{L1} §12.9 p.280 ('or if the EOC bit has been cleared'), §12.15.3 p.296"),
    ("I_RES8_LEFT_CH3", rng(3, 8, 8), f"{L1} §12.15.2 p.291 (RES = 10, 8-bit), §12.4 p.276 (left alignment on a half-word basis: D7..D0 in bits 15:8)"),
    ("I_RES6_LEFT_CH5", rng(5, 6, 2), f"{L1} §12.15.2 p.291 (RES = 11), §12.4 Fig.46 p.276 (6-bit left alignment on a byte basis: bits 7:2)"),
    ("I_LEFT12_CH3", rng(3, 12, 4), f"{L1} §12.4 Fig.45 p.276 (12-bit left alignment: bits 15:4)"),
    ("I_PDI_ADONS", 1, f"{L1} §12.3.1 p.269 (PDI = 1: ADONS is the image of ADON), §12.15.2 p.292"),
    ("I_PDI_DATA_CH5", rng(5), f"{L1} §12.10 p.282, §12.3.1 p.269 (with PDI = 1 a conversion starts after the power-up time)"),
]

L0 = "RM0367"
l0x3 = COMMON + [
    ("A_CR_RESET", 0, f"{L0} §14.12.3 p.339 (reset value 0x0000 0000)"),
    ("A_CR_AFTER_REGULATOR", 0x10000000, f"{L0} §14.3.2 p.305 (ADVREG enable sequence, ADVREGEN = 1; start-up handled by hardware, no flag)"),
    ("B_CR_AFTER_CAL", 0x10000000, f"{L0} §14.3.3 p.306 (ADCAL cleared by hardware; the regulator remains enabled)"),
    ("B_EOCAL", 1, f"{L0} §14.3.3 p.306 step 3, §14.12.1 p.336"),
    ("B_CALFACT", NK, f"{L0} §14.3.3 p.306 (calibration factor; value not given)"),
    ("B_DR_EQ_CALFACT", 1, f"{L0} §14.3.3 p.306 step 4 and Fig.32 (factor in DR[6:0] and CALFACT[6:0]), §14.12.10 p.348-349"),
    ("B_CALFACT_WRITTEN", NK, f"{L0} (factor + 1, or 0x7E if the factor is 0x7F; depends on B_CALFACT) §14.3.3 p.307"),
    ("B_CALFACT_READBACK_EQ", 1, f"{L0} §14.3.3 p.306-307 (CALFACT written with ADEN = 1, ADSTART = 0), §14.12.10 p.349"),
    ("C_ADRDY", 1, f"{L0} §14.3.4 p.307 step 3"),
    ("C_ADEN", 1, f"{L0} §14.12.3 p.340"),
    ("D_EOC", 1, f"{L0} §14.3.10 p.312"),
    ("D_EOS", 1, f"{L0} §14.3.10 p.312"),
    ("D_ADSTART_AFTER", 0, f"{L0} §14.3.12 p.313, §14.12.3 p.340 (cleared at EOS in single mode, software trigger)"),
    ("D_DATA_CH5", rng(5), f"{L0} §14.5.1 Fig.44 p.320"),
    ("D_EOC_AFTER_READ", 0, f"{L0} §14.4.3 p.317 (EOC cleared by reading ADC_DR)"),
    ("D_EOS_AFTER_READ", 1, f"{L0} §14.4.4 p.317 (EOS cleared by writing 1 only)"),
    ("D_EOS_AFTER_W1", 0, f"{L0} §14.4.4 p.317, §14.12.1 p.336"),
    ("E_DATA0_CH5", rng(5), f"{L0} §14.3.8 p.311 (CHSEL1|3|5 with SCANDIR = 1: backward, 5 first; no other order is possible)"),
    ("E_EOC0_AFTER_READ", 0, f"{L0} §14.4.3 p.317"),
    ("E_DATA1_CH3", rng(3), f"{L0} §14.3.8 p.311"),
    ("E_EOC1_AFTER_READ", 0, f"{L0} §14.4.3 p.317"),
    ("E_DATA2_CH1", rng(1), f"{L0} §14.3.8 p.311"),
    ("E_EOC2_AFTER_READ", 0, f"{L0} §14.4.3 p.317"),
    ("E_EOS", 1, f"{L0} §14.4.4 p.317"),
    ("E_OVR", 0, f"{L0} §14.5.2 p.320, §14.5.3 p.321"),
    ("E_EOC_AFTER_W1", 0, f"{L0} §14.4.3 p.317 (EOC cleared by writing 1)"),
    ("E_DATA_AFTER_W1_CH1", rng(1), f"{L0} §14.4.3 p.317, §14.12.9 p.348"),
    ("F_TCIF1", 1, f"{L0} §11.6.1 p.276-278, §11.3.2 Table 51 p.266 (CxS = 0000: ADC on channel 1)"),
    ("F_CNDTR", 0, f"{L0} §11.4.4 p.270-271, §11.6.4 p.282"),
    ("F_BUF0_CH5", rng(5), f"{L0} §14.5.5 p.321 (a DMA request after each conversion); order 5, 3, 1 (SCANDIR = 1)"),
    ("F_BUF1_CH3", rng(3), f"{L0} §14.5.5 p.321"),
    ("F_BUF2_CH1", rng(1), f"{L0} §14.5.5 p.321"),
    ("F_OVR", 0, f"{L0} §14.5.5 p.321-322 (one-shot: no request after the last transfer)"),
    ("G_OVR", 1, f"{L0} §14.5.2 p.320, §14.12.1 p.336"),
    ("G_EOC", 1, f"{L0} §14.12.1 p.337 (DR not read)"),
    ("G_DR_OVRMOD0", rng(1), f"{L0} §14.5.2 p.320, §14.12.4 p.342 (OVRMOD = 0: old data kept)"),
    ("H_ADSTP_ADSTART_AFTER", 0, f"{L0} §14.3.14 p.315"),
    ("H_ADEN_AFTER_ADSTP", 1, f"{L0} §14.3.14 p.315 (the ADC stays enabled, ready for a new start)"),
    ("H_CR_AFTER_ADDIS", 0x10000000, f"{L0} §14.3.4 p.307-308, §14.12.3 p.340 (ADEN, ADDIS cleared by hardware; ADVREGEN stays 1, §14.3.2 p.305)"),
    ("H_ADRDY_AFTER_ADDIS", NK, f"{L0} §14.3.4 p.308 step 4 (clearing ADRDY after disable is 'optional'; its state is not stated)"),
    ("I_FORWARD0_CH1", rng(1), f"{L0} §14.3.8 p.311 (SCANDIR = 0: lowest channel first)"),
    ("I_FORWARD1_CH3", rng(3), f"{L0} §14.3.8 p.311"),
    ("I_FORWARD2_CH5", rng(5), f"{L0} §14.3.8 p.311"),
    ("I_RES8_CH3", rng(3, 8), f"{L0} §14.4.2 p.316, §14.12.4 p.343 (RES = 10), §14.5.1 Fig.44 p.320 (8-bit right aligned in bits 7:0); see README: §14.4.2 also says the result is always 12 bits wide"),
    ("I_RES6_LEFT_CH5", rng(5, 6, 2), f"{L0} §14.5.1 Fig.44 p.320 (ALIGN = 1, RES = 11: DR[5:0] in bits 7:2)"),
    ("I_OVR_OVRMOD1", 1, f"{L0} §14.5.2 p.320"),
    ("I_DR_OVRMOD1", rng(3), f"{L0} §14.5.2 p.320, §14.12.4 p.342 (OVRMOD = 1: DR holds the latest result)"),
    ("I_WAIT_OVR", 0, f"{L0} §14.6.1 p.323 (WAIT = 1: no new conversion until DR is read, so no overrun)"),
    ("I_WAIT_DATA0_CH1", rng(1), f"{L0} §14.6.1 p.323, Fig.46 p.323"),
    ("I_WAIT_DATA1_CH3", rng(3), f"{L0} §14.6.1 p.323 (reading DR starts the next conversion)"),
    ("I_AUTOFF_ADRDY", 0, f"{L0} §14.3.4 note p.308 (AUTOFF = 1: the ADRDY flag is not set)"),
    ("I_AUTOFF_DATA_CH5", rng(5), f"{L0} §14.6.2 p.324 (the ADC wakes up when a conversion is started)"),
    ("I_CR_AFTER_ADVREGEN0", 0, f"{L0} §14.3.2 p.305 (ADVREG disable sequence: ADEN = 0, then ADVREGEN = 0)"),
    ("I_CR_AFTER_ADEN", 0x10000001, f"{L0} §14.3.4 p.307, §14.3.2 p.305 (setting ADEN sets ADVREGEN by hardware)"),
]

U5 = "RM0456"
u575 = COMMON + [
    ("A_CR_RESET", 0x20000000, f"{U5} §33.6.3 p.1345 (reset value 0x2000 0000: DEEPPWD = 1), §33.4.6 p.1277"),
    ("A_CFGR1_RESET", 0x80000000, f"{U5} §33.6.4 p.1348 (reset value 0x8000 0000)"),
    ("A_CR_AFTER_DEEPPWD0", 0, f"{U5} §33.4.6 p.1277 step 1"),
    ("A_LDORDY", 1, f"{U5} §33.4.6 p.1277 step 2, §33.6.1 p.1342 (LDORDY: regulator ready)"),
    ("A_CR_AFTER_REGULATOR", 0x10000000, f"{U5} §33.6.3 p.1346 (ADVREGEN = 1)"),
    ("B_CR_AFTER_CAL", 0x10010000, f"{U5} §33.4.8 p.1279 step 5, §33.6.3 p.1345-1346 (ADCAL cleared by hardware; ADVREGEN and ADCALLIN as written)"),
    ("B_CALFACT2_IDX0", NK, f"{U5} §33.4.8 p.1280 (offset factors after calibration; values not given)"),
    ("B_CALFACT2_IDX9", 0x30001100, f"{U5} §33.4.8 Table 309 p.1281 (index 1001 reset value 0x3000 1100) and note p.1281 (index 1001 is reset once a calibration completes)"),
    ("C_ADRDY", 1, f"{U5} §33.4.9 p.1282 step 3"),
    ("C_ADEN", 1, f"{U5} §33.6.3 p.1348"),
    ("D_EOC", 1, f"{U5} §33.4.14 p.1286"),
    ("D_EOS", 1, f"{U5} §33.4.14 p.1286"),
    ("D_ADSTART_AFTER", 0, f"{U5} §33.4.16 p.1288, §33.6.3 p.1347 (cleared at EOS in single mode, software trigger)"),
    ("D_DATA_CH5", rng(5, 14), f"{U5} §33.4.26 Fig.237 p.1299 (14-bit right aligned), §33.6.13 p.1359"),
    ("D_EOC_AFTER_READ", 0, f"{U5} §33.4.23 p.1295 (EOC cleared by reading ADC_DR)"),
    ("D_EOS_AFTER_READ", 1, f"{U5} §33.4.24 p.1296 (EOS cleared by writing 1)"),
    ("D_EOS_AFTER_W1", 0, f"{U5} §33.4.24 p.1296"),
    ("E_DATA0_CH5", rng(5, 14), f"{U5} §33.4.11 p.1284, §33.6.9 p.1356-1357 (SQ1..3 = 5, 1, 3)"),
    ("E_EOC0_AFTER_READ", 0, f"{U5} §33.4.23 p.1295"),
    ("E_DATA1_CH1", rng(1, 14), f"{U5} §33.4.11 p.1284"),
    ("E_EOC1_AFTER_READ", 0, f"{U5} §33.4.23 p.1295"),
    ("E_DATA2_CH3", rng(3, 14), f"{U5} §33.4.11 p.1284"),
    ("E_EOC2_AFTER_READ", 0, f"{U5} §33.4.23 p.1295"),
    ("E_EOS", 1, f"{U5} §33.4.24 p.1296"),
    ("E_OVR", 0, f"{U5} §33.4.26 p.1303 (data read before the DR FIFO fills)"),
    ("E_EOC_AFTER_W1", 0, f"{U5} §33.4.23 p.1295 (EOC cleared by writing 1)"),
    ("E_DATA_AFTER_W1_CH1", rng(1, 14), f"{U5} §33.4.23 p.1295, §33.6.13 p.1359"),
    ("F_TCF", 1, f"{U5} §17.8.8 p.740, §17.4.9 p.711 (TCF set at channel completion), Table 137 p.687 (request 0 = adc1_dma)"),
    ("F_BNDT", 0, f"{U5} §17.8.12 p.750-751 (BNDT decremented to 0; LLR = 0, no reload)"),
    ("F_CH_EN_AFTER", 0, f"{U5} §17.4.2 p.694, §17.4.9 p.711, §17.8.9 p.742 (EN de-asserted by hardware at channel transfer complete)"),
    ("F_BUF0_CH5", rng(5, 14), f"{U5} §33.4.26 p.1305 (DMNGT = 01, one-shot: a request after each conversion)"),
    ("F_BUF1_CH1", rng(1, 14), f"{U5} §33.4.26 p.1305"),
    ("F_BUF2_CH3", rng(3, 14), f"{U5} §33.4.26 p.1305"),
    ("F_OVR", 0, f"{U5} §33.4.26 p.1305-1306 (one-shot: no request after the last transfer, no overrun)"),
    ("G_OVR", 1, f"{U5} §33.4.26 p.1303 (OVR once a conversion completes with the eight-stage DR FIFO full)"),
    ("G_EOC", 1, f"{U5} §33.6.1 p.1342 (data not read)"),
    ("G_DR_FIRST", rng(1, 14), f"{U5} §33.4.26 p.1303 (OVRMOD = 0: old data kept up to FIFO depth; the first read returns the first result, channel 1)"),
    ("H_ADSTP_ADSTART_AFTER", 0, f"{U5} §33.4.18 p.1289-1290"),
    ("H_ADEN_AFTER_ADSTP", 1, f"{U5} §33.4.18 p.1289 (the ADC stays enabled)"),
    ("H_CR_AFTER_ADDIS", 0x10010000, f"{U5} §33.4.9 p.1282, §33.6.3 p.1348 (ADEN, ADDIS cleared by hardware; ADVREGEN, ADCALLIN kept)"),
    ("H_ADRDY_AFTER_ADDIS", NK, f"{U5} §33.4.9 p.1282 step 4 (clearing ADRDY is 'optional'; its state after ADDIS is not stated)"),
    ("I_FIFO_OVR", NK, f"{U5} §33.4.26 p.1303 says OVR needs a full FIFO (0 here), §33.6.1 p.1342 says OVR is set when a conversion completes with EOC already set (1 here); see README"),
    ("I_FIFO0_CH5", rng(5, 14), f"{U5} §33.4.26 p.1303 (eight-stage DR FIFO: oldest data first)"),
    ("I_FIFO_EOC_AFTER_FIRST_READ", NK, f"{U5} §33.4.23 p.1295 says reading DR clears EOC; with data left in the FIFO the state is not stated"),
    ("I_FIFO1_CH1", rng(1, 14), f"{U5} §33.4.26 p.1303"),
    ("I_FIFO2_CH3", rng(3, 14), f"{U5} §33.4.26 p.1303"),
    ("I_FIFO_EOC_AFTER_3_READS", 0, f"{U5} §33.4.23 p.1295 (EOC cleared by reading DR; the FIFO is empty)"),
    ("I_RES12_CH3", rng(3, 12), f"{U5} §33.4.22 p.1295, §33.6.4 p.1351 (RES = 01: 12-bit), §33.4.26 Fig.237 p.1299 (D11..D0 in bits 11:0)"),
    ("I_RES8_CH5", rng(5, 8), f"{U5} §33.6.4 p.1351 (RES = 11: 8-bit), §33.4.26 Fig.237 p.1299"),
    ("I_LSHIFT2_CH5", rng(5, 14, 2), f"{U5} §33.4.26 Fig.239 p.1300 (14-bit data, LSHIFT = 2: D13..D0 in bits 15:2), §33.6.5 p.1352"),
    ("I_AUTDLY_OVR", 0, f"{U5} §33.4.28 p.1306-1307 (AUTDLY = 1: a new conversion starts only once DR is read)"),
    ("I_AUTDLY_DATA0_CH1", rng(1, 14), f"{U5} §33.4.28 p.1306"),
    ("I_AUTDLY_DATA1_CH3", rng(3, 14), f"{U5} §33.4.28 p.1306-1307 (reading DR lets the next conversion start)"),
    ("I_CR_AFTER_DEEPPWD", 0x20000000, f"{U5} §33.4.6 p.1277 note (setting DEEPPWD clears ADVREGEN)"),
    ("I_LDORDY_AFTER_DEEPPWD", 0, f"{U5} §33.6.1 p.1342 (LDORDY = 0: regulator disabled), §33.4.6 p.1277"),
]

PY = "PY32F030_RM"
py32f030 = COMMON + [
    ("A_CR_RESET", 0, f"{PY} §14.10.3 p.150 (reset value 0x0000 0000)"),
    ("A_CFGR1_RESET", 0, f"{PY} §14.10.4 p.151 (reset value 0x0000 0000)"),
    ("A_ISR_RESET", 0, f"{PY} §14.10.1 p.149 (reset value 0x0000 0000)"),
    ("B_CR_AFTER_CAL", 0, f"{PY} §14.3.2 p.135, §14.10.3 p.151 (ADCAL cleared by hardware when calibration completes)"),
    ("B_CALON", 0, f"{PY} §14.10.10 p.156 (CALON = 0: calibration finished)"),
    ("B_CALFAIL", 0, f"{PY} §14.10.10 p.156 (CALON = 0, CALFAIL = 0: calibration succeeded)"),
    ("C_ADEN", 1, f"{PY} §14.3.3 p.135, §14.10.3 p.151 (no ready flag exists)"),
    ("C_ISR_AFTER_ADEN", 0, f"{PY} §14.10.1 p.149 (all ISR flags are conversion or watchdog events; none is set by enabling)"),
    ("D_EOC", 1, f"{PY} §14.3.8 p.137"),
    ("D_EOSEQ", 1, f"{PY} §14.3.8 p.137"),
    ("D_ADSTART_AFTER", 0, f"{PY} §14.3.11 p.138, §14.10.3 p.151 (cleared after EOSEQ in single mode, software trigger)"),
    ("D_DATA_CH5", rng(5), f"{PY} §14.5.1 p.143 (12-bit right aligned)"),
    ("D_EOC_AFTER_READ", 0, f"{PY} §14.4.2 p.141, §14.10.1 p.149 (EOC cleared by reading ADC_DR)"),
    ("D_EOSEQ_AFTER_READ", 1, f"{PY} §14.4.3 p.141 (EOSEQ cleared by writing 1 only)"),
    ("D_EOSEQ_AFTER_W1", 0, f"{PY} §14.4.3 p.141"),
    ("E_DATA0_CH5", rng(5), f"{PY} §14.3.6 p.136-137 (CHSEL1|3|5, SCANDIR = 1: from channel 11 down, 5 first; no other order is possible)"),
    ("E_EOC0_AFTER_READ", 0, f"{PY} §14.4.2 p.141"),
    ("E_DATA1_CH3", rng(3), f"{PY} §14.3.6 p.137"),
    ("E_EOC1_AFTER_READ", 0, f"{PY} §14.4.2 p.141"),
    ("E_DATA2_CH1", rng(1), f"{PY} §14.3.6 p.137"),
    ("E_EOC2_AFTER_READ", 0, f"{PY} §14.4.2 p.141"),
    ("E_EOSEQ", 1, f"{PY} §14.4.3 p.141"),
    ("E_OVR", 0, f"{PY} §14.5.2 p.143, §14.5.3 p.144"),
    ("E_EOC_AFTER_W1", 0, f"{PY} §14.4.2 p.141 (EOC cleared by writing 1)"),
    ("E_DATA_AFTER_W1_CH1", rng(1), f"{PY} §14.4.2 p.141, §14.10.9 p.155-156"),
    ("F_TCIF1", 1, f"{PY} §11.4.1 p.104, §10.1.3 p.97 (DMA1_MAP = 00000: ADC), §11.3.7 表 11-3 p.103"),
    ("F_CNDTR", 0, f"{PY} §11.3.1 p.100, §11.4.4 p.106 (decremented after each transfer; 0 at the end, not circular)"),
    ("F_BUF0_CH5", rng(5), f"{PY} §14.5.5 p.145 (a DMA request after each conversion); order 5, 3, 1 (SCANDIR = 1)"),
    ("F_BUF1_CH3", rng(3), f"{PY} §14.5.5 p.145"),
    ("F_BUF2_CH1", rng(1), f"{PY} §14.5.5 p.145"),
    ("F_OVR", 0, f"{PY} §14.5.5.1 p.145 (one-shot: no request after the last transfer)"),
    ("G_OVR", 1, f"{PY} §14.5.2 p.143, §14.10.1 p.149"),
    ("G_EOC", 1, f"{PY} §14.10.1 p.149 (DR not read)"),
    ("G_DR_OVRMOD0", rng(1), f"{PY} §14.5.2 p.144, §14.10.4 p.152 (OVRMOD = 0: old data kept)"),
    ("H_ADSTP_ADSTART_AFTER", 0, f"{PY} §14.3.13 p.139 (ADSTP and ADSTART cleared by hardware)"),
    ("H_ADEN_AFTER_ADSTP", 1, f"{PY} §14.3.13 p.139 (the ADC goes idle, ready for the next conversion)"),
    ("H_EOC_AFTER_ADSTP", 0, f"{PY} §14.3.13 p.139 (conversion aborted, sequence reset, ADC idle)"),
    ("I_FORWARD0_CH1", rng(1), f"{PY} §14.3.6 p.137 (SCANDIR = 0: channel 0 upward)"),
    ("I_FORWARD1_CH3", rng(3), f"{PY} §14.3.6 p.137"),
    ("I_FORWARD2_CH5", rng(5), f"{PY} §14.3.6 p.137"),
    ("I_OVR_OVRMOD1", 1, f"{PY} §14.5.2 p.143"),
    ("I_DR_OVRMOD1", rng(3), f"{PY} §14.5.2 p.144, §14.10.4 p.152 (OVRMOD = 1: DR holds the latest result)"),
    ("I_WAIT_OVR", 0, f"{PY} §14.6.1 p.145 (WAIT = 1: no new conversion until DR is read or EOC cleared)"),
    ("I_WAIT_DATA0_CH1", rng(1), f"{PY} §14.6.1 p.145, Fig.14-11 p.146"),
    ("I_WAIT_DATA1_CH3", rng(3), f"{PY} §14.6.1 p.145 (reading DR starts the next conversion)"),
    ("I_LEFT12_CH3", rng(3, 12, 4), f"{PY} §14.5.1 p.143 (ALIGN = 1, 12-bit: DATA[11:0] in bits 15:4)"),
    ("I_ADEN_AFTER_W0", 1, f"{PY} §14.10.3 p.151 (ADEN is rs), §1 p.18 (rs: writing 0 has no effect)"),
    ("I_DATA_AFTER_W0_CH3", rng(3), f"{PY} §14.10.3 p.151 (ADC still enabled: ADSTART allowed)"),
]

CHIPS = {"f103": (f103, "STM32F103"), "f407": (f407, "STM32F407"), "g431": (g431, "STM32G431"), "c011": (c011, "STM32C011")}
CHIPS.update({"l151": (l151, "STM32L151"), "l0x3": (l0x3, "STM32L053 (L0x3)"), "u575": (u575, "STM32U575 (ADC1)"), "py32f030": (py32f030, "PY32F030")})
RES_BITS = {"u575": 14}  # default 12


def word_block(spec):
    lines = [f"#define W_{n} {i}" for i, (n, _, _) in enumerate(spec)]
    lines.append(f"#define N_WORDS {len(spec)}")
    return "\n".join(lines)


def main():
    summary = {}
    for c, (spec, chip) in CHIPS.items():
        names = [n for n, _, _ in spec]
        assert len(names) == len(set(names)), c
        cpath = os.path.join(T, c + ".c")
        src = open(cpath).read()
        m = re.search(r"(/\* BEGIN WORDS[^\n]*\n)(.*?)(/\* END WORDS \*/)", src, re.S)
        assert m, c
        new = src[: m.start(2)] + word_block(spec) + "\n" + src[m.end(2):]
        if new != src:
            open(cpath, "w").write(new)
        used = set(re.findall(r"\bW_([A-Z0-9_]+)\b", new)) - {"ORDS"}
        missing = [n for n in names if n not in used]
        undefined = sorted(used - set(names) - {"N_WORDS".replace("W_", "")} - {"N"})
        results = [{"word": i, "name": n, "expect": e, "source": s} for i, (n, e, s) in enumerate(spec)]
        doc = {"chip": chip, "vref_volts": VREF, "inputs": INPUTS, "resolution_bits": RES_BITS.get(c, 12),
               "result_base": "RAM_BASE + 0x100", "results": results}
        with open(os.path.join(T, c + ".expected.json"), "w") as fh:
            json.dump(doc, fh, indent=1)
            fh.write("\n")
        # sources.md: expectations, then each register write in the firmware (lines carrying "S:")
        out = [f"# {chip} ADC test: sources", "",
               "Every expectation and every register write in `%s.c`, with the reference-manual section and page." % c,
               "", "## Expectations (word index at RAM_BASE + 0x100)", ""]
        for i, (n, e, s) in enumerate(spec):
            shown = ("0x%08X" % e) if isinstance(e, int) and e >= 0x10000 else json.dumps(e)
            out.append(f"- word {i} `{n}` = {shown}: {s}")
        out += ["", "## Register writes in the firmware", ""]
        for ln, line in enumerate(new.splitlines(), 1):
            mm = re.search(r"/\* S: (.*?) \*/", line)
            if mm:
                stmt = line[: mm.start()].strip()
                out.append(f"- line {ln}: `{stmt}` — {mm.group(1)}")
            elif re.search(r"R32\([^)]*\)\s*(\||&|\^)?=[^=]", line) and "OUT[" not in line and "BUF[" not in line:
                print("WRITE WITHOUT SOURCE", c, ln, line.strip())
        out += ["", "## Timeout codes", ""]
        for ln, line in enumerate(new.splitlines(), 1):
            for code_ in re.findall(r"0xE[0-9A-F]{3}\b", line):
                out.append(f"- `{code_}` (line {ln}): `{line.strip()[:110]}`")
        with open(os.path.join(T, c + ".sources.md"), "w") as fh:
            fh.write("\n".join(out) + "\n")
        nk = sum(1 for _, e, _ in spec if e == NK)
        summary[c] = (len(spec), nk, missing, undefined)
    for c, (n, nk, missing, undefined) in summary.items():
        print(c, "words", n, "not known", nk, "unused", missing, "undefined", undefined)


main()
