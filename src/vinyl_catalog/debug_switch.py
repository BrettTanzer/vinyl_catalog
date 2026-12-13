"""Optional, instance-specific Home Assistant MQTT debug switch."""

import json
import logging
import re
import threading
from urllib.error import URLError
from urllib.request import Request, urlopen

import paho.mqtt.client as mqtt


log = logging.getLogger("uvicorn.error")
diagnostics = logging.getLogger("uvicorn.error.catalog_debug")


def set_debug(enabled: bool) -> None:
    diagnostics.setLevel(logging.DEBUG if enabled else logging.INFO)


class CatalogDebugSwitch:
    def __init__(self, token: str, enabled: bool = False):
        self._token = token
        self._enabled = enabled
        self._stop = threading.Event()
        self._client = None
        self._thread = None
        self._availability = None
        set_debug(enabled)

    def start(self) -> None:
        self._thread = threading.Thread(target=self._connect, daemon=True)
        self._thread.start()

    def _supervisor_data(self, path: str) -> dict:
        request = Request(
            f"http://supervisor{path}",
            headers={"Authorization": f"Bearer {self._token}"},
        )
        with urlopen(request, timeout=5) as response:
            result = json.load(response)
        if not isinstance(result, dict) or not isinstance(result.get("data"), dict):
            raise ValueError("Invalid Supervisor response")
        return result["data"]

    def _connect(self) -> None:
        last_error = None
        while not self._stop.is_set():
            try:
                info = self._supervisor_data("/addons/self/info")
                service = self._supervisor_data("/services/mqtt")
                slug = info.get("slug")
                host = service.get("host")
                port = service.get("port")
                if (
                    not isinstance(slug, str)
                    or not re.fullmatch(r"[a-z0-9_]+", slug)
                    or not isinstance(host, str)
                    or not host
                    or type(port) is not int
                    or not 1 <= port <= 65535
                ):
                    raise ValueError("Invalid Supervisor MQTT service")
                if self._stop.is_set():
                    return
                self._start_client(slug, info.get("name"), service)
                if last_error is not None:
                    log.info("Catalog debug switch MQTT service recovered")
                return
            except (URLError, OSError, ValueError, TypeError) as error:
                if type(error) is not last_error:
                    log.warning(
                        "Catalog debug switch unavailable (%s); retrying",
                        type(error).__name__,
                    )
                last_error = type(error)
                self._stop.wait(30)

    def _start_client(self, slug: str, name: object, service: dict) -> None:
        prefix = f"home/vinyl_catalog/{slug}/debug"
        command = f"{prefix}/command"
        state = f"{prefix}/state"
        availability = f"{prefix}/availability"
        self._availability = availability
        protocol = service.get("protocol", "3.1.1")
        if protocol not in ("3.1", "3.1.1"):
            raise ValueError("Unsupported MQTT protocol")
        client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=f"vinyl_catalog_debug_{slug}",
            protocol=mqtt.MQTTv31 if protocol == "3.1" else mqtt.MQTTv311,
        )
        if service.get("username"):
            client.username_pw_set(service["username"], service.get("password"))
        if service.get("ssl"):
            client.tls_set()
        client.will_set(availability, "offline", retain=True)

        def publish(topic: str, value: str) -> None:
            result = client.publish(topic, value, retain=True)
            if result.rc != mqtt.MQTT_ERR_SUCCESS:
                log.warning("Catalog debug switch publish failed (result %s)", result.rc)

        def on_connect(client, userdata, flags, reason, properties):
            if reason.value != 0:
                log.warning("Catalog debug switch MQTT connection rejected (%s)", reason.value)
                return
            result, _ = client.subscribe(command)
            if result != mqtt.MQTT_ERR_SUCCESS:
                log.warning("Catalog debug switch subscription failed (result %s)", result)
            discovery = {
                "name": "Debug Diagnostics",
                "unique_id": f"vinyl_catalog_{slug}_debug_diagnostics",
                "command_topic": command,
                "state_topic": state,
                "availability_topic": availability,
                "retain": True,
                "icon": "mdi:bug",
                "device": {
                    "identifiers": [f"vinyl_catalog_{slug}"],
                    "name": name if isinstance(name, str) else f"Vinyl Catalog {slug}",
                },
            }
            publish(f"homeassistant/switch/vinyl_catalog_{slug}/debug/config", json.dumps(discovery))
            publish(state, "ON" if self._enabled else "OFF")
            publish(availability, "offline")

        def on_subscribe(client, userdata, mid, reasons, properties):
            if not reasons or any(reason.is_failure for reason in reasons):
                log.warning("Catalog debug switch subscription was rejected")
                publish(availability, "offline")
            else:
                publish(availability, "online")

        def on_message(client, userdata, message):
            if message.topic != command:
                return
            if message.payload not in (b"ON", b"OFF"):
                log.warning("Invalid Catalog debug switch command")
                return
            self._enabled = message.payload == b"ON"
            set_debug(self._enabled)
            log.info("Catalog debug diagnostics %s", "enabled" if self._enabled else "disabled")
            publish(state, "ON" if self._enabled else "OFF")

        def on_disconnect(client, userdata, flags, reason, properties):
            if reason.value != 0:
                log.warning("Catalog debug switch MQTT disconnected (%s); reconnecting", reason.value)

        client.on_connect = on_connect
        client.on_subscribe = on_subscribe
        client.on_message = on_message
        client.on_disconnect = on_disconnect
        client.reconnect_delay_set(min_delay=1, max_delay=30)
        client.connect_async(service["host"], service["port"], keepalive=60)
        self._client = client
        client.loop_start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=6)
        if self._client is not None:
            result = self._client.publish(self._availability, "offline", retain=True)
            if result.rc == mqtt.MQTT_ERR_SUCCESS:
                result.wait_for_publish(timeout=2)
            if result.rc != mqtt.MQTT_ERR_SUCCESS or not result.is_published():
                log.warning("Catalog debug switch offline status could not be published")
            self._client.disconnect()
            self._client.loop_stop()
