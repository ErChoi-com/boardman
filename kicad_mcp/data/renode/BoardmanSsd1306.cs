// An SSD1306 OLED controller on I2C, as a display to look at: its commands and memory, from Solomon Systech's SSD1306
// datasheet (rev 1.1, sections 8.1.5, 8.7, 9 and 10). Not simulated: scrolling, fading, how long a frame takes.
using System;
using System.Text;
using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.I2C;

namespace Antmicro.Renode.Peripherals.I2C
{
    public class BoardmanSsd1306 : II2CPeripheral
    {
        public BoardmanSsd1306() { Reset(); }

        public int Version { get; private set; }        // goes up when what it shows may have changed

        public void Reset()
        {
            Array.Clear(memory, 0, memory.Length);
            mode = 2; column = page = 0;
            firstColumn = firstPage = 0; lastColumn = Columns - 1; lastPage = Pages - 1;
            on = inverted = allOn = mirrored = flipped = pump = false;
            contrast = 0x7F; startLine = offset = 0; lines = 64;
            wanted = 0; FinishTransmission(); Version++;
        }

        public void Write(byte[] data)
        {
            foreach(var b in data)
            {
                if(expectControl) { single = (b & 0x80) != 0; isData = (b & 0x40) != 0; expectControl = false; continue; }
                if(isData) { Store(b); } else { Command(b); }
                expectControl = single;
            }
            Version++;
        }

        public byte[] Read(int count = 1)
        {
            var status = new byte[Math.Max(count, 1)];
            for(var i = 0; i < status.Length; i++) { status[i] = (byte)(on ? 0 : 0x40); }
            return status;
        }

        public void FinishTransmission() { expectControl = true; }

        // {"on", "light" 0 to 1, "rows", "bits"}: one byte for eight pixels across, the first at bit 7, as they are seen on a module
        // whose firmware mirrors both ways (A1 and C8), which is how the common ones are mounted
        public string Frame()
        {
            var text = new StringBuilder();
            text.Append("{\"on\":").Append(on && pump ? "true" : "false").Append(",\"light\":").Append((contrast / 255.0).ToString("0.##", System.Globalization.CultureInfo.InvariantCulture));
            text.Append(",\"rows\":").Append(lines).Append(",\"bits\":\"");
            for(var y = 0; y < lines; y++)
            {
                var line = ((flipped ? y : lines - 1 - y) + startLine + offset) % (8 * Pages);
                for(var x = 0; x < Columns; x += 8)
                {
                    var bits = 0;
                    for(var i = 0; i < 8; i++)
                    {
                        var at = mirrored ? x + i : Columns - 1 - x - i;
                        var lit = allOn || (((memory[line / 8 * Columns + at] >> (line % 8)) & 1) != 0) != inverted;
                        bits = bits << 1 | (lit ? 1 : 0);
                    }
                    text.Append(bits.ToString("x2"));
                }
            }
            return text.Append("\"}").ToString();
        }

        private void Store(byte b)
        {
            memory[page * Columns + column] = b;
            if(mode == 1)                               // down the pages first
            {
                if(page++ != lastPage) { page &= Pages - 1; return; }
                page = firstPage;
                column = column == lastColumn ? firstColumn : (column + 1) % Columns;
                return;
            }
            if(mode == 2) { column = (column + 1) % Columns; return; }
            if(column++ != lastColumn) { column %= Columns; return; }
            column = firstColumn;
            page = page == lastPage ? firstPage : (page + 1) % Pages;
        }

        private void Command(byte b)
        {
            if(wanted > 0)
            {
                arguments[given++] = b;
                if(--wanted == 0) { Finish(); }
                return;
            }
            command = b; given = 0;
            if(b <= 0x0F) { column = (column & 0xF0) | b; }
            else if(b <= 0x1F) { column = ((b & 7) << 4) | (column & 0x0F); }
            else if(b >= 0x40 && b <= 0x7F) { startLine = b & 0x3F; }
            else if(b >= 0xB0 && b <= 0xB7) { page = b & 7; }
            else
            {
                switch(b)
                {
                case 0xA0: case 0xA1: mirrored = b == 0xA1; break;
                case 0xA4: case 0xA5: allOn = b == 0xA5; break;
                case 0xA6: case 0xA7: inverted = b == 0xA7; break;
                case 0xAE: case 0xAF: on = b == 0xAF; break;
                case 0xC0: case 0xC8: flipped = b == 0xC8; break;
                case 0x20: case 0x23: case 0x81: case 0x8D: case 0xA8: case 0xD3: case 0xD5: case 0xD6: case 0xD9: case 0xDA: case 0xDB: wanted = 1; break;
                case 0x21: case 0x22: case 0xA3: wanted = 2; break;
                case 0x26: case 0x27: wanted = 6; Tell("scrolling"); break;
                case 0x29: case 0x2A: wanted = 5; Tell("scrolling"); break;
                case 0x2E: case 0x2F: case 0xE3: break;
                default: this.Log(LogLevel.Warning, "0x{0:X2} is no command of an SSD1306", b); break;
                }
            }
        }

        private void Finish()
        {
            var a = arguments[0];
            switch(command)
            {
            case 0x20: mode = a & 3; break;
            case 0x23: if((a & 0x30) != 0) { Tell("fading and blinking"); } break;
            case 0xD6: if((a & 1) != 0) { Tell("zooming in"); } break;
            case 0x21: column = firstColumn = a & 0x7F; lastColumn = arguments[1] & 0x7F; break;
            case 0x22: page = firstPage = a & 7; lastPage = arguments[1] & 7; break;
            case 0x81: contrast = a; break;
            case 0x8D: pump = (a & 4) != 0; break;      // without its charge pump a bare module stays dark
            case 0xA8: lines = Math.Max(16, (a & 0x3F) + 1); break;
            case 0xD3: offset = a & 0x3F; break;
            }
        }

        private void Tell(string what) { this.Log(LogLevel.Warning, "{0} isn't simulated", what); }

        private const int Columns = 128, Pages = 8;
        private readonly byte[] memory = new byte[Columns * Pages];
        private readonly byte[] arguments = new byte[8];
        private int mode, column, page, firstColumn, lastColumn, firstPage, lastPage, startLine, offset, lines, wanted, given;
        private byte command, contrast;
        private bool on, inverted, allOn, mirrored, flipped, pump, expectControl, single, isData;
    }
}
