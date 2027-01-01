//
// The flash interface of the STM32F0 and STM32F1 (RM0091 chapter 3, PM0075 for the F1): the access control register keeps its latency, the
// two keys open the control register, and a page or the whole of the flash is erased. Renode has nothing there on an F1, and on an F0
// registers that read 0 whatever is written, so ST's drivers never get past setting the latency.
//
// What the program writes to the flash goes straight into its memory, whether PG is set, the page erased or the controller locked.
// Protection, the option bytes' programming and the time an operation takes are not modelled.
//
// SPDX-License-Identifier: MIT
//
using Antmicro.Renode.Core;
using Antmicro.Renode.Logging;
using Antmicro.Renode.Peripherals.Bus;
using Antmicro.Renode.Peripherals.Memory;

namespace Antmicro.Renode.Peripherals.MTD
{
    [AllowedTranslations(AllowedTranslation.ByteToDoubleWord | AllowedTranslation.WordToDoubleWord)]
    public class BoardmanFlashF1 : IDoubleWordPeripheral, IKnownSize
    {
        public BoardmanFlashF1(IMachine machine, MappedMemory flash, uint pageSize)
        {
            this.flash = flash;
            this.pageSize = pageSize;
            Reset();
        }

        public void Reset()
        {
            access = 0x30;
            control = Lock;
            status = address = 0;
            keys = optionKeys = 0;
            IRQ.Set(false);
        }

        public uint ReadDoubleWord(long offset)
        {
            switch(offset)
            {
            case 0x00:
                return (access & ~Prefetching) | (access & 0x10) << 1;      // PRFTBS follows PRFTBE
            case 0x0C:
                return status;
            case 0x10:
                return control;
            case 0x1C:
                return 0x03FFFFFC;          // OBR, not protected, option bytes erased
            case 0x20:
                return 0xFFFFFFFF;          // WRPR
            default:
                return 0;                   // the keys and the address are write-only
            }
        }

        public void WriteDoubleWord(long offset, uint value)
        {
            switch(offset)
            {
            case 0x00:
                access = value & 0x1F;
                break;
            case 0x04:
                if(keys == 1 && value == Key2) control &= ~Lock;
                else if(value != Key1 && (control & Lock) != 0) this.Log(LogLevel.Warning, "a wrong key: a real chip's flash stays locked until its next reset");
                keys = value == Key1 ? 1 : 0;
                break;
            case 0x08:
                if(optionKeys == 1 && value == Key2) control |= OptionsOpen;
                optionKeys = value == Key1 ? 1 : 0;
                break;
            case 0x0C:
                status &= ~(value & 0x34);  // PGERR, WRPRTERR and EOP, each cleared by a 1
                break;
            case 0x10:
                if((control & Lock) != 0)
                {
                    this.Log(LogLevel.Warning, "CR written while it is locked: ignored");
                    break;
                }
                control = value & ~Start & ~OptionsOpen | control & value & OptionsOpen;
                if((value & Start) != 0) Erase();
                break;
            case 0x14:
                address = value;
                break;
            }
            IRQ.Set((control & 1 << 12) != 0 && (status & 0x20) != 0);
        }

        private void Erase()
        {
            if((control & 4) != 0)
            {
                flash.SetRange(0, flash.Size, 0xFF);
            }
            else if((control & 2) != 0)
            {
                var start = (address & 0x07FFFFFF) / pageSize * pageSize;
                if(start >= flash.Size)
                {
                    this.Log(LogLevel.Warning, "erase of a page at 0x{0:X}, beyond the chip's flash: ignored", address);
                    return;
                }
                flash.SetRange(start, pageSize, 0xFF);
            }
            status |= 0x20;
        }

        public long Size => 0x400;
        public GPIO IRQ { get; } = new GPIO();

        private uint access, control, status, address;
        private int keys, optionKeys;
        private readonly MappedMemory flash;
        private readonly uint pageSize;

        private const uint Key1 = 0x45670123, Key2 = 0xCDEF89AB, Lock = 0x80, Start = 0x40, OptionsOpen = 0x200, Prefetching = 0x20;
    }
}
