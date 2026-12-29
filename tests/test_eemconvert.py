"""Unit tests for src.eemconvert."""

import unittest

from tests.stubs import install_stubs

install_stubs()

from src.eemconvert import (  # noqa: E402
    EEMConvert,
    check_counter,
    check_uint16,
    check_uint32,
)


class TestValidationHelpers(unittest.TestCase):
    def test_check_counter_valid(self):
        for counter in (1, 2, 3, 4):
            check_counter(counter)

    def test_check_counter_invalid(self):
        for bad in (0, 5, -1, True, False, "1", 1.5, None):
            with self.assertRaises(ValueError):
                check_counter(bad)

    def test_check_uint16(self):
        check_uint16(0, "id")
        check_uint16(65535, "id")
        check_uint16(1, "pulse", min_value=1)
        for bad in (-1, 65536, True, "10"):
            with self.assertRaises(ValueError):
                check_uint16(bad, "id")
        with self.assertRaises(ValueError):
            check_uint16(0, "pulse", min_value=1)

    def test_check_uint32(self):
        check_uint32(0, "counter")
        check_uint32(0xFFFFFFFF, "counter")
        for bad in (-1, 0x100000000, False, "100"):
            with self.assertRaises(ValueError):
                check_uint32(bad, "counter")


class TestEEMConvert(unittest.TestCase):
    def setUp(self):
        self.dev = EEMConvert("/dev/ttyUSB0", 1)

    def test_init_options_and_parity_validation(self):
        dev = EEMConvert(
            "/dev/ttyUSB1",
            2,
            parity="O",
            baudrate=9600,
            timeout=0.5,
            close_after_each_call=True,
        )
        self.assertEqual(dev.serial.parity, "O")
        self.assertEqual(dev.serial.baudrate, 9600)
        self.assertEqual(dev.serial.timeout, 0.5)
        self.assertTrue(dev.close_after_each_call)

        with self.assertRaises(ValueError):
            EEMConvert("/dev/ttyUSB0", 1, parity="X")

    def test_register_addresses_all_counters(self):
        for counter in (1, 2, 3, 4):
            pulse_reg = 34 + counter
            counter_reg = 27 + (counter - 1) * 2
            id_reg = 38 + counter

            self.dev.set_pulse_per_unit(counter, 100)
            self.dev.set_counter(counter, 12345)
            self.dev.set_id(counter, counter + 10)

            self.assertEqual(self.dev.registers[pulse_reg], 100)
            self.assertEqual(self.dev.longs[counter_reg], 12345)
            self.assertEqual(self.dev.registers[id_reg], counter + 10)

            self.assertEqual(self.dev.get_pulse_per_unit(counter), 100)
            self.assertAlmostEqual(self.dev.get_counter(counter), 123.45)
            self.assertEqual(self.dev.get_id(counter), counter + 10)

    def test_get_counter_avoids_second_read_when_pulse_provided(self):
        self.dev.longs[27] = 54321
        self.dev.calls = []
        value = self.dev.get_counter(1, pulse_per_unit=100)
        self.assertAlmostEqual(value, 543.21)
        self.assertEqual(self.dev.calls, [("read_long", 27)])

    def test_get_counter_reads_pulse_when_omitted(self):
        self.dev.longs[29] = 2500
        self.dev.registers[36] = 100
        self.dev.calls = []
        value = self.dev.get_counter(2)
        self.assertAlmostEqual(value, 25.0)
        self.assertEqual(
            self.dev.calls,
            [("read_register", 36, 0), ("read_long", 29)],
        )

    def test_get_counter_rejects_invalid_pulse(self):
        for bad in (0, -5, True, "10"):
            with self.assertRaises(ValueError):
                self.dev.get_counter(1, pulse_per_unit=bad)

    def test_get_pulse_per_unit_warns_on_zero(self):
        self.dev.registers[35] = 0
        with self.assertLogs("src.eemconvert", level="WARNING") as logs:
            pulse = self.dev.get_pulse_per_unit(1)
        self.assertEqual(pulse, 1)
        self.assertTrue(any("pulse_per_unit=0" in line for line in logs.output))

    def test_setters_validate_bounds(self):
        with self.assertRaises(ValueError):
            self.dev.set_pulse_per_unit(1, 0)
        with self.assertRaises(ValueError):
            self.dev.set_pulse_per_unit(1, 70000)
        with self.assertRaises(ValueError):
            self.dev.set_counter(1, -1)
        with self.assertRaises(ValueError):
            self.dev.set_counter(1, 0x100000000)
        with self.assertRaises(ValueError):
            self.dev.set_id(1, 70000)

    def test_firmware_and_hardware_return_float(self):
        self.dev.registers[0] = 23
        self.dev.registers[14] = 12
        self.assertIsInstance(self.dev.get_firmware(), float)
        self.assertAlmostEqual(self.dev.get_firmware(), 2.3)
        self.assertIsInstance(self.dev.get_hardware(), float)
        self.assertAlmostEqual(self.dev.get_hardware(), 1.2)

    def test_close_and_context_manager(self):
        with EEMConvert("/dev/ttyUSB0", 1) as dev:
            self.assertTrue(dev.serial.is_open)
        self.assertTrue(dev.serial.closed)
        self.assertFalse(dev.serial.is_open)
        # Second close is a safe no-op
        dev.close()


if __name__ == "__main__":
    unittest.main()
