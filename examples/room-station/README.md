# Room station

A thermostat to play with on the test bench: an STM32F072, an LM75B temperature sensor and a 128 x 64 OLED (SSD1306) on one I2C bus,
a knob for the wanted temperature, two buttons, a heat light, a fan behind a MOSFET and a buzzer. Made for the bench, not to be ordered:
the board is placed and routed, but its power supply and parts were chosen for the example.

```bash
sh firmware/build.sh
python -m kicad_mcp.bench board firmware/out/station.elf --firmware firmware/pins.json
```

- Turn the knob: the wanted temperature goes from 10 to 35 °C. Below it the heat light is on, above it the fan speeds up.
- Move the sensor above 40 °C: the buzzer sounds. OK silences it, MENU shows the temperature as a curve.
- Choose Circuit for the real voltages: the knob through its capacitor, the LED's current, the fan's MOSFET. The sensor, the display
  and the buzzer have no circuit model; they go on working from the simulator.
