"""Puts the FPGA's design into the board's flash, through the microcontroller: python load_flash.py ../gateware/fpga/fpga_computer.fitted.bin

The board is powered, runs this folder's firmware and hangs on a debug probe (J2, SWD) that OpenOCD knows. The firmware does the
writing: this only fills its mailbox (`job` in main.c) while it runs, a page at a time, and reads everything back at the end."""
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ERASE, WRITE, READ, RUN = 1, 2, 3, 4
SECTOR, PAGE, FLASH = 65536, 256, 16 * 1024 * 1024


def symbol(name, elf=HERE / "build/firmware.elf"):
    lines = subprocess.run(["arm-none-eabi-nm", str(elf)], capture_output=True, text=True, check=True).stdout.splitlines()
    return next(int(x.split()[0], 16) for x in lines if x.split()[-1] == name)


class OpenOcd:
    """Memory of the running chip, through OpenOCD's Tcl port."""
    def __init__(self, probe="interface/stlink.cfg", port=6666):
        if not shutil.which("openocd"):
            raise SystemExit("openocd is not on PATH")
        self.process = subprocess.Popen(["openocd", "-f", probe, "-f", "target/stm32f0x.cfg", "-c", f"tcl_port {port}"])
        for _ in range(50):
            time.sleep(0.1)
            try:
                self.socket = socket.create_connection(("127.0.0.1", port), 5)
                return
            except OSError:
                if self.process.poll() is not None:
                    break
        self.close()
        raise SystemExit("OpenOCD found no board")

    def ask(self, line):
        self.socket.sendall(line.encode() + b"\x1a")
        answer = b""
        while not answer.endswith(b"\x1a"):
            part = self.socket.recv(4096)
            if not part:
                raise SystemExit("OpenOCD ended")
            answer += part
        return answer[:-1].decode()

    def write(self, address, data):
        self.ask(f"write_memory {address:#x} 8 {{{' '.join(map(str, data))}}}")

    def read(self, address, n):
        return bytes(int(x, 0) for x in self.ask(f"read_memory {address:#x} 8 {n}").split())

    def close(self):
        self.process.terminate()


def load(memory, job, image, wait=lambda: time.sleep(0.002), tries=3000, say=print):
    """image into the flash and back; memory: read(address, n) and write(address, bytes); job: the mailbox's address."""
    if not image or len(image) > FLASH:
        raise SystemExit(f"an image of {len(image)} bytes doesn't fit the 16 MB flash")

    def do(what, at=0, n=0, data=b""):
        if data:
            memory.write(job + 12, data)
        memory.write(job + 4, at.to_bytes(4, "little") + n.to_bytes(4, "little"))
        memory.write(job, what.to_bytes(4, "little"))
        for _ in range(tries):
            if what == RUN:
                return b""
            wait()
            if memory.read(job, 4) == bytes(4):
                return memory.read(job + 12, n) if what == READ else b""
        raise SystemExit("the board doesn't answer: is this firmware on it, and are its three supplies up (LED steady, or four blinks)?")

    for at in range(0, len(image), SECTOR):
        do(ERASE, at)
    say(f"erased {-(-len(image) // SECTOR) * SECTOR // 1024} kB")
    pages = [(at, image[at:at + PAGE]) for at in range(0, len(image), PAGE)]
    # the first page, which the FPGA looks for a design by, goes in last, once the rest is known to be right: a load that breaks off
    # leaves a flash that starts nothing, not half a design
    for part in (pages[1:], pages[:1]):
        for at, page in part:
            if page.strip(b"\xff"):         # an erased page is all ones already
                do(WRITE, at, len(page), page)
        wrong = [at for at, page in part if do(READ, at, len(page)) != page]
        if wrong:
            if wrong[0] == 0:
                do(ERASE, 0)
            raise SystemExit(f"{len(wrong)} of {len(pages)} pages read back wrong, the first at {wrong[0]:#x}: the FPGA stays in reset")
    say(f"wrote {len(image)} bytes")
    say("read back: the same. Starting the board again")
    do(RUN)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    board = OpenOcd()
    try:
        load(board, symbol("job"), Path(sys.argv[1]).read_bytes())
    finally:
        board.close()
