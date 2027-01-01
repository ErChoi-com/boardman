// What a USB host inside the emulation (BoardmanUsbHost) needs of a chip's device controller: the bus as the host drives it, and one transaction at a time.
using System;

namespace Antmicro.Renode.Peripherals.USB
{
    public enum BoardmanHandshake { Ack, Nak, Stall, None }

    public interface IBoardmanUsbDevice
    {
        bool Attached { get; }                  // its pull-up is on
        event Action RemoteWakeup;

        void HostConnect();
        void HostDisconnect();
        void HostReset();
        void HostSuspend();
        void HostResume();

        BoardmanHandshake Setup(int address, int endpoint, byte[] packet);
        BoardmanHandshake In(int address, int endpoint, out byte[] data, out bool data1);
        BoardmanHandshake Out(int address, int endpoint, byte[] data, bool data1);
    }
}
