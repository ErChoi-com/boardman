# Brief
Date: 2026-12-22
QUESTION: What should be built next in this KiCad 10 MCP server (repo at /home/user/tracewright, branch HEAD; read only),
across its model generation (modelgen/: Renode chip and peripheral models from SVD files and datasheets) and the rest of it
(schematic, PCB, checks, simulation, parts, fab, tests/CI)? Output: a ranked, evidence-backed roadmap.
About it: 347 MCP tools, Python; pcbnew (SWIG) for boards, kicad-cli, ngspice, Renode for firmware.
Already under way elsewhere, so not a new idea: SVD interrupt-wiring fixes; behaviour blocks (counter, delayed done, FIFO,
interrupt condition) for generated peripherals; a simavr path for AVR. Findings that make those easier are welcome.

Scope: sources current to Dec 2026. Prefer official docs, upstream source and release notes, papers. Blogs and forums are weak.
Repo claims cite file:line (HEAD) and are checked by reading, not by the README alone.
Rules: never edit the repo; never put the project's, repo's or user's name in a search or URL. Write only to research/slices/.

| id | sub-question | boundaries |
|---|---|---|
| 1 | Repo: gaps in schematic/PCB/fab/parts tools stated in code, README, refusals | not simulation, modelgen, tests |
| 2 | Repo: gaps in simulation (cosim, bench, stress, analog, circuit_props, fw_props, renode_stub, renode_parts, firmware) and modelgen | not PCB tools, not CI |
| 3 | Repo: tests, CI, packaging, installability, tool surface; what fails or is fragile | not feature gaps |
| 4 | KiCad's Python SWIG deprecation, IPC API and kicad-cli in 9/10/11: what is removed when, what replaces it | KiCad only |
| 5 | Published methods/tools for generating peripheral models or behaviour (SVD, SystemRDL, datasheet text, firmware, LLM) | not running simulators for a chip family |
| 6 | Renode now: USB device models and host link (USB/IP), adding peripherals/CPUs, co-simulation, latest releases | Renode only |
| 7 | Simulators for families Renode lacks: AVR, 8051, STM8, PIC, RP2040/PIO, ESP32; licence, activity, peripherals, embedding | not Renode |
| 8 | Comparable tools: KiCad MCP servers, AI PCB design, open autorouters; what they do that this lacks; parts/stock APIs | not firmware simulation |

Slice file format:
## CLAIMS
- C{id}.1 | claim in own words | source URL or file:line | confidence: high/med/low
## GAPS
## CONFLICTS
## HANDOFFS
