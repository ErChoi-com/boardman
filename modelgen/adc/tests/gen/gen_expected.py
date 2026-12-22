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

CHIPS = {"f103": (f103, "STM32F103"), "f407": (f407, "STM32F407"), "g431": (g431, "STM32G431"), "c011": (c011, "STM32C011")}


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
        doc = {"chip": chip, "vref_volts": VREF, "inputs": INPUTS, "resolution_bits": 12,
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
