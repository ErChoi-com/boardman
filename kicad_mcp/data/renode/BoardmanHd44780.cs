// An HD44780 character display read straight from the microcontroller's pins, 4 or 8 of them: its commands and memory, from
// Hitachi's HD44780U datasheet (ADE-207-272(Z), tables 6 and 12, figure 24). Not simulated: how long a command takes, and
// reading back (RW high): a busy flag that is polled reads as the pin's own level.
using System;
using System.Text;
using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    public class BoardmanHd44780 : IGPIOReceiver, IPeripheral
    {
        public BoardmanHd44780() { Reset(); }

        public int Version { get; private set; }        // goes up when what it shows may have changed

        public void Reset()
        {
            Clear();
            wide = true; second = false; increment = true; shiftToo = false; on = cursor = blink = false; toFont = false; shift = 0; high = -1; Version++;
        }

        // pins: 0 RS, 1 RW, 2 E, 3 to 10 D0 to D7
        public void OnGPIO(int number, bool level)
        {
            if(number < 0 || number >= pins.Length) { return; }
            var falls = number == 2 && pins[2] && !level;
            pins[number] = level;
            if(!falls || pins[1]) { return; }           // it takes the lines over as E falls
            var bits = 0;
            for(var i = 0; i < 8; i++) { bits |= pins[3 + i] ? 1 << i : 0; }
            if(!wide)
            {
                if(high < 0) { high = bits & 0xF0; return; }
                bits = high | bits >> 4;
                high = -1;
            }
            if(pins[0]) { Store((byte)bits); } else { Command(bits); }
            Version++;
        }

        // {"on", "cursor": place or -1, "blink", "text": the 80 characters' codes, "font": the 8 own characters, 8 rows each}
        public string Frame()
        {
            var text = new StringBuilder();
            text.Append("{\"on\":").Append(on ? "true" : "false").Append(",\"cursor\":").Append(cursor || blink ? address : -1);
            text.Append(",\"blink\":").Append(blink ? "true" : "false").Append(",\"lines\":").Append(second ? 2 : 1).Append(",\"shift\":").Append(shift).Append(",\"text\":\"");
            foreach(var b in memory) { text.Append(b.ToString("x2")); }
            text.Append("\",\"font\":\"");
            foreach(var b in font) { text.Append(b.ToString("x2")); }
            return text.Append("\"}").ToString();
        }

        private void Clear()
        {
            for(var i = 0; i < memory.Length; i++) { memory[i] = 0x20; }
            address = 0;
        }

        private void Store(byte b)
        {
            if(toFont) { font[fontAddress] = b; fontAddress = (fontAddress + (increment ? 1 : 63)) & 63; return; }
            memory[address] = b;
            Step(increment);
            if(shiftToo) { shift = (shift + (increment ? 1 : 39)) % 40; }
        }

        private void Step(bool up) { address = (address + (up ? 1 : memory.Length - 1)) % memory.Length; }

        private void Command(int b)
        {
            if((b & 0x80) != 0)                         // two lines of 40: the second one starts at 0x40
            {
                var at = b & 0x7F;
                address = second && at >= 0x40 ? Math.Min(40 + at - 0x40, 79) : Math.Min(at, second ? 39 : 79);
                toFont = false;
            }
            else if((b & 0x40) != 0) { fontAddress = b & 0x3F; toFont = true; }
            else if((b & 0x20) != 0)
            {
                wide = (b & 0x10) != 0;
                second = (b & 8) != 0;
                high = -1;
            }
            else if((b & 0x10) != 0)
            {
                if((b & 8) != 0) { shift = (shift + ((b & 4) != 0 ? 39 : 1)) % 40; } else { Step((b & 4) != 0); }
            }
            else if((b & 8) != 0) { on = (b & 4) != 0; cursor = (b & 2) != 0; blink = (b & 1) != 0; }
            else if((b & 4) != 0) { increment = (b & 2) != 0; shiftToo = (b & 1) != 0; }
            else if((b & 2) != 0) { address = 0; shift = 0; toFont = false; }
            else if(b == 1) { Clear(); shift = 0; increment = true; toFont = false; }
        }

        private readonly bool[] pins = new bool[11];
        private readonly byte[] memory = new byte[80], font = new byte[64];
        private int address, fontAddress, shift, high;
        private bool wide, second, increment, shiftToo, on, cursor, blink, toFont;
    }
}
