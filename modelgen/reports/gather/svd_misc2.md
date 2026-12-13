# SVD search: polarfire-soc, ut32m0r500, quark-c1000, focaltech_ft9001, gr716

Result: no vendor SVD found for any of the five chips. Nothing downloaded. Dir created empty: C:\Users\ernes\renode-sim\dl\svd_extra\misc2\

Repl bases checked (from platforms/cpus/*.repl, `@ sysbus` lines): no SVD to compare against, so no coverage numbers.

| Chip | SVD found | Notes |
|---|---|---|
| polarfire-soc | No | polarfire-soc GitHub org has 26 repos (platform, bare-metal-examples, hart-software-services, zephyr-mpfs-hal_microchip, ...); none named or described as SVD/CMSIS. platform repo top level has no .svd or CMSIS dir. Register map is a PDF/HTML (MSU mirror), not SVD. mpfs-pac crate is generated from C platform code, not SVD. |
| ut32m0r500 | No | Frontgrade docs only. App note "Creating Projects" references Keil System Viewer files Wolverine_BasiCAN.SFR / Wolverine_PeliCAN.SFR (.SFR, not .svd), obtainable only via Frontgrade software support package request. Not downloaded. |
| quark-c1000 | No | Intel QMSI (libqmsi, quark-mcu/qmsi) found; no SVD mentioned. Intel C1000 datasheet (doc 334712) is the register-level reference. |
| focaltech_ft9001 | No | Only Zephyr bindings/headers and FT9001-EVAL board docs. No SVD. |
| gr716 | No | Gaisler GR716A/GR716B product pages list datasheet/UM and GRMON3/BSP; no SVD or CMSIS pack listed. Asking Frontgrade Gaisler is the only route. |

Also checked: local dl\cmsis-svd-data\data vendor folders (ARM_SAMPLE, Atmel, Freescale, NXP, Renesas, STMicro, ...) contain no entries for these chips. Web search of cmsis-svd community repos showed no listing for these chips.

Sources consulted: github.com/polarfire-soc, github.com/polarfire-soc/platform, frontgrade.com UT32M0R500 pages, gaisler.com GR716 pages, cdrdv2-public.intel.com quark-c1000 datasheet, docs.zephyrproject.org FT9001 pages.
