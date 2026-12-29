# Firmware: from a schematic to a running program

```
create(firmware={"schematic": "gadget.kicad_sch"})                      # a C project in <board>/firmware
run_firmware(schematic="gadget.kicad_sch", elf="<board>/firmware")      # compile, check the pins, run on the simulated board
```

`run_firmware` is the one step for every edit after that. It takes boardman's project or your own folder; a failed compile stops there,
with the errors by file and line. `build={...}` has the parts: `files` (new source text, for a client that can't write files itself),
`target`, `args`, `command`, `compiler`, `only` (compile without running), `timeout_s`. A finished ELF works as before. On Renode's chips the answer's `outputs`
lists when each output pin changed, with its net: the order in which a program switches supplies on, say.

## Which route a chip takes, and why

| Chips | New project | Simulator |
|---|---|---|
| STM32 F030, F042, F072, F103, F401, F405, F407, F411, F412, F429, F439, F746, F777, H753, L072 | `arm-none-eabi-gcc` alone, with ST's own start-up code and register names (CMSIS, Apache-2.0) | Renode |
| ATmega328P, ATtiny85 | `avr-gcc` alone, which brings avr-libc | avr8js |
| RP2040, Raspberry Pi Pico and Pico W | the Pico SDK (BSD-3-Clause) with CMake and Ninja: the boot stage and clocks come from it | rp2040js |

A compiler alone is the least to install and the same on Windows and Linux. ST's register names are those of its manuals and of most
examples. libopencm3 is LGPL and must itself be built with make and Python, so new projects don't use it; a folder that does compiles
through its Makefile. ST's eight or so files per chip are fetched once from ST's GitHub, one by one or, when that is refused, out of its
archives. They are checked by hash, kept in `~/.boardman/tools` (`BOARDMAN_TOOLS`) and copied into the project. `python -m kicad_mcp.fw_chips` fetches them all at once.

Your own folder is told by a file at its top: `platformio.ini`, `CMakeLists.txt` (with presets, as STM32CubeMX writes them), `Makefile`, or
an `.ino` for `arduino-cli`. Any chip compiles; it runs if a simulator has it. An STM32CubeIDE, Keil or IAR project has to be generated
for CMake or Makefile. Zephyr and ESP-IDF folders are untried.

## Changing your mind

| Choice | Default, and why | Another |
|---|---|---|
| Build system | what the folder's file says | `build={"command": ["west", "build", "-b", "..."]}`: any program and its arguments, run in the folder |
| Compiler of a created project | `arm-none-eabi-gcc` or `avr-gcc` from PATH, then from where installers put it | `build={"compiler": "C:/arm-14/bin/arm-none-eabi-gcc.exe"}`: any GCC. Clang isn't supported: it takes other flags |
| Compiler of your own folder | what the project names | there; the answer to `compiler` says where |
| Serial rate | 115200, or what an AVR's clock can make | `settings={"baud": 9600}`; a rate that the clock can't make is refused |
| SPI rate | 1 MHz, which any part and a breadboard's wires stand | `settings={"spi_hz": 8000000}` |
| A pin's use | what the schematic says | `pins={...}` |
| The chip | the schematic's | change it there and `create` again: `src/main.c` stays, as `board.h` is the same |

Another chip is an entry, not code: an STM32 line in `LINES` of `modelgen/gen/fwdata.py`, which then writes `stm32.json` from ST's data; an
AVR with the ATmega328P's registers in `AVR` of `fw_chips.py`, and in `data/chips/` for its clock and simulator. Another program to find is
an entry in `PROGRAMS` of `fw_tools.py`, another kind of folder one in `KINDS` of `fw_build.py`.

## What a new project does

`src/main.c` says it runs, lists the parts that answer on each I2C bus, blinks the LEDs, tells of the buttons and sends back what is typed.
`src/board.h` is the same on every chip: `pin_write`, `pin_read`, `uart_write`, `uart_read`, `i2c_transfer`, `spi_transfer`, `millis`, `delay_ms`.
The answer says what each pin was taken for and from what: an LED's or button's level, the name of the pin at the far end, the net's name, the
electrical type of the far pin. An output starts at the level where the board's resistor holds it, so a load is off until the program turns
it on. A pin with none of these is in `undecided` and left alone; `pins={"PA3": "GPIO_Output"}` settles it, also for the next time.
Run `create` again after a schematic change: it renews its own files, keeps your program, and stops if you edited one of its files.

Yours to write: ADC, PWM, timers, DMA, interrupts, USB, CAN, an STM32's LPUART, low power, and an STM32 clock faster than its internal oscillator (8, 16 or 64 MHz).
Give such a pin its function all the same, `pins={"PB0": "TIM3_CH3", "PA1": "ADC_IN1"}`: it goes into `pins.json`, where the pin check, the bench and
the simulation read it. On an STM32F103 `run_firmware` needs it to show a PWM on an LED.

## The clock of an STM32

The simulated SysTick and timers run at the clock that the pin file gives: `"sysclk_hz"` in `pins.json` (the core's), or a `.ioc` file's
clock tree. When your program sets an APB prescaler, put it beside: `"apb1_prescaler": 4, "apb2_prescaler": 2`. Or give the timers' own clocks,
`"apb1_timer_hz"` and `"apb2_timer_hz"`. What is missing there is taken as the least that the chip allows, and `not_modelled` says so. On an F0, F4, F7 or L0
`run_firmware` also reads which clock the program itself set, and says when that isn't the pin file's `sysclk_hz`. An H7 needs none of
this: Renode follows the clock registers that the program writes, and takes the crystal's frequency from the schematic.

## What running it does not show

- The simulators themselves run on with a clock that was never turned on, a wrong alternate function or an impossible baud rate. On an STM32
  `run_firmware` therefore looks at the registers when the run ends. `errors` has what can't work on the chip: a peripheral or port in use
  whose clock never came on, a bus pin that isn't set to its peripheral or to another's alternate function, a baud rate register below its
  least. `set_up_otherwise` lists what only differs from the pin file: a pin in another mode, a clock that is off again, a rate that is none of the
  usual ones. Not looked at: I2C and SPI timing, and pins that the pin file doesn't have. The bench and the co-simulation don't look at all.
- The tests compare the registers of USART1 and I2C1 with the reference manuals on every STM32 family here but F1, and each chip's pin table with KiCad's symbol.
- An ELF built for another STM32 is told by the start-up file or header that its debug information (`-g`) names, or by a stack above the chip's
  RAM; without either it runs with no word, as many programs for a sister chip do on the real one too.
- On ATmega, ATtiny and RP2040 no part answers on I2C or SPI.
- Renode has no F103, F4 or L0 USB, no analog outputs, and on an H753 only SPI4. `not_modelled` in the answer names what the program used.
- Nothing here writes to a real chip. The project's README has the command for that, for you to run.

## Building runs programs

A Makefile, a `CMakeLists.txt`, a `platformio.ini` script: building runs what they say, as you. So only the folder that the call names is
built, never one found above or below it, and `files` can write program sources (`.c`, `.cpp`, `.h`, `.S`, `.ino`...) but no build script.
`target` and `args` go to the build program as they are, and a project may have a target that writes to a chip (`flash`, PlatformIO's
`-t upload`): boardman never names one by itself.
Look at a folder from someone else before you have it built.

## The compilers

None is needed for boards. When one is missing, the answer says so with these lines, and `create` lists it in `to_install`. PATH is searched first, then where Arm's installer,
STM32CubeCLT, the Arduino IDE, PlatformIO and the Pico extension of VS Code put theirs.

| Program | For | Windows | Debian, Ubuntu |
|---|---|---|---|
| arm-none-eabi-gcc | STM32, RP2040 | `winget install Arm.GnuArmEmbeddedToolchain` | `sudo apt install gcc-arm-none-eabi libnewlib-arm-none-eabi libstdc++-arm-none-eabi-newlib` |
| avr-gcc | ATmega, ATtiny | `winget install ZakKemble.avr-gcc`, or the Arduino IDE with its AVR boards | `sudo apt install gcc-avr avr-libc` |
| cmake, ninja | Pico SDK, CMake folders | `winget install Kitware.CMake`, `winget install Ninja-build.Ninja` | `sudo apt install cmake ninja-build` |
| make | Makefile folders | `winget install ezwinports.make` | `sudo apt install make` |
| pio | PlatformIO folders | `python -m pip install platformio`, or its VS Code extension | `pipx install platformio` |
| arduino-cli | sketches | `winget install ArduinoSA.CLI`, then `arduino-cli core install arduino:avr` | [its install page](https://arduino.github.io/arduino-cli/latest/installation/), then the same |
| Pico SDK | RP2040 | VS Code's Raspberry Pi Pico extension, or `git clone --branch 2.1.1 https://github.com/raspberrypi/pico-sdk` and `PICO_SDK_PATH` | the clone |

The winget names are from its catalogue; the tests install these programs from their makers' downloads instead.
