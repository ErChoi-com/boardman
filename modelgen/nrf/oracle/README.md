# Event times from BabbleSim's nRF52833 models
`events.csv` (`scenario,time_us,event`) is what BabbleSim's own models do in 72 register-level scenarios; no Zephyr and no CPU image is involved. MIT; the fetched code is Apache-2.0/BSD and isn't copied here.
Run: `./build.sh [work dir]` (Ubuntu x86-64; git, make, gcc, gcc-multilib, python3; about a minute and 450 MB), then `./run.py [work dir] [scenario ...]` (under a second; repeat runs are byte-identical).
Commits: BabbleSim base b40fdb2, ext_2G4_libPhyComv1 c8e8089, ext_2G4_phy_v1 b0e49ae, channel NtNcable 20a38c9, modem_magic d8281ac, ext_libCryptov1 da24601, ext_nRF_hw_models 8cde974; nrfx 5822caf; Zephyr 6ca1ee1 (only its native simulator).
**Rows.** Events carry Nordic's names, logged before the tasks they trigger over PPI. `AIR_START` is the instant the preamble's first bit starts, `AIR_END` the instant the CRC's last bit has ended, `AIR_CUT` a packet broken off; they come from the radio channel's own dump, sorted last in their microsecond. `bytes` is header to CRC, not whitened. `REG`/`MEM` rows are read at the end. Time 0 is the START of TIMER0 (of TIMER1 or RTC0 where there is no TIMER0).
## What these models don't check: don't take it from here
- Silicon: no published comparison with a real chip was found; times are rounded to 1 us. Known off: 2M ramp-down is 6 us (their comment: the manual has 4); 2M default ramp-up with TIFS 140 (Zephyr measured 145).
- Whitening (start value ignored), CRC polynomial (always Bluetooth's), CRC address skip; any packet format but LFLEN 8, S0LEN 1, S1LEN 0, BALEN 3, logical address 0 stops the program.
- SYNC, FRAMESTART and PHYEND are at the wrong time (at ADDRESS/END); RSSIEND is instant; DEVMATCH/DEVMISS come with ADDRESS, before the address bits; PACKETPTR isn't double-buffered; received bytes are in RAM from ADDRESS on.
- CCM takes no time (real: key stream and data rate); ENDCRYPT on receive comes at the packet's end by a side call. HFCLK/LFCLK start at once, and the radio runs without HFCLK. RNG times are constant averages.
- RTC: no TICK (`rtc_tick` has none for that reason), no task delay, compares rounded up. TIMER: compares rounded up to 1 us (`timer_p0_fraction` is there to show that, not as a reference); one timer's ties run from the highest CC to the lowest.
- The order of events inside one microsecond is the models' own. RXCRC here is the three octets as sent, first lowest. AAR takes 1 + 6 us per key tried.
## Common set-up
Radio: 2402 MHz, address 0x8E89BED6, CRCINIT 0x555555, TIFS 150, shorts READY_START + END_DISABLE, TIMER0 at 1 MHz and 32 bits, CC[0] = 100 starts TXEN (PPI 20) or RXEN (PPI 21). Sent header: 0x02, length; payload 0, 1, 2... `fast`/default is MODECNF0.RU: default only in `slow` and `tifs150`. 1m/2m is MODE (preamble 1/2 octets). "Partner at T" = its preamble starts at T us. Unused CC registers stay 0.
## Scenarios
- `tx_<1m|2m>_<fast|slow>_p<L>`: send L octets. `tx_*_bcc`: L 9, ADDRESS_BCSTART, BCC 16. `tx_1m_disable_mid`/`stop_mid`: L 37, TIMER0 CC[1] = 300 does DISABLE (PPI 22) / STOP.
- `rx_*_ok`, `_slow_ok`, `_badcrc`: also ADDRESS_RSSISTART; partner at 300, L 37 (badcrc: lowest bit of the first CRC octet flipped). `rx_*_bcc`: the same with ADDRESS_BCSTART, BCC 64.
- `rx_1m_otheraddr`: partner uses 0x71764129; `_late`: partner at 130, before READY; both DISABLE at 1000 (PPI 22). `_disable_mid`: partner at 300, DISABLE at 500.
- `rx_1m_devmatch`/`devmiss`: partner at 300, L 12; DAP[0] 0x0504, DAB[0] 0x03020100 / 0x03020155, DACNF 1.
- `rxtx_tifs150_*`: RXEN, partner at 400 (L 9), DISABLED_TXEN, PACKETPTR unchanged, so the packet is sent back. `rxtx_fast_1m`: the same with fast ramp-up, where TIFS has no effect.
- `txrx_tifs150_*`: send L 9, DISABLED_RXEN; partner (header 0x01, L 9) 150 us after the sent packet's end: at 544 (1m), 471 (2m).
- `chain_*`: send L 9, TXEN by PPI ch 0 (fork: TIMER1 START, 16 MHz); READY, ADDRESS, PAYLOAD, DISABLED capture into TIMER1 CC[0..3]; PPI 26, 27 capture ADDRESS, END into TIMER0 CC[1], CC[2].
- `ccm_encrypt`: software starts KSGEN at 100, ENDKSGEN_CRYPT; Core spec sample key, IV, 27-octet payload (Vol 6 Part C 1), counter 1, direction 1, header 0x0E. `ccm_tx_1m`: the same by PPI 24 (READY), radio with S1INCL sends OUTPTR.
- `ccm_rx_1m`, `_badmic`, `_badcrc`: partner at 300 sends that ciphertext (badmic: bit 0 of payload octet [5] flipped, CRC right); S1INCL, PPI 24 and 25, INPTR = PACKETPTR.
- `aar_match`: START at 100 by PPI, 3 keys, the second is the spec's (Vol 3 Part H D.7), its address at ADDRPTR + 3; `aar_nomatch`: 1 wrong key. `aar_rx_1m`: partner at 300 sends that address (header 0x40, L 6), S1INCL, BCC 64, PPI 23.
- `timer_p<P>_clear`: TIMER1, PRESCALER P, COMPARE0_CLEAR, CC[0]/CC[1] = 1600/800 (P 0), 800/400 (1), 100/37 (4, 5), 4/3 (9); `p0_fraction` 1601/807. `p4_stop`: COMPARE0_STOP, 100/120. `8bit_wrap`: BITMODE 8 bits, P 4, CC[0] 200.
- `timer_count`: TIMER1 (P 4) every 50 us counts TIMER2 (counter, CC 3 and 5) by PPI. `timer_stop_start`: TIMER1 (P 4, CC[0] 180) stopped at 100 and started at 250 by TIMER0 over PPI.
- `ppi_group`: TIMER0 CC 100/200/300/400, COMPARE3_CLEAR; ch 0 CC0->EGU0[0], 1 CC2->EGU0[1], both in CHG0; 2 CC1->CHG0.DIS, 3 CC3->CHG0.EN, 4 CC2->EGU0[2]. `_oneshot`: TIMER0 clears every 100; ch 0 ->EGU0[0], fork disables its own group.
- `rtc_*`: RTC0, first 32 kHz edge at 0, EVTEN for all shown; PRESCALER, CC[0], CC[1]: `compare`, `tick` 0, 3, 10; `prescaler7` 7, 2, 5; `trigovrflw` 0, 2, 0xFFFFF8, TRIGOVRFLW right after START; `clear` 0, 16, 5, CLEAR at 200 by PPI; `overflow` 0, 0xFFFFFF, 2 (512 s).
- `rng_raw`/`bias` (DERCEN)/`short_stop` (VALRDY_STOP): START at 100 by PPI. `temp`, `ecb` (FIPS-197 C.1): started by software at 100; `ecb_stop`: STOPECB at 103.
