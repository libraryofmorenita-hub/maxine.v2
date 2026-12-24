"""A stand-in for MicroPython's `bluetooth`, so the BLE layers can be tested.

ble_peripheral and ble_central are pure protocol glue: advertising payloads,
IRQ dispatch, handle arithmetic. None of it needs a radio to verify, but all of
it was unreachable because `import bluetooth` fails on a laptop.

FakeBLE records every call so a test can assert what the driver asked the stack
to do, and `fire` lets a test deliver an IRQ event the way the stack would.
"""


class UUID:
    def __init__(self, value):
        self.value = value

    def __eq__(self, other):
        return isinstance(other, UUID) and other.value == self.value

    def __hash__(self):
        return hash(self.value)

    def __repr__(self):
        return f"UUID({self.value!r})"


class BLE:
    def __init__(self):
        self.calls = []            # (method, args) in order
        self.handler = None
        self.is_active = False
        self.next_handle = 10

    def _log(self, name, *args):
        self.calls.append((name, args))

    def active(self, on=None):
        if on is None:
            return self.is_active
        self.is_active = on
        self._log("active", on)

    def irq(self, handler):
        self.handler = handler
        self._log("irq", handler)

    def gatts_register_services(self, services):
        out = []
        for _uuid, chars in services:
            handles = []
            for _c in chars:
                handles.append(self.next_handle)
                self.next_handle += 10
            out.append(tuple(handles))
        self._log("gatts_register_services", services)
        return tuple(out)

    def gap_advertise(self, interval_us, payload=None):
        self._log("gap_advertise", interval_us, payload)

    def gatts_write(self, handle, data):
        self._log("gatts_write", handle, bytes(data))

    def gatts_notify(self, conn, handle):
        self._log("gatts_notify", conn, handle)

    def gap_scan(self, duration_ms, interval_us=None, window_us=None, active=None):
        self._log("gap_scan", duration_ms, interval_us, window_us, active)

    def gap_connect(self, addr_type, addr):
        self._log("gap_connect", addr_type, bytes(addr))

    def gattc_discover_characteristics(self, conn, start, end):
        self._log("gattc_discover_characteristics", conn, start, end)

    def gattc_write(self, conn, handle, data, mode=0):
        self._log("gattc_write", conn, handle, bytes(data), mode)

    # test helpers

    def fire(self, event, data):
        """Deliver an IRQ the way the BLE stack would."""
        self.handler(event, data)

    def did(self, name):
        return [a for n, a in self.calls if n == name]
