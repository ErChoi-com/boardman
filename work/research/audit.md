# Audit (2026-12-22)
Method: claims checked against sources; nothing executed (no Renode/KiCad/test run). "Read" = I opened the cited lines or file. Versions: repo HEAD dbfe52d; Renode v1.17.0 -> renode-infrastructure 066a7f13c, v1.17.1 -> 137582ff0 (infra master used by some slice 6 reads is 571582e06, not a release). "Not opened" is stated where it applies.

## VERDICTS

### Slice 1 (repo tools)
C1.1 | VERIFIED | routing.py:84-91.
C1.2 | VERIFIED | guided_route.py:36-52. The "diff pairs / length" half is only the plan's diff_pairs {p,n,gap,width}; no length-match key in the docstring.
C1.3 | VERIFIED (the texts disagree) | README known-limits "Zones added after routing leave those pads unconnected" vs docstring "add the zone (add_zone) before or after". The docstring also says a pad closed in by the run's *own* tracks is rescued, and with ripup='none' existing copper never moves. Which holds in practice: not run.
C1.4 | VERIFIED | pcb_extra.py:131-134.
C1.5 | VERIFIED | app.py:376-384.
C1.6 | VERIFIED, one correction | placer.py:1403. place_anneal.py:782-784 raises only when a fixed part lies outside an assigned *region*, not whenever its courtyard "does not fit".
C1.7 | VERIFIED | panelize.py:188, 219, 227.
C1.8 | VERIFIED | layout.py:324.
C1.9 | VERIFIED; README STALE | sch_router.py:521-522 "Rip-up and reroute: ... routed again with the failed nets first ... fewest labels wins"; README says "no rip-up and reroute". The README's second half (boxed-in nets get labels) is still true.
C1.10 | VERIFIED | sch_router.py:516-523.
C1.11 | VERIFIED | schematic.py:768-773; README agrees. Not stale.
C1.12 | VERIFIED | sch_power.py:85-89.
C1.13 | VERIFIED | explore_sch.py:206-209. README agrees.
C1.14 | VERIFIED; README STALE as worded | sch_tidy.py:1 "Automatic schematic re-layout", tidy_schematic at 1296. Only copper's engine is unported.
C1.15 | VERIFIED, wording fix | PROFILES = jlcpcb, generic; FAB_LIMITS = exactly jlcpcb, pcbway, oshpark (no "and others").
C1.16 | VERIFIED | fab.py:175-176.
C1.17 | VERIFIED | fab.py:26, 286-288.
C1.18 | VERIFIED | _libedit.py:226-232.
C1.19 | VERIFIED | suppliers.py:56-68, SnapshotSupplier only. attributes() is a third, optional method.
C1.20 | VERIFIED | cost.py:3-8.
C1.21 | VERIFIED | partscore/README.md:49-51.
C1.22 | VERIFIED | gamepad README:29-30, 38-41.
C1.23 | VERIFIED | pcb_vias_arcs.py:4-7, 353.
README "no noise" (conflict/handoff) | STALE, confirmed | simulate.py:176 `_ANALYSES = ("op","tran","ac","dc","noise")`, _noise_cmd:222, _noise_result:457. No pole-zero: that half stands.

### Slice 2 (simulation, modelgen)
C2.1-C2.4 | VERIFIED | cosim.py:38-85. NOT_MODELLED's reason "Renode has no USB device for the chip" is true of the shipped F072 platform file, but the class now exists in 1.17.1 (see C6.1).
C2.5 | VERIFIED | no @mcp.tool; not in the kicad_mcp/__init__.py import list; only importer is tests/test_cosim_gamepad.py:35-36.
C2.6 | VERIFIED | circuit_props.py:692-699.
C2.7 | VERIFIED | lines 151, 172, 202-207 read.
C2.8, C2.9 | VERIFIED | analog_check.py:61-67 (policy text; 1525-1530 not opened).
C2.10 | VERIFIED (policy, coverage) | stress.py:20-22, 730-733; 804/854 not opened.
C2.11 | CONTRADICTED in part | not "silent": simulate.py:293-295 appends each to `skipped`, which results return. Missing-model hint not opened.
C2.12 | VERIFIED | file search finds no .lib/.mod/.cir.
C2.13 | VERIFIED, and understated | firmware.py:72-77 has 12 patterns, but the regexes are wider than the family text (`^STM32F0` any F0, `^STM32F4` any other F4, F100-F103, F745/F756-type). Not said by the slice: Renode 1.17.1 already ships CPU files the list omits (stm32g0, h743, h747, l071, l151, l552, wba52, w108; nxp-k6xf, s32k*, renesas-*, sam*, imxrt*, max32652, RISC-V...); ls-tree of platforms/cpus.
C2.14 | VERIFIED, conflict RESOLVED by source | `SetVoltage` is an extension on IADC (infra Main/Peripherals/Sensor/IADC.cs). STM32F0_ADC and STM32H7_ADC derive from STM32_ADC_Common, which is IADC -> volts work, so the comment at firmware.py:92-93 is wrong for H7. STM32_ADC (stm32f777, stm32l071/l072) is not IADC and offers only FeedSample -> bench's SetVoltage (bench.py:694) cannot work there. The F103, F4, F412, F429, F746 and nRF52840 files declare no ADC at all. So bench's ADC_TABLE_CPUS (10 CPUs) promises more than Renode has.
C2.15 | VERIFIED | firmware.py:658-670. stm32f0.repl:254-255 only Tags USB and its SRAM.
C2.16, C2.17 | VERIFIED | firmware.py:930-933; renode_parts.py:61; renode_stub.py:284.
C2.18 | VERIFIED | 7 tables; renode_classes.json classes=82, cpus=12.
C2.19 | VERIFIED | register_check.py:119-126.
C2.20 | VERIFIED | C2.21 | VERIFIED | fw_props.py:26, 94-127.
C2.22 | VERIFIED | grep of kicad_mcp finds modelgen only in renode_stub.py:30-32 (docstring); renode_cpu:468; _cpu_texts reads <Renode>/platforms/cpus/<cpu>.repl only. Scope it: this is the *chip* (svdrepl/newchip) output. The register-table generator IS reachable: it lives in kicad_mcp/renode_stub.py and export_renode/run_firmware use it.
C2.23 | VERIFIED (inputs, README); newchip usage lines not opened.
C2.24 | VERIFIED | svdrepl.py:669+; merge_report "Single output taken as the interrupt", "Shared-interrupt combiners lost".
C2.25 | VERIFIED | merge_report, new_chips "Neither is used by the models yet".
C2.26 | VERIFIED | local_fixes.md "still reads only the first SVD".
C2.27 | WEAK on detail | numbers match README, but 6/20 is an older set and is superseded in relevance by 21/21 hybrids; do not present 6/20 as current. "Some have ADC": the table shows ADC "converts" but reads 0 as no voltage was fed. README: UART 8, timer 7, GPIO 6 of 9.
C2.28 | VERIFIED | README; measured with Renode 1.17.0.

### Slice 3 (tests, CI)
Logs are PR 18: merge of 2939c1b into 2ad8e4d (log "HEAD is now at 480358f"). HEAD is one or two commits later; this closes the slice's "which commit" gap. Totals: Ubuntu 17 failed, 908 passed, 1 skipped, 1 error (2 h 04) + smoke_test; Windows 35 failed, 875 passed, 16 skipped, 1 error (2 h 11), all 11 scripts pass.
C3.1 | VERIFIED | tests.yml:33 vs README install block.
C3.2 | VERIFIED but misleading | Renode *is* installed on Windows by a later step (portable zip); ARM GCC is not.
C3.3 | VERIFIED | 1.17.1 in CI; 1.17.0 in README. modelgen/README also names 1.17.1.
C3.4 | VERIFIED (workflow).
C3.5 | PART VERIFIED, PART CONTRADICTED | Log confirms "arm-none-eabi-gcc is needed" for the 6 cosim and 2 firmware_inputs tests on both OSes. But e2e test_09, 09b, 12 on Ubuntu fail with "**renode is not installed or not on PATH**": test_board_e2e.py:103-107 uses shutil.which("renode") while CI only sets $RENODE. Installing ARM GCC alone will not fix them; Renode must also be on PATH (or `need` must honour RENODE). ARM GCC would be the next failure.
C3.6 | PART CONTRADICTED | Missing models confirmed for the 2 render tests and test_10b (/usr/share/kicad/3dmodels absent). But both test_exports failures also stop on "**PLY export is not supported before OCCT 7.7.0**": Ubuntu 24.04 ships libocct 7.6.3. test_3d_board_only (unexplained in the slice) is this alone. kicad-packages3d will not clear either test.
C3.7 | VERIFIED (raise med -> high) | log: "Error while finding module specification for 'kicad_mcp.explore_core' (No module named 'kicad_mcp')" from KiCad's python.exe; code at HEAD explore_core.py:346-349. Log text ties the module error to most of the 9; test_a_rail_named_here_is_the_same_rail... fails with hard_failures netlist_changed and unwired_part instead, so its cause is not established. Do not promise the branch fixes all 9.
C3.8 | CONTRADICTED on cause | the first failure is named: "**kicad-cli is not installed or not on PATH**" at test_02; the rest cascade. bash finds it (`kicad-cli version` passes), Python's shutil.which does not. Likely cause (inferred): the workflow writes the POSIX form "/c/Program Files/KiCad/10.0/bin" to GITHUB_PATH, whereas RENODE is converted with cygpath -w. Fixing it will also un-skip Windows tests gated on kicad-cli (16 skips), so new failures may appear.
C3.9 | VERIFIED, explained on Linux | real drawing failure: "wires_cross ... (11 crossings on the sheet, max_crossings 0)". The Windows failure of the same test is only the C3.8 cascade.
C3.10 | RESOLVED | the ERROR is conftest's stray-file teardown: "test wrote files into the repository: examples/gamepad-two-stick/board/gamepad.kicad_prl" (candidate confirmed). smoke_test: StopIteration at line 65, hard-coded C:\Program Files\KiCad\10.0\share\kicad\demos; its tool calls all passed first.
C3.11 | RESOLVED | test_fw_props ERROR = the same gamepad.kicad_prl teardown. test_check_3d_models: 8.3 short path vs long path (RUNNER~1 vs runneradmin), test-side comparison. test_checkpoints does not fail in this log; its main-branch cause stays unknown.
C3.12 | VERIFIED | pytest.ini python_files=test_*.py; 12 *_test.py less TEMPLATE = 11.
C3.13 | VERIFIED (code) / UNSUPPORTED (315 MB, "speed risk" size) | conftest.py:39-41. No timing; do not claim it explains the 2-hour run.
C3.14, C3.15 | VERIFIED | no packaging files; app.py:14 imports wx. Ubuntu's kicad package pulls python3-wxgtk4.0 (CI log).
C3.16 | WEAK, not fully checked | requirements read; live.py lazy import confirmed.
C3.17 | VERIFIED | 0 tags, no changelog.
C3.18 | VERIFIED | app.py:343-368.
C3.19 | CONTRADICTED on count | the CI log prints "**125 tools:**" on the live list, matching README; the ~118 estimate is wrong. (346 decorators outside legacy: confirmed.)
C3.20 | VERIFIED, with context | profiles are opt-in. The "~64k tokens" comment is about 300+ tools *before* families; it is not the size of today's 125-tool list, which nobody measured.
C3.21 | VERIFIED for app.py:24-27 and bench.py:87; legacy/freerouting.py and cosim_spice.py not opened. C3.22 | VERIFIED | app.py:36-45.
C3.23 | VERIFIED as cause (raise low -> high) | log: "FileNotFoundError: libngspice not found: install ngspice's shared library or set NGSPICE_LIB". Fix lever: KICAD_BIN or NGSPICE_LIB on Windows CI.
C3.24 | VERIFIED | 2 commits, 42 files, +101181/-216. Boundary test allows a listed set of existing importers (ALLOWED), so it blocks *new* ones and stale entries. cli.py:58-68 fixes the explore launcher. Its conflict with HEAD's 3 commits not checked.
C3.25 | VERIFIED. C3.26 | VERIFIED (diff).

### Slice 4 (KiCad)
C4.1 | VERIFIED | pcbnew-10.0.9.py:62-66.
C4.2 | VERIFIED | GitLab API: 65a442b1d2, 2026-03-22, +154/-97145, "The IPC API will be used going forward. Fixes #9078".
C4.3 | VERIFIED and gap closed | master root CMakeLists.txt and pcbnew/CMakeLists.txt have no "swig"; only find_package(PythonInterp) as a build tool. No pcbnew Python module is built. "_pcbnew" there is the kiface name.
C4.4 | VERIFIED | 10.0 and tag 10.0.9: common/swig/kicad.i and pcbnew/python/swig/pcbnew.i return 200.
C4.5, C4.6 | VERIFIED | kicad-python README. Also official docs (below).
C4.7 | VERIFIED | command_api_server.cpp:54, optional path preload + --socket.
C4.8 | VERIFIED | file is 404 at 10.0.9 and branch 10.0.
C4.9 | VERIFIED | kipy/kicad.py:175-198,231; 0 "headless" in wheel 0.9.3. PyPI latest is 0.9.3 (2026-12-01), so no released client can start the headless server yet.
C4.10 | VERIFIED, understated | 10.0 proto is a stub. Master's handler (eeschema/api/api_handler_sch.cpp:147-209) also registers GetItems, Save/SaveAs/Revert, selection, netlist, ERC task, export jobs, variants, UpdateSchematicFromBoard. Schematic *editing* is there too: Create/Update/DeleteItems are registered in the shared base (common/api/api_handler_editor.cpp:39-41) and implemented for schematics (api_handler_sch.cpp:1357, 1827); both functions are present at tag 11.0.0-rc1. Which item types they accept, and behaviour headless, not tested.
C4.11 | VERIFIED | schematic.py:106, 617. C4.12 | VERIFIED | 44 vs 60. Master PCB handler includes DRC task, zone refill, Gerber/drill/STEP-type jobs, Specctra session import, design rules.
C4.13 | VERIFIED. C4.14 | VERIFIED (proto; wrapper unread).
C4.15-C4.18 | VERIFIED in part | command names match 10.0 source; docker help not rerun.
C4.19 | understated | variants also apply to sch export bom/netlist/plots and pcb render in 10.0 (command_sch_export_*.cpp).
C4.20 | VERIFIED | COMMAND() lists compared.
C4.21 | VERIFIED but incomplete | it missed tag **11.0.0-rc1 (2026-12-15)**.
C4.22 | now VERIFIED for RC1; date UNSUPPORTED | official site source, content/blog/2026/release-11.0.0-rc1.adoc, dated 2026-12-16: "Version 11.0.0 will be released soon unless critical issues are found". At tag 11.0.0-rc1: SWIG files 404, no "swig" in CMake, command_api_server.cpp present, schematic proto has 5 messages. So all three changes are in the 11.0 RC, not just "master". "February 2027" has no primary source: do not use.
Slice 4 GAP "dev-docs has no IPC hits" | CONTRADICTED | the clone has content/apis-and-binding/: pcbnew page: SWIG "deprecated as of KiCad 9.0 ... current plan is to remove the SWIG bindings in KiCad 11.0"; IPC page: headless "added for KiCad 11", plotting/export via IPC "KiCad 11 and up", no plan for a standalone file library.

### Slice 5 (model sources)
C5.1, C5.4 | not opened. C5.2 | VERIFIED | LICENSE:1-5. C5.3 | VERIFIED.
C5.5, C5.7, C5.29 | not opened.
C5.6, C5.8, C5.9, C5.10 | WEAK | snippets only. Do not quote the numbers.
C5.11 | VERIFIED no code ("Coming soon..."); method and numbers WEAK.
C5.12 | VERIFIED | v1.0.0, Python 3.11+. C5.13 | VERIFIED | cs_exporter.py:232-248, plus WriteZeroToToggle and WriteToClear. C5.14 | VERIFIED (404).
C5.15 | VERIFIED | LICENSE-MIT and LICENSE-APACHE in the generator repo.
C5.16 | counts VERIFIED (1778 / 516); licence statement CONTRADICTED | stm32-metapac/Cargo.toml:5 in the *generated* repo says "MIT OR Apache-2.0", and its README says it is output of stm32-data (same licence). True only that no LICENSE file sits at the root; data derives from ST's CubeDB/HAL files, whose terms were not checked.
C5.17-C5.19 | VERIFIED | parsed. L053R8 DMA1: CH1 -> DMA1_Channel1 (9); CH2, CH3 -> DMA1_Channel2_3 (10); CH4-7 -> DMA1_Channel4_5_6_7 (11). Same on L072CB and F072CB. This is exactly the data merge_report's lost-combiner gap lacks. Caveats: (a) `request` is absent on F0, which uses `remap` {register, field, value}; (b) signals over-list (TIM2 "BRK"/"COM", USB "OHCI" on an L0), so names are not proof the hardware has them.
Coverage | 1778 chips, 28 families (F0-F4, F7, G0, G4, G5, H5, H7, H7P, L0, L1, L4, L4+, L5, C0, C5, U0, U3, U5, N6, WB, WB0, WBA, WL, MP1); every chip has peripheral interrupts. ST only.
C5.20 | not re-parsed. C5.21 | VERIFIED for F4 and L0.
C5.22 | not re-parsed; consistent. C5.23, C5.24 | file count 2282 VERIFIED; rest not opened.
C5.25, C5.26 | VERIFIED | stm32l0.dtsi:174, 285; nxp_k66.dtsi:30-40.
C5.27 | VERIFIED as synthesis for STM32; omits dts2repl (below). C5.28 | stated gap, correct.

### Slice 6 (Renode)
C6.1 | CONTRADICTED on the interrupt; rest mostly right. Read STM32_USB.cs at 137582ff0 in full:
 - Class is **absent in 1.17.0** (added by 5474222a6; 1.17.0 has only STM_USB, the OTG core later renamed). So it needs 1.17.1; README installs 1.17.0.
 - It carries all three transfer kinds. SetupPacketWrite checks EP_TYPE=Control, sets SETUP, TX=NAK, DTOGs, copies 8 bytes to packet memory. TryRead (IN) returns the buffer when STAT_TX=VALID, sets NAK, CTR_TX, toggles DTOG. Write (OUT) needs STAT_RX=VALID, copies data, sets NAK, CTR_RX.
 - The **correct-transfer interrupt works**: UpdateInterrupts scans endpoints, sets EP_ID and DIR, and raises IRQ when CTRM (CNTR bit 15) is set; ISTR.CTR reads live. "Only the USB-reset interrupt is ever raised" is false. Reset is raised by ConnectUSB and FRES.
 - No descriptors in the model is correct design, not a gap: firmware answers them.
 - Missing: SOF, ESOF, suspend, resume, wakeup, error interrupts; frame number register; double-buffer and isochronous; STALL is not reported to the host (TryRead returns false, same as NAK, so the host waits); battery charging and LPM only tagged.
 - Bug in 1.17.1: BL_SIZE=1 buffer size computed as blocks*32, should be (blocks+1)*32, so a 64-byte buffer is seen as 32 and longer OUT packets are truncated with the full count reported. Fixed after the release (2d0b4033b and f5fb45af0, 2026-12-09).
 - Only platforms/cpus/stm32l552.repl instantiates it (usb @ 0x4000d400, 1 KB ArrayMemory, nvic@73). F0 (incl. the example's F072) still only Tags USB; it would need a .repl overlay adding the class, packet RAM at 0x40006000 and the IRQ. Fit to F0's register use is plausible, not tested; F103's packet memory layout differs. I found no Renode robot test that uses this class.
C6.2 | the two "defects" are OVERSTATED | DesignWare_USB_OTG.cs:368-377: only the *name strings* are swapped; bits 0-8 map to IN endpoints and 16-24 to OUT, as the hardware has them: cosmetic. Lines 419-420: the EP1-dedicated IN/OUT masks do bind to throwaway instances (true), and DeviceEpEachInterrupt is tagged, so only firmware using the dedicated EP1 interrupt is affected. Host mode, DMA, soft reset unimplemented: verified. DMA not supported matters for HAL builds with dma_enable.
C6.3-C6.6 | WEAK | only skimmed; Cadence and NRF_USBD wrap USBDeviceCore as stated. MPFS_USB is a *host* container for IUSBDevice.
C6.7 | VERIFIED (mouse: one interrupt-IN endpoint, 4 bytes).
C6.8 | VERIFIED | USBIPServer.cs. Two missed limits, both from code: see next.
C6.9 | WEAK (docs unread); one-way confirmed by code.
C6.10 | VERIFIED; conflict resolved | line 400 `Speed = (int)USBSpeed.High, // this is hardcoded`, unchanged since 2019. The 1.15.3 changelog fix did not remove it. A full-speed device is announced as high speed.
C6.11 | CONTRADICTED | Renode v1.17.1 tests/platforms/nucleo_h753zi.robot "Should Communicate Over USB" runs a Zephyr USB-CDC shell on usb2 (DesignWare_USB_OTG) both ways through USB_UART. RAMN CDC tests also exist. So firmware-driven devices already work against Renode's *own* emulated host.
USB/IP to a real Linux host with these controllers | expected to HANG at enumeration (inferred from code, not run) | (1) USBIPServer uses SetupReadBlocking -> default SetupRead -> ReadAtLeast(packet.Count) (IUSBDevice.cs), which waits for the full wLength and does not end on a short packet. Linux first asks 64 bytes of the 18-byte device descriptor (hub.c GET_DESCRIPTOR_BUFSIZE 64) and 255 for strings (message.c:941). USBMouse etc. escape because USBDeviceCore overrides SetupRead; STM32_USB and DesignWare do not. (2) The server blocks its socket reader thread in ReadPacketBlocking, so an idle interrupt-IN poll holds up every later control or OUT request (e.g. a rumble report). (3) UNLINK gets no reply. USB/IP import itself (exact 18-byte read) and SET_ADDRESS (answered inside Linux vhci) are fine.
 Net answer: real HID firmware can plausibly enumerate against STM32_USB with a small in-Renode host modelled on USBHost/USB_UART; through USBIPServer it needs a fix to short reads and to blocking.
C6.12 | WEAK. C6.13 | not opened. C6.14 | VERIFIED that AVR is absent | README lists no AVR; changelog grep for AVR empty. "Not planned" is UNSUPPORTED (no source says so).
C6.15 | VERIFIED in part (LibraryConnection, SocketConnection exist).
C6.16 | CONTRADICTED | CoSimulationConnection.cs:479-494: a LimitTimer sends TickClock with `limitBuffer` ticks and blocks until the peer acknowledges. That is a defined lock-step.
C6.17 | partly settled | pyrenode3 is in README:192; External Control has an in-process transport in 1.17.1 (changelog:160).
C6.18 | VERIFIED in part (changelog). C6.19 | VERIFIED. C6.20 | VERIFIED (STM32 USB, IUSBDevice delays, H7 platform); C6.21, C6.22 | librenode and USB refactor in 1.17.0 VERIFIED; rest not opened. C6.23 | WEAK.
C6.24 | VERIFIED; omits that **tools/PeakRDL-repl** exists too.
C6.25 | WEAK | true for SVD, but misses **tools/dts2repl** (Renode submodule, Apache-2.0, last commit 2026-12-18): device tree -> .repl. It ships hand-written STM32 overlays (F0, F1, F2, F4, F7, G4, C5 and boards); stm32f072b_disco.repl uses Miscellaneous.CombinedInput for shared interrupts. I found no CombinedInput in its Python, so automatic generation of shared lines is not shown.
C6.26 | WEAK.

### Slice 7 (other simulators)
C7.1 | VERIFIED | sim_mega328.c names atmega328 and atmega328p; sim_tiny85.c. Tag v1.8 2026-06-02. C7.2 | VERIFIED for port/ADC; attiny85 core has ADC, timer0/1, USI, no UART (none in hardware).
C7.3 | VERIFIED | only megaxu2 and megaxu4 use USB.
C7.4 | VERIFIED | IOPORT_IRQ_PIN0..7, via AVR_IOCTL_IOPORT_GETIRQ; also SET_EXTERNAL for default input levels.
C7.5 | VERIFIED | avr_adc.h header and avr_adc.c irq handler: millivolts, 16 channels. Needs vcc/avcc/aref set, else it falls back to 3300 mV with a warning.
C7.6 | not opened. C7.7 | VERIFIED GPL-3.0 (files say v3 or later); linking it into an MIT project makes the combined work GPL, a separate process does not raise that in the same way (legal view, not checked).
C7.8 | VERIFIED MIT. C7.9-C7.11 | not opened.
C7.12 | VERIFIED MIT. C7.13 | VERIFIED | full instruction switch, side-set, IRQ, 2x PIO; TODOs: OUT_STICKY, pin wrap after 31, clkDivRestart not implemented.
C7.14 | WEAK | only partly checked (README:86 confirms the SSI write gap). C7.15 | VERIFIED | gpio-pin.ts setInputValue, also wakes PIO WAIT PIN. C7.16 | CONTRADICTED on "as voltages" | channelValues[0..4] is the right input, but adc.ts:86-89, 157 hands the stored number straight to completeADCRead as the conversion *result*, with 12-bit resolution. Set raw codes (0-4095), not volts.
C7.17 | VERIFIED. C7.18, C7.19 | not opened. C7.20 | VERIFIED (no ADC/SPI/I2C files). C7.21, C7.22 | WEAK.
C7.23 | VERSION 9.2.2 VERIFIED. C7.24 | understated: I2C also exists for C5/C6/C61/H2/H4 as analog-master stubs. C7.25 | WEAK (filename search). C7.26 | WEAK. C7.27 | not opened. C7.28-C7.31 | gpsim licence VERIFIED (GPL v2 or later); rest not opened.

### Slice 8 (comparables)
C8.1 | not opened. C8.2 | MIT and "actively maintained" VERIFIED; stars unverified.
C8.3 | VERIFIED | README table: SWIG "with an experimental IPC backend"; Konnect-EDA: IPC API and kicad-cli, no SWIG.
C8.4 | CONTRADICTED | README:57-58 "264 tools ... across 21 categories"; core profile 37 tools. 228 is Konnect-EDA's.
C8.5 | CONTRADICTED on licence | README:45: Konnect-EDA is **closed source**, free for individuals, business licence from 1.0. The *archived* mixelpixx/Konnect repo is AGPL-3.0.
C8.6, C8.7 | VERIFIED | copper: 31 tools, MIT, live LCSC stock, jlcsearch fallback, fab zips for JLCPCB/PCBWay/OSH Park/generic.
C8.8 | version STALE | PyPI kicad-mcp-pro is **4.34.0** (2026-12-21), AGPL-3.0-only, not 2.3.0. Features WEAK.
C8.9 | WEAK (feature list unread); repo is MIT, KiCad 9+.
C8.10-C8.13 | licences VERIFIED; "no release tag" is only a page artefact: Freerouting v2.6.0, SKiDL v2.2.3, atopile and tscircuit all have tags.
C8.14 | WEAK. C8.15 | VERIFIED licences; add AGPL for kicad-mcp-pro. C8.16, C8.17 | WEAK/none.
C8.18-C8.25 | WEAK | snippets only; limits, terms and prices are not confirmed. C8.22 should not be repeated.

## CROSS-SLICE ISSUES
1. Slice 3 HANDOFFS promise that ARM GCC + packages3d clear the Ubuntu failures. The logs refute this: Renode-on-PATH (3 tests), OCCT 7.6 PLY (2), stray .kicad_prl (1), smoke_test path (1), drawing crossings (1) remain.
2. Slice 2/7 "Renode has no USB for this chip" and slice 6 "needs transfer-path work" are both out of date for 1.17.1: the F0-style device exists but is not wired into F0 platform files. It also makes the 1.17.0/1.17.1 mismatch (C3.3) matter.
3. Slice 4's "master" facts should read "11.0.0-rc1". Slices 4 and 8 agree that the comparable SWIG-free tool is Konnect-EDA; slice 8's licence for it is wrong.
4. Slice 5 (shared lines in JSON) directly supplies slice 2's C2.24 combiner gap; the two were not linked beyond a general handoff. It does not supply clock frequencies (C2.25 stays open).
5. PeakRDL-renode is covered twice (C5.12-13, C6.24): consistent. simavr/AVR absence is in C2.27, C6.14 and C7: consistent.
6. Slice 1 and 3 both say README is behind the code. Confirmed stale: schematic rip-up, schematic re-layout, noise. Not stale: tool count 125, move_schematic_symbol, stitching, V-score, +-2000 mm, no pole-zero.
7. Slice 1 C1.19-20 vs slice 8: copper and mixelpixx have live parts data; this repo has none. That difference is supported.
8. Scope drift: slice 5 C5.25-26 and slice 7 gpsim packaging are detail beyond need; slice 8 C8.22, C8.25 add nothing. No slice left its boundary seriously.

## COVERAGE GAPS
- dts2repl and PeakRDL-repl: existing Renode generators not evaluated against modelgen (accuracy, interrupt combiners, chip coverage).
- Mapping this repo's pcbnew calls to KiCad 11 IPC: how much of about 33 importing modules has an IPC equivalent, and which schematic item types can be created or updated. No slice sized the migration.
- Renode CPU files already shipped but not in RENODE_CPUS (cheap coverage): nobody listed them.
- No non-ST machine-readable interrupt/DMA source was checked (only one NXP device tree).
- Slice 6 did not cover Renode's in-emulator hosts (USBHost, USB_UART), the shortest USB route.
- Open autorouters/placers beyond Freerouting: not searched. Parts API terms: no primary source.
- Accuracy numbers for the published model-generation papers: unread.
- Nothing was executed: USB findings, bench ADC on F777/L072 and pour order need a run.

## REDISPATCH
1. Run a HID firmware (e.g. the example's F072 build) in Renode 1.17.1 with an STM32_USB overlay and a minimal in-emulator host; record what enumerates, then try USBIPServer to confirm or refute the short-read hang.
2. dts2repl and PeakRDL-repl vs modelgen on the same chips: interrupts (incl. CombinedInput), classes chosen, load rate, licence.
3. KiCad 11.0.0-rc1 IPC coverage for the pcbnew operations this repo uses, incl. which schematic item types can be created/updated, and what works headless.
4. Parts data terms and limits from primary pages (needs network access to those hosts), else drop C8.18-C8.25.

## OVERALL CONFIDENCE
High for repo claims (slices 1 and 2, most confirmed at the cited line), for KiCad (slice 4, now backed by the 11.0.0-rc1 tag, official announcement and developer docs) and for the STM32 JSON (slice 5, parsed). Medium for slice 3: its facts hold, but several causes were wrong or missing and are corrected above from the logs. Low for slice 6 as written: it read AI summaries, and its central claims on USB (C6.1, C6.11) and co-simulation timing (C6.16) are contradicted by the code; use the corrected text here. My USB/IP hang finding is a code reading, not a test. Slice 7 is good for simavr and rp2040js, thin elsewhere. Slice 8 is good only for the two MIT KiCad servers and licences; its API section and commercial-tool claims rest on snippets and should carry no weight in a ranking.
