"""A stand-in for MicroPython's `machine`, so the hardware-facing firmware can
be exercised on a laptop.

The sensor drivers and both main loops were written, compile, and had no tests,
because importing them pulls in `machine`, which only exists on the board. That
left 343 lines reachable only at the bench. This module closes that gap: the
logic gets tested here so a bench session finds wiring faults rather than typos.

FakeI2C keeps a register map per device address and records every write, so a
test can assert both what a driver configured and what it read back.
"""


# main.py builds its I2C at import time, before a test can hand one in, and the
# MAX30102 constructor rejects a bus with no part ID. A test seeds this first so
# importing the module gets a bus with plausible silicon behind it.
DEFAULT_REGISTERS = {}


class FakeI2C:
    def __init__(self, registers=None, freq=100_000):
        # {addr: {reg: bytes}}
        if registers is None:
            registers = DEFAULT_REGISTERS
        self.registers = {a: dict(r) for a, r in (registers or {}).items()}
        self.freq = freq
        self.writes = []   # (addr, reg, bytes) in order
        self.reads = []    # (addr, reg, nbytes) in order
        self.fail_on = set()

    def writeto_mem(self, addr, reg, data):
        if (addr, reg) in self.fail_on:
            raise OSError("fake bus error")
        self.writes.append((addr, reg, bytes(data)))
        self.registers.setdefault(addr, {})[reg] = bytes(data)

    def readfrom_mem(self, addr, reg, n):
        if (addr, reg) in self.fail_on:
            raise OSError("fake bus error")
        self.reads.append((addr, reg, n))
        dev = self.registers.get(addr)
        if dev is None:
            raise OSError(f"no device at 0x{addr:02X}")
        val = dev.get(reg, b"\x00" * n)
        if callable(val):          # lets a test return a changing value
            val = val()
        return bytes(val[:n]).ljust(n, b"\x00")

    def scan(self):
        return sorted(self.registers)

    def wrote(self, addr, reg):
        """The last byte written to a register, or None."""
        for a, r, d in reversed(self.writes):
            if a == addr and r == reg:
                return d[0] if len(d) == 1 else d
        return None


class Pin:
    OUT = "out"
    IN = "in"

    def __init__(self, num, mode=None, *a, **kw):
        self.num, self.mode, self.value_ = num, mode, 0

    def value(self, v=None):
        if v is None:
            return self.value_
        self.value_ = v

    def on(self):
        self.value_ = 1

    def off(self):
        self.value_ = 0


class ADC:
    """12-bit, like the ESP32. Set `.raw` to choose what read() returns."""

    ATTN_11DB = 3

    def __init__(self, pin, raw=2048):
        self.pin, self.raw = pin, raw

    def read(self):
        return self.raw

    def atten(self, _):
        pass


class I2C(FakeI2C):
    """machine.I2C(bus, scl=, sda=, freq=) — the signature main.py uses."""

    def __init__(self, bus=0, scl=None, sda=None, freq=400_000, registers=None):
        super().__init__(registers=registers, freq=freq)
        self.bus, self.scl, self.sda = bus, scl, sda


class UART:
    """machine.UART(port, baudrate, tx=, rx=) — what the cuff is wired to.

    `lines` is a list the test fills; readline() pops the next one, returning
    None when empty, the way a real UART reports an idle bus.
    """

    def __init__(self, port=0, baudrate=9600, tx=None, rx=None, lines=None):
        self.port, self.baudrate, self.tx, self.rx = port, baudrate, tx, rx
        self.lines = list(lines or [])
        self.written = []

    def write(self, data):
        self.written.append(bytes(data))
        return len(data)

    def readline(self):
        return self.lines.pop(0) if self.lines else None

    def any(self):
        return len(self.lines)


class SPI:
    def __init__(self, bus=0, baudrate=0, sck=None, mosi=None, miso=None, **kw):
        self.bus, self.baudrate = bus, baudrate
        self.written = []

    def write(self, data):
        self.written.append(bytes(data))
