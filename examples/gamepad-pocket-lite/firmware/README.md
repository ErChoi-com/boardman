# The cheaper pocket gamepad's program

For Zephyr 4.2.0 and the ready-made "Pro Micro nRF52840" radio board. It has never run on real hardware: what follows comes from
simulators or is only built. It is the program of `../../gamepad-pocket/firmware` for other pins, without motion, and with its sticks and
triggers read through one switch chip.

## Put it on the radio board

Do this while the board is still loose: **the program it comes with switches every pin on and off once a second**, and some of those pins
end at ground once it is soldered in.

1. Plug the radio board into a computer.
2. Touch RST to GND twice within half a second (a bent paper clip will do). A drive called NICENANO shows up.
3. Open `INFO_UF2.TXT` on it. S140 version 6: copy `zephyr.uf2` onto the drive. Version 7: copy `zephyr-s140-7.uf2`, the same program for a place
   4 KB further on. The drive goes away by itself.
4. The computer should now see a gamepad, "Boardman Pad". While a computer listens by cable the radio is silent, so for the next look plug it
   into a phone charger: now "Boardman Pad" should be in a phone's list of new Bluetooth devices. If not, that radio board is faulty: some are.

Later ones: hold HOME while the cable goes in, and the drive comes back.

## Use

| Do | Get |
|---|---|
| press HOME | on |
| HOME for 3 s, alone | off (not on a cable, where it shows the charging). With any button stuck: HOME for 10 s |
| nothing | off after 10 min without a touch (30 min while something is held down), 5 min without a host, or at 3.2 V |
| HOME + START for 3 s | a new phone or computer may pair, for 3 minutes. The old one is sent away meanwhile |
| HOME + SELECT for 3 s, let go | change what a button does: see below |
| hold while switching on: A / B | Bluetooth as a standard gamepad / as SInput for Steam and SDL 3.4 (stronger rumble control). Remembered |
| hold while switching on: X / Y | cable as a plain gamepad for phones / the Xbox way for computers. Remembered |
| hold while switching on: d-pad right | show it which way the sticks lie: the light stays on, push each stick right, let go, push it up, let go. Remembered. After a minute it gives up, and all stays as it was |
| hold while switching on: SELECT | forget what the sticks and triggers learned (after swapping a stick, or when one drifts) |
| hold while switching on: d-pad down | every button does its own job again, and none fires quickly |

What is held while it is switched on counts only for that, also HOME itself.

Light: slow blink = looking for a known host, quick blink = a new host may pair, 2 s on = connected, two short ones every 3 s = battery low.
On a charger alone: a second on, a second off = charging, steady = full. It also lights whenever HOME is down, because both share one line.

Do the d-pad-right one once on every new gamepad. Nobody has measured yet which way these sticks count, and the program only guesses until it
is shown. It also forgets what it learned while the board lay open on the bench.

Which way a trigger's reading goes is learned at the first pull. Don't hold one down during the very first start: it then reads the wrong way
round until it has been let go for 10 s.

## Change a button, or make it fire quickly

Hold HOME and SELECT for 3 s and let go: the light is on with short gaps, and the host sees nothing of what you press now.

- **Another job:** tap the button, then tap the one it should act as. A, then B: now A is a second B.
- **Its own job back:** tap the button twice.
- **Quick-fire:** hold the button for a second. From then on it fires 15 times a second while it is held. Hold it that way once more to end it.
- **Leave it:** press HOME, or wait 15 s.

One change each time. It is kept when the gamepad is off, for Bluetooth and cable alike. HOME can't be changed, and every combination above goes by the
buttons you really press, so you can't lock yourself out. D-pad down while switching on puts everything back.

## Files

- `pins_to_overlay.py`: makes every pin from `../design/pins.py` at each build, and stops if anything quick is on a pin beside the radio
- `src/logic.c`: buttons, button pairs, sticks, triggers, battery, rumble, without hardware. `src/report.c`: the three report formats
- `src/analog.c`: the switch chip and the voltmeter: eight inputs in about 0.4 ms
- `src/memory.h`: the piece of flash where pairings and settings live
- `src/ble.c`, `usb.c`, `power.c`: the chip's side. `src/main.c`: the loop, once a millisecond

## Build and test

```
west build -b pocket_pad .            # gives build/zephyr/zephyr.uf2, for S140 version 6
west build -b pocket_pad . -d build7 -- -DEXTRA_DTC_OVERLAY_FILE=s140-7.overlay      # for version 7
sh test/run.sh                        # the logic, then the whole loop with a pretended chip and player, plain gcc, half a minute
west build -b native_sim/native/64 test/usb -d build-usb      # the cable side as a Linux program
python3 test/usb/check.py build-usb/zephyr/zephyr.exe [xpad.c]  # asks it what Windows and Linux ask
west build -b native_sim/native/64 test/flash -d build-flash  # saving, while the power goes away
python3 test/flash/run.py build-flash/zephyr/zephyr.exe 15000   # a minute; a number behind it gives other cuts
```
Random play, and rules that must hold whatever comes (each file says which at its top):

```
sh test/air/build.sh FOLDER && test/air/air.py FOLDER          # the real Bluetooth code, two simulated phones: 40 rounds in two to four minutes
test/air/questions.py FOLDER                                   # what Android, Windows, Linux and Steam ask: a quarter of a minute
python ../simulate/at_random.py build/zephyr/zephyr.elf        # the finished program in the whole circuit: six short rounds, about six minutes
python ../simulate/cable.py build/zephyr/zephyr.elf            # the cable in and out during play, a computer or a charger behind it
```
`air.py --hosts phone old` takes other simulated hosts: one that changes its address every few seconds, as phones do, and one that pairs as before Bluetooth 4.2.
`at_random.py --edges` takes another gamepad each round, with its parts at the ends of their ranges.

Both name the seed of a round that fails: `--seed N --rounds 1 -v` plays it again, and `air.py --shorten` leaves out what the failure doesn't need.
`test/air` needs BabbleSim, the radio simulator that Zephyr itself is tested with.

Old faults put back in, one at a time, to see whether these rules notice:

| Fault | Noticed |
|---|---|
| Asking for a new host without a link freezes the program | in 6 rounds of 8 |
| A button held since before a reconnect stays unseen (new, found by `air.py`) | in every round of `air.py` |
| A host that asks for notifications in the less usual way gets none | in 5 rounds of 8 |
| Switched off without telling the host | in every round of `air.py` |
| Deaf to hosts after the cable was in | in every round of `air.py` |
| The whole program as it was before its 24 faults were found | in every round of `air.py` |
| Anybody may pair, asked or not | in 7 rounds of 8 |
| The old host keeps the link when a new one is wanted | in 3 rounds of 8 |
| Rumble goes on after the host is gone | with both of its two guards taken out: in every round. With one: no, and nothing happens then |
| A phone that changes its address pairs with the standard or the SInput gamepad, never with both (new, found with `--hosts phone phone`) | by `questions.py`; in 2 rounds of 12 |
| A tap shorter than the host's rhythm, 50 ms on some, gets lost (new, found in an hour of `air.py`) | at once by `test/run.sh`: of 347 taps of 20 ms 139 arrived |
| HOME reads as held for good | at once by `at_random.py` |
| The first rumble stays at full power when only one motor runs | in 2 of 8 short rounds of `at_random.py`; always by `whole.py` |
| A report that still waits when the link ends blocks the next link | no: Zephyr itself clears it |
| Starting to advertise again without a pause after it failed | no: it never fails in BabbleSim. `test/run.sh` doesn't cover it either |

`check.py` needs a network card "zeth" with the address 198.51.100.2 (Zephyr's `net-setup.sh`, root).

The program starts at 0x26000 (or 0x27000), where the radio board's own start program looks for it (Zephyr's layout `nrf52840_partition_uf2_sdv6`).
