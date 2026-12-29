"""Lightweight stubs for minimalmodbus and paho-mqtt during unit tests."""

import sys
import types


class FakeSerial(object):
    def __init__(self):
        self.parity = "N"
        self.baudrate = 19200
        self.timeout = 0.05
        self.is_open = True
        self.closed = False

    def close(self):
        self.is_open = False
        self.closed = True


class FakeInstrument(object):
    def __init__(self, portname, slaveaddress):
        self.portname = portname
        self.slaveaddress = slaveaddress
        self.serial = FakeSerial()
        self.debug = False
        self.close_after_each_call = False
        self.registers = {}
        self.longs = {}
        self.strings = {}
        self.calls = []

    def read_register(self, registeraddress, number_of_decimals=0):
        self.calls.append(("read_register", registeraddress, number_of_decimals))
        value = self.registers.get(registeraddress, 0)
        if number_of_decimals:
            return value / float(10 ** number_of_decimals)
        return value

    def read_long(self, registeraddress):
        self.calls.append(("read_long", registeraddress))
        return self.longs.get(registeraddress, 0)

    def read_string(self, registeraddress, number_of_registers=16):
        self.calls.append(("read_string", registeraddress, number_of_registers))
        return self.strings.get(registeraddress, "")

    def write_register(self, registeraddress, value):
        self.calls.append(("write_register", registeraddress, value))
        self.registers[registeraddress] = value

    def write_long(self, registeraddress, value):
        self.calls.append(("write_long", registeraddress, value))
        self.longs[registeraddress] = value


class FakePublishInfo(object):
    def __init__(self, rc=0):
        self.rc = rc


class FakeMQTTClient(object):
    def __init__(self, client_id=""):
        self.client_id = client_id
        self.events = []
        self.published = []
        self.username = None
        self.password = None
        self.tls_args = None
        self.will = None
        self.reconnect_delay = None
        self.on_connect = None
        self.on_disconnect = None
        self.publish_rc = 0
        self.connected = False

    def username_pw_set(self, username, password=None):
        self.username = username
        self.password = password
        self.events.append(("username_pw_set", username))

    def tls_set(self, ca_certs=None):
        self.tls_args = {"ca_certs": ca_certs}
        self.events.append(("tls_set", ca_certs))

    def will_set(self, topic, payload=None, qos=0, retain=False):
        self.will = (topic, payload, qos, retain)
        self.events.append(("will_set", topic, payload, qos, retain))

    def reconnect_delay_set(self, min_delay=1, max_delay=120):
        self.reconnect_delay = (min_delay, max_delay)

    def connect(self, host, port=1883, keepalive=60):
        self.connected = True
        self.events.append(("connect", host, port, keepalive))
        if self.on_connect is not None:
            self.on_connect(self, None, {}, 0)
        return 0

    def loop_start(self):
        self.events.append(("loop_start",))

    def loop_stop(self):
        self.events.append(("loop_stop",))

    def disconnect(self):
        self.connected = False
        self.events.append(("disconnect",))
        if self.on_disconnect is not None:
            self.on_disconnect(self, None, 0)

    def publish(self, topic, payload=None, qos=0, retain=False):
        self.events.append(("publish", topic, qos, retain))
        self.published.append((topic, payload, qos, retain))
        return FakePublishInfo(rc=self.publish_rc)


def install_stubs():
    """Install stub modules for minimalmodbus and paho.mqtt.client if missing."""
    if "minimalmodbus" not in sys.modules:
        mm = types.ModuleType("minimalmodbus")
        mm.Instrument = FakeInstrument
        sys.modules["minimalmodbus"] = mm

    if "paho.mqtt.client" not in sys.modules:
        paho_mod = sys.modules.get("paho") or types.ModuleType("paho")
        mqtt_mod = sys.modules.get("paho.mqtt") or types.ModuleType("paho.mqtt")
        client_mod = types.ModuleType("paho.mqtt.client")
        client_mod.Client = FakeMQTTClient
        client_mod.MQTT_ERR_SUCCESS = 0
        client_mod.MQTT_ERR_NO_CONN = 4
        mqtt_mod.client = client_mod
        paho_mod.mqtt = mqtt_mod
        sys.modules["paho"] = paho_mod
        sys.modules["paho.mqtt"] = mqtt_mod
        sys.modules["paho.mqtt.client"] = client_mod
