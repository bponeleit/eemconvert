#!/usr/bin/env python3
"""Poll Honeywell EEM-Converter water meters and publish readings over MQTT."""

import argparse
import configparser
import json
import logging
import os
import signal
import sys
import threading
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Callable, Dict, List, Optional, Tuple

import paho.mqtt.client as mqtt

try:
    from .eemconvert import EEMConvert
except (ImportError, SystemError):
    from eemconvert import EEMConvert

logger = logging.getLogger(__name__)

DEFAULT_MQTT_HOST = "localhost"
DEFAULT_MQTT_PORT = 1883
DEFAULT_MQTT_CLIENT_ID = "Watermeter_Groundfloor"
DEFAULT_MQTT_TOPIC = "/places/our place/groundfloor/water"
DEFAULT_MQTT_QOS = 1
DEFAULT_MQTT_KEEPALIVE = 60
DEFAULT_SERIAL_PORT = "/dev/ttyUSB0"
DEFAULT_MODBUS_ADDRESS = 1
DEFAULT_MODBUS_PARITY = "E"
DEFAULT_WARM_METER_ID = 1
DEFAULT_COLD_METER_ID = 2
DEFAULT_PULSE_PER_UNIT = 100
DEFAULT_SYNC_PULSE_PER_UNIT = True
DEFAULT_POLL_INTERVAL = 30.0
DEFAULT_MAX_BACKOFF = 300.0
DEFAULT_STARTUP_DELAY = 0.0
DEFAULT_LOG_LEVEL = "INFO"


def _parse_bool(value: Any, name: str) -> bool:
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off"):
        return False
    raise ValueError("Invalid boolean for %s: %r" % (name, value))


def _parse_optional_str(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def _parse_optional_int(value: Optional[str], name: str) -> Optional[int]:
    text = _parse_optional_str(value)
    if text is None:
        return None
    try:
        return int(text)
    except ValueError:
        raise ValueError("Invalid integer for %s: %r" % (name, value))


def _parse_optional_float(value: Optional[str], name: str) -> Optional[float]:
    text = _parse_optional_str(value)
    if text is None:
        return None
    try:
        return float(text)
    except ValueError:
        raise ValueError("Invalid float for %s: %r" % (name, value))


class Config:
    """Runtime configuration loaded from defaults, optional INI file, and env."""

    def __init__(
        self,
        mqtt_host: str = DEFAULT_MQTT_HOST,
        mqtt_port: int = DEFAULT_MQTT_PORT,
        mqtt_client_id: str = DEFAULT_MQTT_CLIENT_ID,
        mqtt_username: Optional[str] = None,
        mqtt_password: Optional[str] = None,
        mqtt_tls: bool = False,
        mqtt_ca_certs: Optional[str] = None,
        mqtt_topic: str = DEFAULT_MQTT_TOPIC,
        mqtt_status_topic: Optional[str] = None,
        mqtt_qos: int = DEFAULT_MQTT_QOS,
        mqtt_keepalive: int = DEFAULT_MQTT_KEEPALIVE,
        serial_port: str = DEFAULT_SERIAL_PORT,
        modbus_address: int = DEFAULT_MODBUS_ADDRESS,
        modbus_parity: str = DEFAULT_MODBUS_PARITY,
        modbus_baudrate: Optional[int] = None,
        modbus_timeout: Optional[float] = None,
        warm_meter_id: int = DEFAULT_WARM_METER_ID,
        cold_meter_id: int = DEFAULT_COLD_METER_ID,
        pulse_per_unit: int = DEFAULT_PULSE_PER_UNIT,
        sync_pulse_per_unit: bool = DEFAULT_SYNC_PULSE_PER_UNIT,
        poll_interval: float = DEFAULT_POLL_INTERVAL,
        max_backoff: float = DEFAULT_MAX_BACKOFF,
        startup_delay: float = DEFAULT_STARTUP_DELAY,
        log_level: str = DEFAULT_LOG_LEVEL,
    ) -> None:
        self.mqtt_host = mqtt_host
        self.mqtt_port = mqtt_port
        self.mqtt_client_id = mqtt_client_id
        self.mqtt_username = mqtt_username
        self.mqtt_password = mqtt_password
        self.mqtt_tls = mqtt_tls
        self.mqtt_ca_certs = mqtt_ca_certs
        self.mqtt_topic = mqtt_topic
        self.mqtt_status_topic = mqtt_status_topic
        self.mqtt_qos = mqtt_qos
        self.mqtt_keepalive = mqtt_keepalive
        self.serial_port = serial_port
        self.modbus_address = modbus_address
        self.modbus_parity = modbus_parity
        self.modbus_baudrate = modbus_baudrate
        self.modbus_timeout = modbus_timeout
        self.warm_meter_id = warm_meter_id
        self.cold_meter_id = cold_meter_id
        self.pulse_per_unit = pulse_per_unit
        self.sync_pulse_per_unit = sync_pulse_per_unit
        self.poll_interval = poll_interval
        self.max_backoff = max_backoff
        self.startup_delay = startup_delay
        self.log_level = log_level

    @classmethod
    def load(
        cls,
        config_path: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
    ) -> "Config":
        """Load configuration from defaults, optional INI file, and env overrides."""
        environ = os.environ if env is None else env
        parser = configparser.ConfigParser(interpolation=None)
        if config_path is not None:
            if not os.path.isfile(config_path):
                raise FileNotFoundError("Config file not found: %s" % config_path)
            parser.read(config_path)

        def get_raw(section: str, option: str, env_key: str) -> Optional[str]:
            if env_key in environ:
                return environ[env_key]
            if parser.has_option(section, option):
                return parser.get(section, option)
            return None

        kwargs = {}  # type: Dict[str, Any]

        str_fields = [
            ("mqtt_host", "mqtt", "host", "WATERMETER_MQTT_HOST"),
            ("mqtt_client_id", "mqtt", "client_id", "WATERMETER_MQTT_CLIENT_ID"),
            ("mqtt_topic", "mqtt", "topic", "WATERMETER_MQTT_TOPIC"),
            ("serial_port", "modbus", "serial_port", "WATERMETER_SERIAL_PORT"),
            ("modbus_parity", "modbus", "parity", "WATERMETER_MODBUS_PARITY"),
            ("log_level", "logging", "level", "WATERMETER_LOG_LEVEL"),
        ]
        for attr, section, option, env_key in str_fields:
            raw = get_raw(section, option, env_key)
            if raw is not None and raw.strip() != "":
                kwargs[attr] = raw.strip()

        opt_str_fields = [
            ("mqtt_username", "mqtt", "username", "WATERMETER_MQTT_USERNAME"),
            ("mqtt_password", "mqtt", "password", "WATERMETER_MQTT_PASSWORD"),
            ("mqtt_ca_certs", "mqtt", "ca_certs", "WATERMETER_MQTT_CA_CERTS"),
            ("mqtt_status_topic", "mqtt", "status_topic", "WATERMETER_MQTT_STATUS_TOPIC"),
        ]
        for attr, section, option, env_key in opt_str_fields:
            raw = get_raw(section, option, env_key)
            if raw is not None:
                kwargs[attr] = _parse_optional_str(raw)

        int_fields = [
            ("mqtt_port", "mqtt", "port", "WATERMETER_MQTT_PORT"),
            ("mqtt_qos", "mqtt", "qos", "WATERMETER_MQTT_QOS"),
            ("mqtt_keepalive", "mqtt", "keepalive", "WATERMETER_MQTT_KEEPALIVE"),
            ("modbus_address", "modbus", "address", "WATERMETER_MODBUS_ADDRESS"),
            ("warm_meter_id", "watermeter", "warm_meter_id", "WATERMETER_WARM_METER_ID"),
            ("cold_meter_id", "watermeter", "cold_meter_id", "WATERMETER_COLD_METER_ID"),
            ("pulse_per_unit", "watermeter", "pulse_per_unit", "WATERMETER_PULSE_PER_UNIT"),
        ]
        for attr, section, option, env_key in int_fields:
            raw = get_raw(section, option, env_key)
            if raw is not None and raw.strip() != "":
                parsed = _parse_optional_int(raw, env_key)
                if parsed is not None:
                    kwargs[attr] = parsed

        raw_baud = get_raw("modbus", "baudrate", "WATERMETER_MODBUS_BAUDRATE")
        if raw_baud is not None:
            kwargs["modbus_baudrate"] = _parse_optional_int(raw_baud, "WATERMETER_MODBUS_BAUDRATE")

        raw_timeout = get_raw("modbus", "timeout", "WATERMETER_MODBUS_TIMEOUT")
        if raw_timeout is not None:
            kwargs["modbus_timeout"] = _parse_optional_float(
                raw_timeout, "WATERMETER_MODBUS_TIMEOUT"
            )

        float_fields = [
            ("poll_interval", "watermeter", "poll_interval", "WATERMETER_POLL_INTERVAL"),
            ("max_backoff", "watermeter", "max_backoff", "WATERMETER_MAX_BACKOFF"),
            ("startup_delay", "watermeter", "startup_delay", "WATERMETER_STARTUP_DELAY"),
        ]
        for attr, section, option, env_key in float_fields:
            raw = get_raw(section, option, env_key)
            if raw is not None and raw.strip() != "":
                parsed_float = _parse_optional_float(raw, env_key)
                if parsed_float is not None:
                    kwargs[attr] = parsed_float

        bool_fields = [
            ("mqtt_tls", "mqtt", "tls", "WATERMETER_MQTT_TLS"),
            (
                "sync_pulse_per_unit",
                "watermeter",
                "sync_pulse_per_unit",
                "WATERMETER_SYNC_PULSE_PER_UNIT",
            ),
        ]
        for attr, section, option, env_key in bool_fields:
            raw = get_raw(section, option, env_key)
            if raw is not None and raw.strip() != "":
                kwargs[attr] = _parse_bool(raw, env_key)

        return cls(**kwargs)


class Watertype(Enum):
    COLD = 1
    WARM = 2


class Watermeter:
    """Read cold and warm water meter counters from an EEMConvert instrument.

    Args:
        convert (EEMConvert): Initialized EEM-Converter Modbus instrument.
        watertype (Watertype): Meter type (COLD or WARM).
        meterid (int): Counter channel on the converter (1 to 4).
        pulse_per_unit (int): Expected impulses per unit (default 100).
        sync_pulse_per_unit (bool): If True, read the device register on init
            and write only when it differs from ``pulse_per_unit``.
    """

    def __init__(
        self,
        convert: EEMConvert,
        watertype: Watertype,
        meterid: int,
        pulse_per_unit: int = 100,
        sync_pulse_per_unit: bool = True,
    ) -> None:
        self.convert = convert
        self.meterid = meterid
        self.watertype = watertype
        self.pulse_per_unit = pulse_per_unit
        if sync_pulse_per_unit:
            self.sync_pulse_register()

    def sync_pulse_register(self) -> bool:
        """Write pulse_per_unit only when the converter value differs.

        Returns True if a register write was performed, False otherwise.
        """
        current = self.convert.get_pulse_per_unit(self.meterid)
        if current != self.pulse_per_unit:
            logger.info(
                "Updating %s water meter (id=%d) pulse_per_unit from %d to %d",
                self.watertype.name,
                self.meterid,
                current,
                self.pulse_per_unit,
            )
            self.convert.set_pulse_per_unit(self.meterid, self.pulse_per_unit)
            return True
        logger.debug(
            "%s water meter (id=%d) pulse_per_unit already set to %d",
            self.watertype.name,
            self.meterid,
            current,
        )
        return False

    def read_total(self) -> float:
        """Read the scaled counter value without re-reading pulse_per_unit."""
        return self.convert.get_counter(self.meterid, pulse_per_unit=self.pulse_per_unit)

    def build_payload(self) -> Dict[str, Any]:
        """Build the MQTT JSON payload dictionary for the current reading."""
        timestamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")
        water = {"Total": self.read_total(), "Type": self.watertype.name}
        return {"Time": timestamp, "WATER": water}

    def to_json(self) -> str:
        """Serialize the current reading payload as JSON."""
        return json.dumps(self.build_payload())

    def __str__(self) -> str:
        return "Watermeter(type=%s, meterid=%d, pulse_per_unit=%d)" % (
            self.watertype.name,
            self.meterid,
            self.pulse_per_unit,
        )


def create_instrument(config: Config) -> EEMConvert:
    """Create an EEMConvert instrument from configuration."""
    return EEMConvert(
        config.serial_port,
        config.modbus_address,
        parity=config.modbus_parity,
        baudrate=config.modbus_baudrate,
        timeout=config.modbus_timeout,
    )


def create_mqtt_client(config: Config) -> Any:
    """Configure and return a paho-mqtt 1.x Client with callbacks and LWT."""
    client = mqtt.Client(client_id=config.mqtt_client_id)
    if config.mqtt_username is not None:
        client.username_pw_set(config.mqtt_username, config.mqtt_password)
    if config.mqtt_tls:
        client.tls_set(ca_certs=config.mqtt_ca_certs)
    if config.mqtt_status_topic:
        client.will_set(
            config.mqtt_status_topic, "offline", qos=config.mqtt_qos, retain=True
        )
    client.reconnect_delay_set(min_delay=1, max_delay=60)

    def on_connect(cli: Any, userdata: Any, flags: Any, rc: int) -> None:
        if rc == 0:
            logger.info("Connected to MQTT broker %s:%d", config.mqtt_host, config.mqtt_port)
            if config.mqtt_status_topic:
                cli.publish(
                    config.mqtt_status_topic, "online", qos=config.mqtt_qos, retain=True
                )
        else:
            logger.warning("MQTT connection refused with return code %s", rc)

    def on_disconnect(cli: Any, userdata: Any, rc: int) -> None:
        if rc != 0:
            logger.warning("Unexpected MQTT disconnect (rc=%s); will retry", rc)
        else:
            logger.info("Disconnected from MQTT broker")

    client.on_connect = on_connect
    client.on_disconnect = on_disconnect
    return client


def publish_reading(client: Any, topic: str, meter: Watermeter, qos: int = 1) -> bool:
    """Read one meter and publish its JSON payload to MQTT."""
    payload = meter.to_json()
    info = client.publish(topic, payload, qos=qos)
    if info.rc != mqtt.MQTT_ERR_SUCCESS:
        logger.warning(
            "MQTT publish failed for %s meter (rc=%s): %s",
            meter.watertype.name,
            info.rc,
            payload,
        )
        return False
    logger.debug("Published %s meter reading to %s: %s", meter.watertype.name, topic, payload)
    return True


def _close_instrument(instrument: Optional[EEMConvert]) -> None:
    if instrument is None:
        return
    try:
        instrument.close()
    except Exception:
        logger.exception("Error while closing serial instrument")


def run(
    config: Config,
    stop_event: Optional[threading.Event] = None,
    once: bool = False,
    dry_run: bool = False,
    instrument_factory: Optional[Callable[[Config], EEMConvert]] = None,
    mqtt_factory: Optional[Callable[[Config], Any]] = None,
) -> int:
    """Run the polling loop until stopped or one cycle finishes (if once=True)."""
    event = stop_event if stop_event is not None else threading.Event()
    make_instrument = instrument_factory if instrument_factory is not None else create_instrument
    make_mqtt = mqtt_factory if mqtt_factory is not None else create_mqtt_client

    client = None  # type: Any
    mqtt_connected = False
    instrument = None  # type: Optional[EEMConvert]
    meters = None  # type: Optional[Tuple[Watermeter, Watermeter]]
    consecutive_failures = 0
    exit_code = 0

    try:
        if not dry_run:
            client = make_mqtt(config)
            try:
                client.connect(config.mqtt_host, config.mqtt_port, keepalive=config.mqtt_keepalive)
                client.loop_start()
                mqtt_connected = True
            except Exception:
                logger.exception(
                    "Initial MQTT connect to %s:%d failed", config.mqtt_host, config.mqtt_port
                )
                if once:
                    return 1
                client = None

        if config.startup_delay > 0 and not event.is_set():
            logger.info("Waiting %.1fs startup delay", config.startup_delay)
            event.wait(config.startup_delay)

        while not event.is_set():
            try:
                if not dry_run and not mqtt_connected:
                    client = make_mqtt(config)
                    client.connect(
                        config.mqtt_host, config.mqtt_port, keepalive=config.mqtt_keepalive
                    )
                    client.loop_start()
                    mqtt_connected = True

                if instrument is None or meters is None:
                    logger.info(
                        "Opening Modbus device %s (slave=%d, parity=%s)",
                        config.serial_port,
                        config.modbus_address,
                        config.modbus_parity,
                    )
                    instrument = make_instrument(config)
                    warmwater = Watermeter(
                        instrument,
                        Watertype.WARM,
                        config.warm_meter_id,
                        pulse_per_unit=config.pulse_per_unit,
                        sync_pulse_per_unit=config.sync_pulse_per_unit,
                    )
                    coldwater = Watermeter(
                        instrument,
                        Watertype.COLD,
                        config.cold_meter_id,
                        pulse_per_unit=config.pulse_per_unit,
                        sync_pulse_per_unit=config.sync_pulse_per_unit,
                    )
                    meters = (warmwater, coldwater)

                if dry_run:
                    for meter in meters:
                        logger.info("Dry-run %s: %s", meter.watertype.name, meter.to_json())
                else:
                    for meter in meters:
                        publish_reading(client, config.mqtt_topic, meter, qos=config.mqtt_qos)

                consecutive_failures = 0
                if once:
                    break
                event.wait(config.poll_interval)
            except Exception:
                consecutive_failures += 1
                _close_instrument(instrument)
                instrument = None
                meters = None
                if once:
                    logger.exception("Poll cycle failed")
                    exit_code = 1
                    break
                delay = min(
                    config.poll_interval * (2 ** min(consecutive_failures - 1, 5)),
                    config.max_backoff,
                )
                logger.exception(
                    "Poll failure #%d; retrying in %.1fs", consecutive_failures, delay
                )
                event.wait(delay)
    finally:
        _close_instrument(instrument)
        if client is not None and mqtt_connected:
            try:
                if config.mqtt_status_topic:
                    client.publish(
                        config.mqtt_status_topic, "offline", qos=config.mqtt_qos, retain=True
                    )
            except Exception:
                logger.exception("Error publishing offline LWT status")
            try:
                client.loop_stop()
            except Exception:
                logger.exception("Error stopping MQTT network loop")
            try:
                client.disconnect()
            except Exception:
                logger.exception("Error disconnecting MQTT client")

    return exit_code


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(
        description="Read Honeywell EEM-Converter water meters and publish to MQTT."
    )
    parser.add_argument(
        "--config",
        default=None,
        help="Optional path to an INI configuration file.",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run a single poll cycle and exit.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Read meters and log JSON payloads without connecting to MQTT.",
    )
    parser.add_argument(
        "--log-level",
        default=None,
        help="Override logging level (DEBUG, INFO, WARNING, ERROR).",
    )
    return parser.parse_args(argv)


def _configure_logging(level_name: str) -> None:
    level = getattr(logging, level_name.upper(), None)
    if not isinstance(level, int):
        raise ValueError("Invalid log level: %r" % (level_name,))
    logging.basicConfig(
        level=level,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )


def main(argv: Optional[List[str]] = None) -> int:
    """CLI entry point with signal handling."""
    args = parse_args(argv)
    config = Config.load(config_path=args.config)
    log_level = args.log_level if args.log_level is not None else config.log_level
    _configure_logging(log_level)

    stop_event = threading.Event()

    def handle_signal(signum: int, frame: Any) -> None:
        logger.info("Received signal %d; shutting down", signum)
        stop_event.set()

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)

    logger.info("Starting watermeter daemon")
    code = run(config, stop_event=stop_event, once=args.once, dry_run=args.dry_run)
    logger.info("watermeter daemon stopped (exit_code=%d)", code)
    return code


if __name__ == "__main__":
    sys.exit(main())
