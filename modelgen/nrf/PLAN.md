# Nordic's nRF chips as generated models: what, and what counts as proven

Written before any model code (1 Jan 2027). Changing a rule below after results are in is said in the report, by rule number.

## What is built
Renode 1.17.1 ships one Nordic chip (nRF52840) whose radio takes no time, checks no address, CRC or whitening, and which has no CCM, AAR, NVMC, SAADC or PWM.
Two parts replace that, with the same split as `adc/`:
- **data, per chip**: every register, field, task, event, shortcut and interrupt bit read out of the maker's SVD by a script, and a config (`kicad_mcp/data/renode/chips/configs/<chip>.jsonc`)
  with what the SVD doesn't say: which block sits where when two share an address, how many compare registers a timer has, fixed event links, ramp-up times. Each
  config entry names its source.
- **behaviour, per kind of block**: C# in `kicad_mcp/data/renode/`, written against names, never against a chip's offsets.

A chip is then an entry. `build.py` writes its platform file.

## Chips
- Built on: nRF52840.
- Held out: nRF52833 (same kind, other counts), and one that really differs: nRF54L15 or nRF5340's network core (events linked by DPPI channels, not PPI).
- Another maker: Silicon Labs xG24, whose radio Renode 1.17.1 models itself, taken in as an entry and checked against its SVD; not rebuilt here.

## Who does what
Tests are written from the maker's manual by someone who hasn't seen the model or Renode's classes, and are committed before the model. The model's author doesn't
change a test: a wrong one is reported with the page that proves it, and changed by its own author.

## Gates, in this order
1. The register reader agrees with Nordic's own C header on every offset and field of the chip, or each difference is named. A planted shift fails.
2. The manual-written tests (`tests/`) run on Renode's own classes and on ours; both counts are reported.
3. Common contract on every block: a task acts, an event sets and clears, INTENSET/INTENCLR read one mask, the interrupt is event AND mask, every shortcut fires,
   a channel from any event to any task works.
4. Time: the microsecond words are the same with a quantum of 1, 10 and 20 us.
5. The air: packets sent are bit for bit those of the Bluetooth specification's samples (address, whitening, CRC); a packet with a wrong address, channel, mode or CRC
   isn't taken as good; the gap between packets is 150 us +-2 measured on the air. CCM, AAR and ECB give the published samples, a changed byte included.
6. Firmware by others, unmodified: Zephyr's and NimBLE's own link layers connect, pair, encrypt, and keep the link for a simulated minute; each to the other too.
7. Event times against BabbleSim's models of the nRF52833, whose author is someone else: differences listed, each settled from the manual.
8. Planted faults: each of the list in the report makes at least one test fail.
9. The held-out chip: lines of new C# counted, faults found counted.

## Stop rules
- A block that fails gate 2 on a chip is listed as not working, not left out of the count.
- If the held-out chip needs changes in the behaviour code, the number is reported as what it is: the generator doesn't yet cover that chip by data alone.

## Not simulated, and always said so
Range, interference, antenna, output power, crystal error, current and battery life. Packet loss and collisions can be set as an input; they're never a result.
