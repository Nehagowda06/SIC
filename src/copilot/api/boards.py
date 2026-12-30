"""The link to the virtual boards in lab/: simulated Raspberry Pis in web pages. Each home has two, "kit" and "full".

Both sides meet at a public MQTT server, so a board holds no address or key of ours, and a judge's own copy of it works
as it is. Anyone can write there. That is fine for these boards and for nothing else:
  - what arrives only reaches the board side of a home, whose readings are always labelled as simulated;
  - only known sensors and plain numbers are accepted;
  - the real sensors come another way, with a token (relay.py).

  <topic>/<home>/<kind>/readings   {"board": "a1b2c3", "readings": {"living.temp": 24.5}}      from the board
  <topic>/<home>/<kind>/orders     {"board": "a1b2c3", "shown": true, "do": {"living-ac": true}}     to the board
"""

from __future__ import annotations

import json
import logging
import secrets
import threading
import time
from collections import deque

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat, ValidationError

from copilot.contracts import Inventory, MeetingPoint, RemoteReading

from .building import Building

log = logging.getLogger("copilot.api")

MOST_BYTES = 4000
SOONEST_S = 0.2                  # a flood of messages is dropped, not stored
AGAIN_S = 5.0                    # orders are repeated, in case one was lost
SILENT_S = 30.0
GIVE_UP_S = 20.0                 # without a connection for this long, make a new one
SPEAK_S, DEAF_S = 10.0, 35.0     # how often the app speaks to itself, and how long it may not hear that


class _Sent(BaseModel):
    model_config = ConfigDict(extra="forbid")

    board: str = Field(pattern=r"^[a-z0-9]{4,16}$")          # made up by each board when it starts
    readings: dict[str, FiniteFloat | None] = Field(max_length=40)


class _Link:
    """One side of a home and the board that speaks for it. The newest board started wins, so two visitors do not mix."""

    def __init__(self, home, kind: str, inventory: Inventory):
        self.home, self.kind, self.side = home, kind, home.boards[kind]
        self.channels = {c.channel_id for c in inventory.channels}
        self.board: str | None = None
        self.before: deque[str] = deque(maxlen=200)
        self.heard = self.told_at = float("-inf")
        self.told: str | None = None


class Boards:
    def __init__(self, config: MeetingPoint, building: Building, inventories: dict[tuple[str, str], Inventory], now=time.monotonic):
        self.config, self.building, self._now = config, building, now
        self.links = {f"{config.topic}/{h}/{kind}": _Link(building.homes[h], kind, inv) for (h, kind), inv in inventories.items()}
        self._stop = threading.Event()
        self._client = None
        self._lost_at: float | None = None      # since when there is no connection
        self._own, self._said_at, self._heard_self = "", float("-inf"), self._now()

    @property
    def connected(self) -> bool:
        return self._client is not None and self._lost_at is None

    # ------------------------------------------------------------- messages

    def received(self, topic: str, payload: bytes) -> bool:
        """False when the message was not used."""
        link = self.links.get(topic.removesuffix("/readings"))
        if link is None or len(payload) > MOST_BYTES:
            return False
        try:
            sent = _Sent.model_validate_json(payload)
        except ValidationError:
            return False
        if sent.board in link.before or not sent.readings.keys() <= link.channels:
            return False
        now = self._now()
        if sent.board != link.board:
            if link.board is not None:
                link.before.append(link.board)
            link.board, link.told = sent.board, None
        elif now - link.heard < SOONEST_S:
            return False
        link.heard = link.side.heard = now
        link.side.service.receive([RemoteReading(channel_id=c, value=v, raw=v, age_s=0,
                                               error=None if v is not None else "the board could not read this sensor")
                                 for c, v in sent.readings.items()])
        return True

    def due(self) -> list[tuple[str, str]]:
        """Orders to send now, as (topic, message)."""
        out, now = [], self._now()
        for topic, link in self.links.items():
            if link.board is None or now - link.heard > SILENT_S:
                continue
            shown = link.home.mode == link.kind
            text = json.dumps({"board": link.board, "shown": shown, "do": link.side.service.orders()}, separators=(",", ":"))
            if text != link.told or now - link.told_at >= AGAIN_S:
                link.told, link.told_at = text, now
                out.append((f"{topic}/orders", text))
        return out

    # ----------------------------------------------------------- connection

    def start(self) -> None:
        self._connect()
        threading.Thread(target=self._tell, name="boards", daemon=True).start()

    def _connect(self) -> None:
        import paho.mqtt.client as mqtt

        name = secrets.token_hex(4)
        c, self._own = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"{self.config.topic}-{name}"), f"{self.config.topic}/app/{name}"
        if self.config.port != 1883:
            c.tls_set()

        def connected(client, userdata, flags, reason, properties):
            if not reason.is_failure:
                self._lost_at = None
                self._heard_self = self._now()
                client.subscribe([(f"{topic}/readings", 0) for topic in self.links] + [(self._own, 0)])
            log.warning("virtual boards: %s", reason)

        def lost(client, userdata, flags, reason, properties):
            if client is self._client and self._lost_at is None:
                self._lost_at = self._now()
                log.warning("virtual boards: connection lost, %s", reason)

        def message(client, userdata, m):
            if m.topic == self._own:
                self._heard_self = self._now()
                return
            try:
                self.received(m.topic, m.payload)
            except Exception:
                log.exception("a message from a virtual board")

        c.on_connect, c.on_disconnect, c.on_message = connected, lost, message
        c.reconnect_delay_set(1, 10)
        self._client, self._lost_at = c, self._now()
        c.connect_async(self.config.broker, self.config.port, keepalive=30)
        c.loop_start()

    def check(self) -> bool:
        """A connection can be dead without a word. So the app also listens for its own voice, and starts again without it."""
        now = self._now()
        if self._lost_at is None:
            if now - self._said_at >= SPEAK_S:
                self._said_at = now
                self._client.publish(self._own, b"1")
            if now - self._heard_self < DEAF_S:
                return False
            log.warning("virtual boards: nothing is heard any more")
        elif now - self._lost_at < GIVE_UP_S:
            return False
        old = self._client
        self._connect()
        threading.Thread(target=old.loop_stop, name="boards-old", daemon=True).start()       # it may hang, so nobody waits
        return True

    def _tell(self) -> None:
        while not self._stop.wait(0.5):
            try:
                self.check()
                for topic, text in self.due():
                    self._client.publish(topic, text)
            except Exception:
                log.exception("orders for a virtual board")

    def stop(self) -> None:
        self._stop.set()
        if self._client:
            self._client.disconnect()
            self._client.loop_stop()
