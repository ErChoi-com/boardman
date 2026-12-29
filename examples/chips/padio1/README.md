# PADIO1

What it does:

- **R1:** A button counts as pressed once its pin has been low for 8 ms, and as let go once it has been high for as long. What is shorter than 6 ms never counts.
- **R2:** Each press and each letting go is told once, as an event with the button's own number.
- **R3:** Each encoder has a position: one up or down for each step of its lines, whichever way and however fast up to 100,000 steps a second.
- **R4:** Each click of an encoder, four steps, is told as an event, up or down.
- **R5:** Each servo that is on gets a pulse every 20 ms, 500 us long and 8 us more for each step of its width. A servo that is off gets none.
- **R6:** When the microcontroller has said nothing for 500 ms, no servo gets a pulse until it speaks again. So it is after power-up too, and a register tells of each such silence.
- **R7:** Events come out in the order they happened; those within 2 microseconds count as at once. The interrupt line is low as long as there is one to fetch.
- **R8:** When more than 16 events wait, what has no place is lost, and a register says so until it is read.
- **R9:** The settings keep what is written to them, and reading a value of two bytes gives both of one moment.

Made of `buttons` (inputs), `left` (encoder), `right` (encoder), `guard` (guard), `servo` (servo), `queue` (events), joined by boardman. Its clock is 12 MHz, so SCK can go up to 1.5 MHz.

SPI mode 0, highest bit first. A transfer is 0x80 + address to read or the address to write, then the bytes; the address goes up by one with each.
`padio1.h` has a function for each register.

| Address | Register | Bits | | |
|---|---|---|---|---|
| 0 | number | 8 | read | 19 for this list of registers |
| 1 | buttons_state | 8 | read | 1 for each that is on |
| 2 to 3 | left_position | 16 | read | steps since power-up, lowest byte first |
| 4 | left_missed | 1 | read | steps were too fast to see. Reading it clears it |
| 5 to 6 | right_position | 16 | read | steps since power-up, lowest byte first |
| 7 | right_missed | 1 | read | steps were too fast to see. Reading it clears it |
| 8 | guard_was_silent | 1 | read | it was silent since this was last read, or it is after power-up: the settings may be lost. Reading it clears it |
| 9 | servo_on | 4 | read, write; 0 at power-up | 1 for each servo that gets pulses |
| 10 to 13 | servo_width[0 to 3] | 8 | read, write; 125 at power-up | 500 us + 8 us for each step: 0 to 250 is 0.5 to 2.5 ms |
| 14 | queue_next | 8 | read | the oldest event's number, 0 for none. Reading it takes it out |
| 15 | queue_lost | 1 | read | events came while the queue was full. Reading it clears it |

| Event | |
|---|---|
| 1 | buttons0_on |
| 2 | buttons1_on |
| 3 | buttons2_on |
| 4 | buttons3_on |
| 5 | buttons4_on |
| 6 | buttons5_on |
| 7 | buttons6_on |
| 8 | buttons7_on |
| 9 | buttons0_off |
| 10 | buttons1_off |
| 11 | buttons2_off |
| 12 | buttons3_off |
| 13 | buttons4_off |
| 14 | buttons5_off |
| 15 | buttons6_off |
| 16 | buttons7_off |
| 17 | left_up |
| 18 | left_down |
| 19 | right_up |
| 20 | right_down |
