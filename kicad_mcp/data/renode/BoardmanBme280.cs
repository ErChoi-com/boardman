//
// Bosch's BME280 (temperature, pressure, humidity) on I2C. Renode's own class steps the pressure by several kPa and gives half of what
// is set near sea level. This one has a part's calibration and finds the raw values from which Bosch's compensation (datasheet BST-BME280-DS002,
// 4.2.3 and 8.1) makes what is set here.
// Left out: the time a measurement takes, the filter and oversampling (only "skipped" counts), SPI.
//
// SPDX-License-Identifier: MIT
//
using System;
using Antmicro.Renode.Exceptions;
using Antmicro.Renode.Peripherals.I2C;

namespace Antmicro.Renode.Peripherals.I2C
{
    public class BoardmanBme280 : II2CPeripheral
    {
        public BoardmanBme280()
        {
            Reset();
        }

        public void Reset()
        {
            Array.Clear(regs, 0, regs.Length);
            for(var i = 0; i < T.Length; i++) { Put16(0x88 + 2 * i, T[i]); }
            for(var i = 0; i < P.Length; i++) { Put16(0x8E + 2 * i, P[i]); }
            regs[0xA1] = H1;
            Put16(0xE1, H2);
            regs[0xE3] = H3;
            regs[0xE4] = (byte)(H4 >> 4);
            regs[0xE5] = (byte)((H4 & 15) | (H5 & 15) << 4);
            regs[0xE6] = (byte)(H5 >> 4);
            regs[0xE7] = unchecked((byte)H6);
            regs[Id] = 0x60;
            regs[0xF7] = regs[0xFA] = regs[0xFD] = 0x80;        // nothing measured yet
            humidityOn = false;
            pointer = 0;
            addressed = false;
        }

        // C, kPa and % relative humidity: what the part's surroundings have
        public decimal Temperature { get => (decimal)temperature; set => temperature = Within("Temperature", value, -40, 85, "C"); }
        public decimal Pressure { get => (decimal)pressure; set => pressure = Within("Pressure", value, 30, 110, "kPa (sea level: 101.325)"); }
        public decimal Humidity { get => (decimal)humidity; set => humidity = Within("Humidity", value, 0, 100, "%"); }

        // a register's address, its value, the next address...: only a read goes on by itself (6.2)
        public void Write(byte[] data)
        {
            foreach(var b in data)
            {
                if(!addressed)
                {
                    pointer = b;
                    addressed = true;
                    continue;
                }
                addressed = false;
                switch(pointer)
                {
                case SoftReset:
                    if(b == 0xB6) { Reset(); }
                    break;
                case ControlHumidity:
                    regs[ControlHumidity] = (byte)(b & 7);
                    break;
                case Control:                                   // a new ctrl_hum counts from here on
                    humidityOn = (regs[ControlHumidity] & 7) != 0;
                    regs[Control] = b;
                    if((b & 3) != 0) { Measure(); }
                    if((b & 3) == 1 || (b & 3) == 2) { regs[Control] = (byte)(b & ~3); }       // forced: once, then asleep
                    break;
                case Config:
                    regs[Config] = b;
                    break;
                }
            }
        }

        public byte[] Read(int count = 1)
        {
            if((regs[Control] & 3) == 3) { Measure(); }
            var result = new byte[count];
            for(var i = 0; i < count; i++) { result[i] = regs[pointer++]; }
            return result;
        }

        public void FinishTransmission()
        {
            addressed = false;
        }

        private static double Within(string what, decimal value, int least, int most, string unit)
        {
            if(value < least || value > most)
            {
                throw new RecoverableException($"BME280 {what}: {value} is outside {least} to {most} {unit}");
            }
            return (double)value;
        }

        private void Measure()
        {
            var raw = Find(x => Celsius(x), temperature, 1 << 20);
            var fine = Fine(raw);
            Put20(0xFA, regs[Control] >> 5 != 0 ? raw : 1 << 19);
            Put20(0xF7, (regs[Control] >> 2 & 7) != 0 ? Find(x => -Pascal(x, fine), -pressure * 1000, 1 << 20) : 1 << 19);
            var wet = humidityOn ? Find(x => Relative(x, fine), humidity, 1 << 16) : 1 << 15;
            regs[0xFD] = (byte)(wet >> 8);
            regs[0xFE] = (byte)wet;
        }

        // the raw value whose result, which grows with it, comes nearest
        private static int Find(Func<int, double> of, double wanted, int end)
        {
            int lo = 0, hi = end - 1;
            while(lo < hi)
            {
                var mid = (lo + hi) / 2;
                if(of(mid) < wanted) { lo = mid + 1; } else { hi = mid; }
            }
            return lo > 0 && wanted - of(lo - 1) < of(lo) - wanted ? lo - 1 : lo;
        }

        private static double Fine(int raw)
        {
            var b = raw / 131072.0 - T[0] / 8192.0;
            return (raw / 16384.0 - T[0] / 1024.0) * T[1] + b * b * T[2];
        }

        private static double Celsius(int raw)
        {
            return Fine(raw) / 5120;
        }

        private static double Pascal(int raw, double fine)
        {
            var a = fine / 2 - 64000;
            var b = a * a * P[5] / 32768 + a * P[4] * 2;
            b = b / 4 + P[3] * 65536.0;
            a = (P[2] * a * a / 524288 + P[1] * a) / 524288;
            a = (1 + a / 32768) * P[0];
            var p = (1048576 - raw - b / 4096) * 6250 / a;
            return p + (P[8] * p * p / 2147483648 + p * P[7] / 32768 + P[6]) / 16;
        }

        private static double Relative(int raw, double fine)
        {
            var h = fine - 76800;
            h = (raw - (H4 * 64.0 + H5 / 16384.0 * h)) * (H2 / 65536.0 * (1 + H6 / 67108864.0 * h * (1 + H3 / 67108864.0 * h)));
            return h * (1 - H1 * h / 524288);
        }

        private void Put16(int at, int value)
        {
            regs[at] = unchecked((byte)value);
            regs[at + 1] = unchecked((byte)(value >> 8));
        }

        private void Put20(int at, int value)
        {
            regs[at] = (byte)(value >> 12);
            regs[at + 1] = (byte)(value >> 4);
            regs[at + 2] = (byte)(value << 4);
        }

        private readonly byte[] regs = new byte[256];
        private byte pointer;
        private bool addressed;
        private bool humidityOn;
        private double temperature = 25;
        private double pressure = 101.325;
        private double humidity = 50;

        private const int Id = 0xD0, SoftReset = 0xE0, ControlHumidity = 0xF2, Control = 0xF4, Config = 0xF5;
        // one part's calibration: temperature and pressure from the example in Bosch's BMP280 datasheet (3.12), whose compensation is the same
        private static readonly int[] T = { 27504, 26435, -1000 };
        private static readonly int[] P = { 36477, -10685, 3024, 2855, 140, -7, 15500, -14600, 6000 };
        private const int H1 = 75, H2 = 361, H3 = 0, H4 = 340, H5 = 0, H6 = 30;
    }
}
