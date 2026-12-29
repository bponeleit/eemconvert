"""Instrument driver for Honeywell EEM-Converter over Modbus RTU."""

import logging
from typing import Optional

import minimalmodbus

logger = logging.getLogger(__name__)

VALID_PARITIES = ("N", "E", "O", "M", "S")
UINT16_MAX = 65535
UINT32_MAX = 0xFFFFFFFF


def _is_strict_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def check_counter(counter: int) -> None:
    """Check if counter address is valid (integer 1..4)."""
    if not _is_strict_int(counter) or not (1 <= counter <= 4):
        raise ValueError("Invalid counter: %r (expected integer 1..4)" % (counter,))


def check_uint16(value: int, name: str, min_value: int = 0) -> None:
    """Validate that value fits in a 16-bit unsigned Modbus register."""
    if not _is_strict_int(value) or not (min_value <= value <= UINT16_MAX):
        raise ValueError(
            "Invalid %s: %r (expected integer %d..%d)" % (name, value, min_value, UINT16_MAX)
        )


def check_uint32(value: int, name: str) -> None:
    """Validate that value fits in a 32-bit unsigned Modbus register pair."""
    if not _is_strict_int(value) or not (0 <= value <= UINT32_MAX):
        raise ValueError(
            "Invalid %s: %r (expected integer 0..%d)" % (name, value, UINT32_MAX)
        )


class EEMConvert(minimalmodbus.Instrument):
    """Instrument class for Honeywell EEM-Converter.

    Args:
        portname (str): Serial port path (e.g. '/dev/ttyUSB0').
        slaveaddress (int): Modbus slave address in the range 1 to 247.
        parity (str): Serial parity setting ('N', 'E', 'O', 'M', or 'S').
        baudrate (int, optional): Serial baudrate override.
        timeout (float, optional): Serial timeout override in seconds.
        close_after_each_call (bool): Close serial port after each Modbus call.
    """

    def __init__(
        self,
        portname: str,
        slaveaddress: int,
        parity: str = "E",
        baudrate: Optional[int] = None,
        timeout: Optional[float] = None,
        close_after_each_call: bool = False,
    ) -> None:
        if parity not in VALID_PARITIES:
            raise ValueError(
                "Invalid parity: %r (expected one of %s)" % (parity, ", ".join(VALID_PARITIES))
            )
        super().__init__(portname, slaveaddress)
        self.serial.parity = parity
        if baudrate is not None:
            self.serial.baudrate = baudrate
        if timeout is not None:
            self.serial.timeout = timeout
        self.close_after_each_call = close_after_each_call

    def close(self) -> None:
        """Close the underlying serial port if it is open."""
        serial_conn = getattr(self, "serial", None)
        if serial_conn is not None and getattr(serial_conn, "is_open", False):
            serial_conn.close()

    def __enter__(self) -> "EEMConvert":
        return self

    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        self.close()

    def get_firmware(self) -> float:
        """Return firmware version."""
        return self.read_register(0, 1)

    def get_num_registers(self) -> int:
        """Number of supported registers."""
        return self.read_register(1, 0)

    def get_baudrate(self) -> int:
        """Baudrate [BPS]."""
        return self.read_long(3)

    def get_type(self) -> str:
        """Device type string."""
        return self.read_string(6, 5)

    def get_hardware(self) -> float:
        """Hardware version."""
        return self.read_register(14, 1)

    def get_serialnumber(self) -> int:
        """Unique 32-bit serial number."""
        return self.read_long(15)

    def is_successful(self) -> bool:
        """Whether the last communication request succeeded."""
        return self.read_register(21) == 0

    def get_timeout(self) -> int:
        """Timeout value in ms."""
        return self.read_register(22, 0)

    def get_slaveaddress(self) -> int:
        """Modbus slave address."""
        return self.read_register(23, 0)

    def get_pulse_per_unit(self, counter: int) -> int:
        """Impulses per unit for the specified counter."""
        check_counter(counter)
        pulse = self.read_register(34 + counter)
        if pulse == 0:
            logger.warning("Counter %d reported pulse_per_unit=0; falling back to 1", counter)
            pulse = 1
        return pulse

    def get_counter(self, counter: int, pulse_per_unit: Optional[int] = None) -> float:
        """Get current scaled value of counter.

        When ``pulse_per_unit`` is supplied, it is used directly to avoid an
        extra Modbus register read per poll.
        """
        check_counter(counter)
        if pulse_per_unit is None:
            pulse = self.get_pulse_per_unit(counter)
        else:
            if not _is_strict_int(pulse_per_unit) or pulse_per_unit <= 0:
                raise ValueError(
                    "Invalid pulse_per_unit: %r (expected positive integer)" % (pulse_per_unit,)
                )
            pulse = pulse_per_unit
        _counter = 27 + (counter - 1) * 2
        return self.read_long(_counter) / pulse

    def set_pulse_per_unit(self, counter: int, value: int) -> None:
        """Set impulses per unit for the specified counter."""
        check_counter(counter)
        check_uint16(value, "pulse_per_unit", min_value=1)
        self.write_register(34 + counter, value)

    def set_counter(self, counter: int, value: int) -> None:
        """Set current raw value of counter."""
        check_counter(counter)
        check_uint32(value, "counter value")
        self.write_long(27 + (counter - 1) * 2, value)

    def get_id(self, counter: int) -> int:
        """User-defined ID of counter."""
        check_counter(counter)
        return self.read_register(38 + counter, 0)

    def set_id(self, counter: int, value: int) -> None:
        """Set user-defined ID of counter."""
        check_counter(counter)
        check_uint16(value, "counter id", min_value=0)
        self.write_register(38 + counter, value)
