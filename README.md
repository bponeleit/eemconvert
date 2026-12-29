# watermeter

A lightweight Python application using [Minimalmodbus](https://minimalmodbus.readthedocs.io/) for reading cold and warm water meter counters from a **Honeywell EEM-Convert (`PCD7H104D`)** S0 pulse counter over RS-485/Modbus RTU and publishing readings as JSON messages to an MQTT broker.

Hardened from the legacy `/home/pi/watermeter` deployment while remaining **Python 3.5.3 compatible** so it can run directly on Raspbian Stretch hosts.

## Architecture & Data Flow

```text
Honeywell EEM-Converter (/dev/ttyUSB0, Modbus RTU slave 1, parity 'E')
          │
          ▼  minimalmodbus (pyserial)
   src/eemconvert.py  (EEMConvert)
          │
          ▼  get_counter(pulse_per_unit=...) / conditional set_pulse_per_unit()
   src/watermeter.py  (Config, Watermeter, Watertype, run, main)
          │
          ▼  paho-mqtt 1.x (QoS 1, optional auth/TLS & LWT)
     MQTT Broker  →  topic: /places/our place/groundfloor/water
```

1. `main()` in [src/watermeter.py](src/watermeter.py) loads configuration from defaults, an optional INI file (`--config`), and `WATERMETER_*` environment variables.
2. It connects to the MQTT broker with `on_connect`/`on_disconnect` callbacks, optional authentication/TLS, and optional Last Will (`online`/`offline`), starting `client.loop_start()` immediately after `connect()`.
3. It opens `EEMConvert` on the configured serial port and checks `pulse_per_unit` for both meters (`WARM` and `COLD`), writing to the converter register only when the device value differs (unless `sync_pulse_per_unit=false`).
4. Every `poll_interval` seconds it reads both counters (passing `pulse_per_unit` directly to avoid a redundant Modbus read) and publishes JSON payloads preserving the original schema:

```json
{"Time": "2026-12-29 20:00:00.123456", "WATER": {"Total": 123.45, "Type": "WARM"}}
```

5. Any transient Modbus/serial/publish failure is logged, closes and resets the serial connection, and retries with exponential backoff up to `max_backoff`. `SIGINT`/`SIGTERM` trigger a clean shutdown.

## Project Structure

```text
.
├── src/
│   ├── __init__.py            # Package marker
│   ├── eemconvert.py          # Hardened Honeywell EEM-Converter Modbus RTU driver
│   └── watermeter.py          # Hardened polling daemon & MQTT publisher
├── deploy/
│   ├── watermeter.service     # Hardened systemd unit template (non-root, dialout)
│   └── watermeter.env.example # Example environment configuration
├── tests/
│   ├── __init__.py
│   ├── stubs.py               # Lightweight stubs for minimalmodbus & paho-mqtt
│   ├── test_eemconvert.py     # Unit tests for EEMConvert driver & validation
│   ├── test_watermeter.py     # Unit tests for Config, Watermeter, MQTT, and retry loop
│   └── test_py35_compat.py    # AST guard ensuring Python 3.5 syntax compatibility
├── watermeter                 # Read-only diagnostic CLI for EEM-Converter
├── revenv.sh                  # Safe virtualenv rebuild script
├── requirements.txt           # Direct runtime dependencies (paho-mqtt<2.0, minimalmodbus, pyserial)
├── requirements-frozen.txt    # Known-good pinned versions observed on the target host
├── .gitignore                 # Ignores venv, caches, logs, backups, env files
├── README.md                  # This file
└── AUDIT.md                   # Code audit, remediation status, and roadmap
```

## Prerequisites & Dependencies

- **Python:** `3.5.3` or newer (tested locally on Python `3.12.3` with an AST compatibility guard for Python `3.5`).
- **Runtime packages** ([requirements.txt](requirements.txt)):
  - `paho-mqtt>=1.5.1,<2.0` (uses the v1 `mqtt.Client(client_id=...)` API)
  - `minimalmodbus>=1.0.2,<3.0`
  - `pyserial>=3.5`
- **Hardware:** USB-to-RS485 adapter connected to a Honeywell EEM-Converter.

### Observed Legacy Target Environment

- **OS:** Raspbian GNU/Linux 9 (stretch) — EOL
- **Python:** `3.5.3` — EOL
- **Pre-existing global packages on the target host:** `minimalmodbus 1.0.2`, `paho-mqtt 1.5.1`, `pyserial 3.5`

## Setup & Installation

Rebuild the virtual environment with the hardened [revenv.sh](revenv.sh) script:

```bash
./revenv.sh
source venv/bin/activate
```

Or install manually:

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

Copy [deploy/watermeter.env.example](deploy/watermeter.env.example) to `watermeter.env` (gitignored) and set `WATERMETER_MQTT_HOST` (e.g. `<mqtt-broker-ip>`) and any optional settings.

## Configuration & Usage

Settings are resolved in order: **defaults → optional INI file (`--config`) → environment variables (`WATERMETER_*`)**.

| Env Variable | INI Section / Key | Default | Description |
| :--- | :--- | :--- | :--- |
| `WATERMETER_MQTT_HOST` | `[mqtt] host` | `"localhost"` | MQTT broker hostname or IP |
| `WATERMETER_MQTT_PORT` | `[mqtt] port` | `1883` | MQTT broker port |
| `WATERMETER_MQTT_CLIENT_ID` | `[mqtt] client_id` | `"Watermeter_Groundfloor"` | MQTT client ID |
| `WATERMETER_MQTT_USERNAME` | `[mqtt] username` | unset | Optional MQTT username |
| `WATERMETER_MQTT_PASSWORD` | `[mqtt] password` | unset | Optional MQTT password |
| `WATERMETER_MQTT_TLS` | `[mqtt] tls` | `false` | Enable TLS (`client.tls_set()`) |
| `WATERMETER_MQTT_CA_CERTS` | `[mqtt] ca_certs` | unset | Optional CA certificate bundle path |
| `WATERMETER_MQTT_TOPIC` | `[mqtt] topic` | `"/places/our place/groundfloor/water"` | Publish topic (legacy default preserved) |
| `WATERMETER_MQTT_STATUS_TOPIC` | `[mqtt] status_topic` | unset | Optional LWT `"online"`/`"offline"` topic |
| `WATERMETER_MQTT_QOS` | `[mqtt] qos` | `1` | MQTT QoS level |
| `WATERMETER_MQTT_KEEPALIVE` | `[mqtt] keepalive` | `60` | MQTT keepalive (seconds) |
| `WATERMETER_SERIAL_PORT` | `[modbus] serial_port` | `"/dev/ttyUSB0"` | Serial device (prefer `/dev/serial/by-id/...`) |
| `WATERMETER_MODBUS_ADDRESS` | `[modbus] address` | `1` | Modbus slave address (`1..247`) |
| `WATERMETER_MODBUS_PARITY` | `[modbus] parity` | `"E"` | Serial parity (`N`/`E`/`O`/`M`/`S`) |
| `WATERMETER_MODBUS_BAUDRATE` | `[modbus] baudrate` | unset | Optional baudrate override |
| `WATERMETER_MODBUS_TIMEOUT` | `[modbus] timeout` | unset | Optional serial timeout override (seconds) |
| `WATERMETER_WARM_METER_ID` | `[watermeter] warm_meter_id` | `1` | Converter channel for warm water (`1..4`) |
| `WATERMETER_COLD_METER_ID` | `[watermeter] cold_meter_id` | `2` | Converter channel for cold water (`1..4`) |
| `WATERMETER_PULSE_PER_UNIT` | `[watermeter] pulse_per_unit` | `100` | Impulses per unit |
| `WATERMETER_SYNC_PULSE_PER_UNIT` | `[watermeter] sync_pulse_per_unit` | `true` | Read & write `pulse_per_unit` only if different |
| `WATERMETER_POLL_INTERVAL` | `[watermeter] poll_interval` | `30.0` | Seconds between polls |
| `WATERMETER_MAX_BACKOFF` | `[watermeter] max_backoff` | `300.0` | Maximum retry backoff (seconds) |
| `WATERMETER_STARTUP_DELAY` | `[watermeter] startup_delay` | `0.0` | Optional delay before first poll (seconds) |
| `WATERMETER_LOG_LEVEL` | `[logging] level` | `"INFO"` | Logging level (`DEBUG`/`INFO`/`WARNING`/`ERROR`) |

### Running the Daemon

```bash
# Using environment variables
WATERMETER_MQTT_HOST=<mqtt-broker-ip> python3 -m src.watermeter

# Single dry-run poll (reads meters, logs JSON, skips MQTT)
python3 -m src.watermeter --once --dry-run --log-level DEBUG

# With an INI config file
python3 -m src.watermeter --config /path/to/watermeter.ini
```

Direct script invocation (`python3 src/watermeter.py`) is also supported.

### Read-Only Diagnostic CLI

The [watermeter](watermeter) script inspects converter metadata and one counter channel without modifying device registers:

```bash
./watermeter --port /dev/ttyUSB0 --address 1 --parity E --counter 1
```

## Deployment on Raspberry Pi (systemd)

Templates are provided in [deploy/watermeter.service](deploy/watermeter.service), [deploy/watermeter.ini.example](deploy/watermeter.ini.example), and [deploy/watermeter.env.example](deploy/watermeter.env.example) to replace the legacy root-run process:

```bash
# On the target host, after deploying the updated files and rebuilding venv as user pi:
cp deploy/watermeter.ini.example watermeter.ini
# Edit watermeter.ini with your broker IP (replace <mqtt-broker-ip>) and serial device
sudo cp deploy/watermeter.service /etc/systemd/system/watermeter.service
sudo systemctl daemon-reload
sudo systemctl enable --now watermeter
sudo journalctl -u watermeter -f
```

`watermeter.service` runs `/home/pi/watermeter/venv/bin/python3 -u -m src.watermeter --config /home/pi/watermeter/watermeter.ini` as user `pi` / group `dialout`, with optional environment overrides loaded from `watermeter.env`.

## Running Tests

The test suite uses only the Python standard library (`unittest`) and stubbed Modbus/MQTT layers:

```bash
python3 -m unittest discover -s tests -v
```

### `EEMConvert` Modbus Register Map

Implemented in [src/eemconvert.py](src/eemconvert.py) for counter indices `1..4`:

| Method | Register(s) | Access | Description |
| :--- | :--- | :--- | :--- |
| `get_firmware()` | `0` (1 decimal) | Read | Firmware version (`float`) |
| `get_num_registers()` | `1` | Read | Number of supported registers |
| `get_baudrate()` | `3` (long) | Read | Baudrate (bps) |
| `get_type()` | `6` (length 5) | Read | Device type string |
| `get_hardware()` | `14` (1 decimal) | Read | Hardware version (`float`) |
| `get_serialnumber()` | `15` (long) | Read | Unique 32-bit serial number |
| `is_successful()` | `21` | Read | `True` when register `21 == 0` |
| `get_timeout()` | `22` | Read | Timeout value (ms) |
| `get_slaveaddress()` | `23` | Read | Modbus slave address |
| `get_counter(n, pulse_per_unit=None)` / `set_counter(n, val)` | `27 + (n - 1) * 2` (long) | Read/Write | Counter value (reads divide by `pulse_per_unit`) |
| `get_pulse_per_unit(n)` / `set_pulse_per_unit(n, val)` | `34 + n` | Read/Write | Impulses per unit |
| `get_id(n)` / `set_id(n, val)` | `38 + n` | Read/Write | User-defined counter ID |

See [AUDIT.md](AUDIT.md) for full audit findings, remediation status, and Phase 3 modernization plans.
