// The system configuration block (SYSCFG) of the STM32F0, F4 and L0 as far as a program sees it: it keeps what is written, and its
// EXTICR registers say which port's pin goes to an external interrupt line (RM0091 9.1.2, RM0090 9.2.3, RM0376 10.2.5). Renode's files
// for these chips join the same pin of every port to the line, so that a signal on PA0 raised the interrupt that a program had set up for PC0.
//
// constants: bits that read as 1 whatever is written, "0x20=0x40000000;...".
using System.Collections.Generic;
using System.Linq;

using Antmicro.Renode.Core;
using Antmicro.Renode.Peripherals.Bus;

namespace Antmicro.Renode.Peripherals.Miscellaneous
{
    [AllowedTranslations(AllowedTranslation.ByteToDoubleWord | AllowedTranslation.WordToDoubleWord)]
    public class BoardmanSyscfg : IDoubleWordPeripheral, INumberedGPIOOutput, ILocalGPIOReceiver, IKnownSize
    {
        public BoardmanSyscfg(int size = 0x24, string constants = "")
        {
            words = new uint[size / 4];
            Connections = Enumerable.Range(0, Lines).ToDictionary(i => i, _ => (IGPIO)new GPIO());
            foreach(var said in constants.Split(new[] { ';' }, System.StringSplitOptions.RemoveEmptyEntries).Select(x => x.Split('=')))
            {
                fixedBits[System.Convert.ToInt64(said[0], 16)] = System.Convert.ToUInt32(said[1], 16);
            }
        }

        public IGPIOReceiver GetLocalReceiver(int port)
        {
            if(!ports.TryGetValue(port, out var pins))
            {
                ports[port] = pins = new Port(this, port);
            }
            return pins;
        }

        public uint ReadDoubleWord(long offset) => words[offset / 4] | (fixedBits.TryGetValue(offset, out var bits) ? bits : 0);

        public void WriteDoubleWord(long offset, uint value)
        {
            words[offset / 4] = value;
            if(offset >= Exticr && offset < Exticr + Lines)
            {
                for(var i = 0; i < 4; i++) Settle((int)(offset - Exticr) + i);
            }
        }

        public void Reset()                     // the pins keep their levels
        {
            System.Array.Clear(words, 0, words.Length);
            for(var i = 0; i < Lines; i++) Settle(i);
        }

        public long Size => 4 * words.Length;

        public IReadOnlyDictionary<int, IGPIO> Connections { get; }

        private void Settle(int line)
        {
            var port = (int)(words[Exticr / 4 + line / 4] >> 4 * (line % 4) & 0xF);
            Connections[line].Set(ports.TryGetValue(port, out var pins) && pins.Level[line]);
        }

        private readonly uint[] words;
        private readonly Dictionary<long, uint> fixedBits = new Dictionary<long, uint>();
        private readonly Dictionary<int, Port> ports = new Dictionary<int, Port>();

        private const int Exticr = 8, Lines = 16;

        private class Port : IGPIOReceiver
        {
            public Port(BoardmanSyscfg parent, int number)
            {
                this.parent = parent;
                this.number = number;
            }

            public void OnGPIO(int pin, bool value)
            {
                if(pin < 0 || pin >= Lines)
                {
                    return;
                }
                Level[pin] = value;
                if((parent.words[Exticr / 4 + pin / 4] >> 4 * (pin % 4) & 0xF) == number) parent.Connections[pin].Set(value);
            }

            public void Reset()
            {
            }

            public readonly bool[] Level = new bool[Lines];
            private readonly BoardmanSyscfg parent;
            private readonly int number;
        }
    }
}
