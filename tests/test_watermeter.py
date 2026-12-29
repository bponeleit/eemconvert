"""Unit tests for src.watermeter."""

import json
import os
import tempfile
import threading
import unittest
from datetime import datetime

from tests.stubs import FakeMQTTClient, install_stubs

install_stubs()

from src.eemconvert import EEMConvert  # noqa: E402
from src.watermeter import (  # noqa: E402
    Config,
    Watermeter,
    Watertype,
    create_mqtt_client,
    publish_reading,
    run,
)


class TestWatermeterClass(unittest.TestCase):
    def setUp(self):
        self.dev = EEMConvert("/dev/ttyUSB0", 1)
        self.dev.registers[35] = 100
        self.dev.registers[36] = 50
        self.dev.longs[27] = 12345
        self.dev.longs[29] = 6789

    def test_startup_skips_write_when_pulse_matches(self):
        self.dev.calls = []
        Watermeter(self.dev, Watertype.WARM, 1, pulse_per_unit=100)
        write_calls = [c for c in self.dev.calls if c[0] == "write_register"]
        self.assertEqual(write_calls, [])

    def test_startup_writes_when_pulse_differs(self):
        self.dev.calls = []
        Watermeter(self.dev, Watertype.COLD, 2, pulse_per_unit=100)
        write_calls = [c for c in self.dev.calls if c[0] == "write_register"]
        self.assertEqual(write_calls, [("write_register", 36, 100)])

    def test_startup_skips_sync_when_disabled(self):
        self.dev.calls = []
        Watermeter(self.dev, Watertype.COLD, 2, pulse_per_unit=100, sync_pulse_per_unit=False)
        self.assertEqual(self.dev.calls, [])

    def test_str_is_pure_no_modbus_io(self):
        meter = Watermeter(self.dev, Watertype.WARM, 1, pulse_per_unit=100)
        self.dev.calls = []
        text = str(meter)
        self.assertIn("WARM", text)
        self.assertEqual(self.dev.calls, [])

    def test_payload_schema_and_single_read(self):
        meter = Watermeter(self.dev, Watertype.WARM, 1, pulse_per_unit=100)
        self.dev.calls = []
        payload = json.loads(meter.to_json())
        self.assertEqual(set(payload.keys()), set(["Time", "WATER"]))
        # Timestamp keeps legacy "YYYY-MM-DD HH:MM:SS.ffffff" wire format
        datetime.strptime(payload["Time"], "%Y-%m-%d %H:%M:%S.%f")
        self.assertEqual(payload["WATER"]["Type"], "WARM")
        self.assertAlmostEqual(payload["WATER"]["Total"], 123.45)
        self.assertEqual(self.dev.calls, [("read_long", 27)])


class TestConfig(unittest.TestCase):
    def test_defaults(self):
        cfg = Config.load(env={})
        self.assertEqual(cfg.mqtt_host, "localhost")
        self.assertEqual(cfg.mqtt_port, 1883)
        self.assertEqual(cfg.mqtt_topic, "/places/our place/groundfloor/water")
        self.assertEqual(cfg.warm_meter_id, 1)
        self.assertEqual(cfg.cold_meter_id, 2)
        self.assertEqual(cfg.pulse_per_unit, 100)
        self.assertTrue(cfg.sync_pulse_per_unit)

    def test_ini_file_and_env_override(self):
        ini_content = (
            "[mqtt]\n"
            "host = broker.example.com\n"
            "port = 8883\n"
            "tls = true\n"
            "username = user1\n"
            "[modbus]\n"
            "serial_port = /dev/serial/by-id/usb-test\n"
            "address = 2\n"
            "baudrate = 9600\n"
            "timeout = 0.75\n"
            "[watermeter]\n"
            "poll_interval = 15\n"
            "sync_pulse_per_unit = false\n"
            "[logging]\n"
            "level = DEBUG\n"
        )
        fd, path = tempfile.mkstemp(suffix=".ini")
        try:
            with os.fdopen(fd, "w") as handle:
                handle.write(ini_content)
            cfg = Config.load(
                config_path=path,
                env={
                    "WATERMETER_MQTT_HOST": "override.example.com",
                    "WATERMETER_POLL_INTERVAL": "45.5",
                },
            )
            self.assertEqual(cfg.mqtt_host, "override.example.com")
            self.assertEqual(cfg.mqtt_port, 8883)
            self.assertTrue(cfg.mqtt_tls)
            self.assertEqual(cfg.mqtt_username, "user1")
            self.assertEqual(cfg.serial_port, "/dev/serial/by-id/usb-test")
            self.assertEqual(cfg.modbus_address, 2)
            self.assertEqual(cfg.modbus_baudrate, 9600)
            self.assertAlmostEqual(cfg.modbus_timeout, 0.75)
            self.assertAlmostEqual(cfg.poll_interval, 45.5)
            self.assertFalse(cfg.sync_pulse_per_unit)
            self.assertEqual(cfg.log_level, "DEBUG")
        finally:
            os.remove(path)

    def test_missing_config_file_raises(self):
        with self.assertRaises(FileNotFoundError):
            Config.load(config_path="/nonexistent/watermeter.ini", env={})


class TestPublishAndRun(unittest.TestCase):
    def test_publish_reading_warns_on_error_rc(self):
        dev = EEMConvert("/dev/ttyUSB0", 1)
        dev.registers[35] = 100
        dev.longs[27] = 1000
        meter = Watermeter(dev, Watertype.WARM, 1, pulse_per_unit=100)
        client = FakeMQTTClient()
        client.publish_rc = 4

        with self.assertLogs("src.watermeter", level="WARNING") as logs:
            ok = publish_reading(client, "test/topic", meter, qos=1)
        self.assertFalse(ok)
        self.assertTrue(any("publish failed" in line for line in logs.output))

    def test_create_mqtt_client_configures_auth_tls_lwt(self):
        cfg = Config(
            mqtt_host="broker.example.com",
            mqtt_username="alice",
            mqtt_password="secret",
            mqtt_tls=True,
            mqtt_ca_certs="/tmp/ca.pem",
            mqtt_status_topic="water/status",
            mqtt_qos=1,
        )
        client = create_mqtt_client(cfg)
        self.assertEqual(client.username, "alice")
        self.assertEqual(client.password, "secret")
        self.assertEqual(client.tls_args, {"ca_certs": "/tmp/ca.pem"})
        self.assertEqual(client.will, ("water/status", "offline", 1, True))

    def test_run_starts_loop_before_publish_and_cleans_up(self):
        cfg = Config(
            mqtt_host="broker.example.com",
            mqtt_status_topic="water/status",
            poll_interval=0.01,
            startup_delay=0.0,
        )
        created_clients = []
        created_devs = []

        def make_mqtt(c):
            cli = FakeMQTTClient(client_id=c.mqtt_client_id)
            created_clients.append(cli)
            return cli

        def make_dev(c):
            dev = EEMConvert(c.serial_port, c.modbus_address)
            dev.registers[35] = 100
            dev.registers[36] = 100
            dev.longs[27] = 500
            dev.longs[29] = 1200
            created_devs.append(dev)
            return dev

        rc = run(
            cfg,
            once=True,
            instrument_factory=make_dev,
            mqtt_factory=make_mqtt,
        )
        self.assertEqual(rc, 0)
        cli = created_clients[0]
        dev = created_devs[0]

        event_names = [e[0] for e in cli.events]
        connect_idx = event_names.index("connect")
        loop_start_idx = event_names.index("loop_start")
        first_data_pub = next(
            i for i, e in enumerate(cli.events) if e[0] == "publish" and e[1] == cfg.mqtt_topic
        )
        self.assertLess(connect_idx, loop_start_idx)
        self.assertLess(loop_start_idx, first_data_pub)
        self.assertIn("loop_stop", event_names)
        self.assertIn("disconnect", event_names)
        self.assertTrue(dev.serial.closed)

        water_msgs = [json.loads(p[1]) for p in cli.published if p[0] == cfg.mqtt_topic]
        self.assertEqual([m["WATER"]["Type"] for m in water_msgs], ["WARM", "COLD"])
        self.assertAlmostEqual(water_msgs[0]["WATER"]["Total"], 5.0)
        self.assertAlmostEqual(water_msgs[1]["WATER"]["Total"], 12.0)

    def test_run_dry_run_skips_mqtt(self):
        cfg = Config(poll_interval=0.01)

        def fail_mqtt(c):
            raise AssertionError("MQTT factory should not be called in dry_run")

        def make_dev(c):
            dev = EEMConvert(c.serial_port, c.modbus_address)
            dev.registers[35] = 100
            dev.registers[36] = 100
            return dev

        with self.assertLogs("src.watermeter", level="INFO") as logs:
            rc = run(
                cfg,
                once=True,
                dry_run=True,
                instrument_factory=make_dev,
                mqtt_factory=fail_mqtt,
            )
        self.assertEqual(rc, 0)
        self.assertTrue(any("Dry-run WARM" in line for line in logs.output))
        self.assertTrue(any("Dry-run COLD" in line for line in logs.output))

    def test_run_recovers_from_transient_serial_error(self):
        stop_event = threading.Event()
        cfg = Config(poll_interval=0.01, max_backoff=0.02, startup_delay=0.0)
        created_clients = []
        created_devs = []
        attempts = [0]

        def make_mqtt(c):
            cli = FakeMQTTClient()
            created_clients.append(cli)
            return cli

        class FlakyInstrument(EEMConvert):
            def __init__(self, port, addr, parity="E", baudrate=None, timeout=None):
                super().__init__(port, addr, parity=parity, baudrate=baudrate, timeout=timeout)
                self.registers[35] = 100
                self.registers[36] = 100
                self.longs[27] = 1000
                self.longs[29] = 2000

            def read_long(self, registeraddress):
                if attempts[0] == 0:
                    attempts[0] += 1
                    raise IOError("transient RS-485 error")
                attempts[0] += 1
                result = super().read_long(registeraddress)
                if attempts[0] >= 3:
                    stop_event.set()
                return result

        def make_dev(c):
            dev = FlakyInstrument(c.serial_port, c.modbus_address)
            created_devs.append(dev)
            return dev

        with self.assertLogs("src.watermeter", level="ERROR"):
            rc = run(
                cfg,
                stop_event=stop_event,
                instrument_factory=make_dev,
                mqtt_factory=make_mqtt,
            )

        self.assertEqual(rc, 0)
        self.assertEqual(len(created_devs), 2)
        self.assertTrue(created_devs[0].serial.closed)
        self.assertTrue(created_devs[1].serial.closed)
        water_msgs = [p for p in created_clients[0].published if p[0] == cfg.mqtt_topic]
        self.assertEqual(len(water_msgs), 2)


if __name__ == "__main__":
    unittest.main()
