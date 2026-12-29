# Code Audit & Improvement Plan — `watermeter`

**Source audited:** Local copy of `/home/pi/watermeter` from the target Raspberry Pi host (all 6 original application files)  
**Audit date:** 2026-12-29  
**Live environment observed:** Raspbian GNU/Linux 9 (stretch), Python `3.5.3`, deployed as non-root `systemd` service `watermeter.service` (`pi`/`dialout`)

---

## Remediation Status (2026-12-29)

**Phases 1 & 2 have been implemented locally and deployed to the target host** while maintaining strict **Python 3.5.3 compatibility** and existing MQTT JSON/topic wire compatibility. A pre-deployment backup archive was saved on the host.

| ID | Finding | Status | Notes / Files |
| :--- | :--- | :--- | :--- |
| R-1 | EOL OS & Python `3.5.3` | **Pending (Phase 3)** | Host upgrade required; `tests/test_py35_compat.py` guards 3.5 compatibility until upgrade. |
| R-2 | Missing deps in `requirements.txt` & bypassed `venv/` | **Implemented locally** | Updated [requirements.txt](requirements.txt) & [requirements-frozen.txt](requirements-frozen.txt); pin `paho-mqtt>=1.5.1,<2.0`. |
| R-3 | Fragile `revenv.sh` | **Implemented locally** | Hardened [revenv.sh](revenv.sh) (`set -euo pipefail`, guarded `deactivate`, `cd`, strips `pkg-resources==`). |
| C-1 | Unguarded polling loop & no shutdown | **Implemented locally** | Try/except + exponential backoff + serial reopen + `SIGINT`/`SIGTERM` cleanup in [src/watermeter.py](src/watermeter.py). |
| C-2 | Unconditional register write on startup | **Implemented locally** | Reads `pulse_per_unit` first and writes only on mismatch (or skips if disabled) in [src/watermeter.py](src/watermeter.py). |
| C-3 | Delayed `loop_start()` & missing MQTT callbacks | **Implemented locally** | Immediate `loop_start()`, `on_connect`/`on_disconnect`, `rc` check, QoS, LWT in [src/watermeter.py](src/watermeter.py). |
| C-4 | Broken `watermeter` wrapper | **Implemented locally** | Rewritten as read-only diagnostic CLI in [watermeter](watermeter). |
| C-5 | Side-effecting `__str__` & double serial read | **Implemented locally** | Pure `__str__`, explicit `read_total()`/`build_payload()`/`to_json()`, optional `pulse_per_unit` arg in [src/eemconvert.py](src/eemconvert.py). |
| C-6 | Silent zero-masking & missing bounds checks | **Implemented locally** | Logs warning on `pulse==0`; validates counter/parity/uint16/uint32; exposes `baudrate`/`timeout`/`close_after_each_call` in [src/eemconvert.py](src/eemconvert.py). |
| C-7 | Wrong return annotations & `datetime.utcnow()` | **Implemented locally** | Fixed `-> float` annotations; switched to `datetime.now(timezone.utc).strftime(...)`. |
| S-1 | Running as `root` without `systemd` | **Deployed** | Running via [deploy/watermeter.service](deploy/watermeter.service) (`pi`/`dialout`, hardened `systemd` unit, `--config /home/pi/watermeter/watermeter.ini`). |
| S-2 | Unencrypted/unauthenticated MQTT | **Implemented locally** | Added optional username/password & TLS config; removed hardcoded broker IP from source. |
| S-3 | Hardcoded config & non-standard topic | **Partial** | Config externalized via INI + `WATERMETER_*` env ([deploy/watermeter.env.example](deploy/watermeter.env.example)). Legacy default topic retained for compatibility. |
| S-4 | Bare `print()` logging | **Implemented locally** | Structured `logging` with timestamps and levels (`--log-level` / `WATERMETER_LOG_LEVEL`). |
| Q-1 | Non-package sibling import | **Implemented locally** | Added [src/__init__.py](src/__init__.py) and dual relative/sibling import supporting both `-m src.watermeter` and direct execution. |
| Q-2 | Broken/typoed shebangs | **Implemented locally** | Fixed to `#!/usr/bin/env python3` in [src/watermeter.py](src/watermeter.py) and [watermeter](watermeter). |
| Q-3 | Inaccurate docstrings & dead code | **Implemented locally** | Cleaned docstrings, removed dead f-string literal and bare `return`s, switched to `super().__init__`. |
| Q-4 | Stale artifacts on the target host | **Deployed** | Removed `*~`, stale `.pyc`, `__pycache__/`, and 0-byte `.log` files during deployment (saved in a pre-deployment backup archive). |
| Q-5 | Missing `.gitignore`, tests, packaging | **Partial** | Added [.gitignore](.gitignore) and `unittest` suite in `tests/`. `pyproject.toml`, `ruff`, and `mypy` remain for Phase 3. |

---

## 1. Executive Summary

`watermeter` is a small (~180 lines in the original two Python modules) and readable utility that polls a Honeywell EEM-Converter over Modbus RTU and publishes warm/cold water totals over MQTT. Core functionality was running on the target Raspberry Pi host prior to modernization.

The initial audit identified **19 findings** across operational, reliability, dependency, and lifecycle risks:

| Severity | Count | Key Themes |
| :--- | :---: | :--- |
| **Critical** | 2 | EOL OS/Python runtime; unguarded infinite polling loop (no recovery/restart) |
| **High** | 6 | Incomplete `requirements.txt` & bypassed `venv/`; running as `root` without `systemd`; broken `watermeter` wrapper; unencrypted/unauthenticated MQTT; delayed `loop_start()`; writing `pulse_per_unit` to device on every startup |
| **Medium** | 7 | Side-effecting `__str__`; wrong type annotations; silent `pulse == 0` masking & missing bounds checks; hardcoded config & non-standard MQTT topic; bare `print()` logging; broken `revenv.sh`; non-package sibling import |
| **Low** | 4 | Stale/backup files on the target host; typoed shebang; inaccurate/typoed docstrings & dead code; no tests/packaging/linting/`.gitignore` |

---

## 2. Detailed Findings (Original Baseline)

### 2.1 Runtime & Dependency Obsolescence

#### [CRITICAL] R-1: End-of-Life OS and Python Runtime
- **Where:** target Raspberry Pi host environment
- **Observation:** The host runs **Raspbian GNU/Linux 9 (stretch)** (standard EOL June 2020, LTS EOL June 2022) and **Python 3.5.3** (EOL September 2020).
- **Risk:** No security patches for the OS, OpenSSL, or Python interpreter; modern package wheels (`paho-mqtt`, `minimalmodbus`, `pyserial`, `pytest`, `ruff`) no longer support Python 3.5; `pip` cannot reliably negotiate modern PyPI TLS/metadata.
- **Recommendation:** Migrate deployment to Raspberry Pi OS (Bookworm/Trixie) with **Python 3.11+**. Because this app is tiny and has only 3 runtime dependencies, migration effort is low.

#### [HIGH] R-2: Missing Dependencies in `requirements.txt` & Bypassed `venv/`
- **Where:** [requirements.txt](requirements.txt), [requirements-frozen.txt](requirements-frozen.txt), [src/eemconvert.py](src/eemconvert.py), target host live process
- **Observation:** Originally `requirements.txt` only declared `paho-mqtt`. `minimalmodbus` (`1.0.2`) and `pyserial` (`3.5`) were omitted from both manifests and absent from `/home/pi/watermeter/venv/lib/python3.5/site-packages`. The live process ran system `python3`, where `minimalmodbus 1.0.2` and `pyserial 3.5` happened to be installed globally.
- **Status:** **Implemented locally.** Both manifests now list all three dependencies with `paho-mqtt>=1.5.1,<2.0`, and `pkg-resources==0.0.0` was removed.

#### [MEDIUM] R-3: Fragile `revenv.sh` Script
- **Where:** [revenv.sh](revenv.sh)
- **Observation:** Originally lacked `set -euo pipefail`, called `deactivate` unconditionally, deleted `venv` relative to caller CWD, ran `pip install --upgrade pip`, and wrote `pkg-resources==0.0.0` into `requirements-frozen.txt`.
- **Status:** **Implemented locally.**

---

### 2.2 Correctness, Edge Cases & Reliability

#### [CRITICAL] C-1: Unguarded Infinite Polling Loop & No Graceful Shutdown
- **Where:** [src/watermeter.py](src/watermeter.py)
- **Observation:** Originally neither startup connections nor the `while True:` loop had `try/except`, signal handling, MQTT shutdown, or serial port cleanup.
- **Status:** **Implemented locally.** Loop catches transient errors, closes/resets the instrument, retries with exponential backoff, and handles `SIGINT`/`SIGTERM` cleanly.

#### [HIGH] C-2: Unconditional Hardware Register Write on Startup
- **Where:** [src/watermeter.py](src/watermeter.py)
- **Observation:** Originally `Watermeter.__init__` called `set_pulse_per_unit()` unconditionally on every startup.
- **Status:** **Implemented locally.** Reads the register first and writes only if different; can be disabled via `WATERMETER_SYNC_PULSE_PER_UNIT=false`.

#### [HIGH] C-3: Delayed `client.loop_start()` and Missing MQTT Error/Connection Handling
- **Where:** [src/watermeter.py](src/watermeter.py)
- **Observation:** Originally called `time.sleep(30)` between `connect()` and `loop_start()`, with no callbacks, publish `rc` check, QoS, or LWT.
- **Status:** **Implemented locally.** `loop_start()` now runs immediately after `connect()`, with callbacks, `rc` checking, QoS `1`, and optional LWT status topic.

#### [HIGH] C-4: Broken Root Wrapper Script (`watermeter`)
- **Where:** [watermeter](watermeter)
- **Observation:** Originally had shebang `#! /usr/bin/env python 3`, stale import `from src.eemconverter import EEMConverter`, leftover template comment, and narrow `IOError` catch.
- **Status:** **Implemented locally.** Rewritten as a read-only diagnostic CLI using `argparse` and `EEMConvert`.

#### [MEDIUM] C-5: Side-Effecting `__str__` & Double Serial Read per Poll
- **Where:** [src/watermeter.py](src/watermeter.py), [src/eemconvert.py](src/eemconvert.py)
- **Observation:** Originally `Watermeter.__str__()` triggered two blocking Modbus transactions per meter (`read_long` + `read_register`).
- **Status:** **Implemented locally.** `__str__()` is pure; polling uses `read_total()` / `build_payload()` / `to_json()` and passes cached `pulse_per_unit`.

#### [MEDIUM] C-6: Silent Zero-Masking and Missing Input Validation in `EEMConvert`
- **Where:** [src/eemconvert.py](src/eemconvert.py)
- **Observation:** Originally silently turned `pulse == 0` into `1`, lacked bounds/parity validation, and did not expose `baudrate`/`timeout`/`close_after_each_call`.
- **Status:** **Implemented locally.** Note: `read_long()` endianness/signedness should still be verified against the Honeywell EEM-Converter manual during Phase 3.

#### [MEDIUM] C-7: Incorrect Return Type Annotations & Deprecated Timestamp API
- **Where:** [src/eemconvert.py](src/eemconvert.py), [src/watermeter.py](src/watermeter.py)
- **Observation:** Originally annotated `get_firmware()`/`get_hardware()` as `-> str`, `get_counter()` as `-> int`, and used `datetime.utcnow()`.
- **Status:** **Implemented locally.** Annotations corrected to `-> float`; timestamp uses `datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")` (retaining exact wire format).

---

### 2.3 Security & Operations

#### [HIGH] S-1: Running as `root` with No Managed Service Unit
- **Where:** target host runtime (legacy root process, `PPID 1`), file ownership (`venv/`, `__pycache__/` owned by `root:root`)
- **Recommendation:** Deploy [deploy/watermeter.service](deploy/watermeter.service) as non-root `pi` in the `dialout` group with a persistent `/dev/serial/by-id/...` symlink and fix ownership of `venv/` and `__pycache__/` on the target host.
- **Status:** **Deployed.** Running via [deploy/watermeter.service](deploy/watermeter.service) as user `pi` / group `dialout` with ownership fixed and a pre-deployment backup archive saved on the host.

#### [HIGH] S-2: Unencrypted, Unauthenticated MQTT Connection
- **Where:** [src/watermeter.py](src/watermeter.py)
- **Observation:** Originally hardcoded broker IP (`src/watermeter.py:11`), plaintext port `1883`, no username/password, and no TLS.
- **Status:** **Implemented locally.** Hardcoded IP removed; optional auth and TLS settings added via environment/INI config.

#### [MEDIUM] S-3: Hardcoded Configuration & Non-Standard MQTT Topic
- **Where:** [src/watermeter.py](src/watermeter.py)
- **Observation:** All settings were hardcoded and the topic `"/places/our place/groundfloor/water"` contains a leading slash and space.
- **Status:** **Partial.** All settings externalized via `Config.load()`; legacy default topic retained for compatibility until downstream consumers are updated.

#### [MEDIUM] S-4: No Structured Logging or Log Rotation
- **Where:** [src/watermeter.py](src/watermeter.py), `watermeter.log` (`0` bytes)
- **Status:** **Implemented locally.** Uses stdlib `logging` with timestamps and levels; `systemd` unit runs `python3 -u` so `journald` captures and rotates logs.

---

### 2.4 Code Quality, Maintainability & Packaging

#### [MEDIUM] Q-1: Non-Package Sibling Import & Flat Layout
- **Where:** [src/watermeter.py](src/watermeter.py)
- **Status:** **Implemented locally.** Added [src/__init__.py](src/__init__.py) and dual relative/sibling import (including `SystemError` catch for Python 3.5).

#### [LOW] Q-2: Broken/Typoed Shebangs
- **Where:** [src/watermeter.py](src/watermeter.py), [watermeter](watermeter)
- **Status:** **Implemented locally.** Both fixed to `#!/usr/bin/env python3`.

#### [LOW] Q-3: Inaccurate / Typoed Docstrings & Dead Code
- **Where:** [src/watermeter.py](src/watermeter.py), [src/eemconvert.py](src/eemconvert.py)
- **Status:** **Implemented locally.**

#### [LOW] Q-4: Stale Artifacts Left on the Target Host
- **Where:** `/home/pi/watermeter/` (`EEMConverter.py~`, `watermeter~`, `src/__pycache__/eemconverter.cpython-35.pyc`, 0-byte `watermeter.log` files)
- **Status:** **Resolved during deployment.** Removed from `/home/pi/watermeter/` after creating a pre-deployment backup archive.

#### [LOW] Q-5: Missing `.gitignore`, Packaging, Linting & Tests
- **Where:** Repository root
- **Status:** **Partial.** [.gitignore](.gitignore) and stdlib `unittest` suite (`tests/`) added. `pyproject.toml`, `ruff`, and `mypy` remain for Phase 3.

---

## 3. Verification & Test Coverage

Unit tests live in `tests/` and run on Python 3.5–3.12+ using only the standard library:
- [tests/test_eemconvert.py](tests/test_eemconvert.py): validation helpers, parity option, register addressing for counters `1..4`, single-read optimization, `pulse==0` warning, bounds validation, float return types, and context manager / `close()`.
- [tests/test_watermeter.py](tests/test_watermeter.py): guarded startup write, pure `__str__`, payload schema & single-read optimization, INI/env config precedence, MQTT auth/TLS/LWT setup, `loop_start()` ordering, non-zero publish `rc` warning, `dry_run`, transient serial error recovery with backoff and reconnect, and clean shutdown.
- [tests/test_py35_compat.py](tests/test_py35_compat.py): AST guard preventing f-strings, PEP 526 annotations, walrus operator, `match`/`case`, posonly args, and `from __future__ import annotations`.

---

## 4. Remaining Work (Deployment & Phase 3)

### Deploy Phases 1 & 2 to the Target Host (Completed 2026-12-29)
1. Backed up original `/home/pi/watermeter` (excluding `venv/`) to a pre-deployment backup archive on the host.
2. Fixed ownership (`pi:pi`), added `pi` to `dialout`, deployed updated files, rebuilt `venv/` with `--system-site-packages`, and verified all 27 unit tests on Python `3.5.3`.
3. Created `/home/pi/watermeter/watermeter.ini` (gitignored, mode `640`) matching all original runtime settings exactly.
4. Stopped the legacy root process, ran a `--once --dry-run` hardware smoke test as `pi:dialout`, installed/enabled `watermeter.service`, and removed stale backup/bytecode/log files.

### Phase 3 — Medium-Term Modernization
1. Upgrade host OS off Raspbian Stretch (EOL) to current Raspberry Pi OS with **Python 3.11+**.
2. Adopt `pyproject.toml` packaging with a `src/watermeter/` layout and console script entry points; remove the Python 3.5 compat guard once upgraded.
3. Upgrade to `paho-mqtt>=2.0` (`CallbackAPIVersion.VERSION2`) and current `minimalmodbus`, confirming `read_long()` endianness/signedness against the Honeywell EEM-Converter manual.
4. Add `ruff` and `mypy` checks (and optionally migrate to cleaner MQTT topics without leading slash or spaces once downstream consumers are updated).
