"""Thread-owned ZeroMQ sockets with heartbeats, retries, and de-duplication."""

from __future__ import annotations

import collections
import json
import logging
import os
import queue
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Deque, Mapping

import zmq

from shared.config import PROJECT_ROOT, load_json_config
from shared.protocol import (
    APP_NAMES,
    MessageEnvelope,
    MessageFactory,
    ProtocolCodec,
    ProtocolValidationError,
)
from shared.protocol.recording import MessageRecorder


@dataclass(frozen=True, slots=True)
class NodeSettings:
    app_name: str
    command_bind: str
    state_bind: str
    command_connect: Mapping[str, str]
    state_connect: Mapping[str, str]
    heartbeat_interval_s: float = 0.5
    heartbeat_timeout_s: float = 2.0
    command_timeout_s: float = 1.0
    command_max_attempts: int = 3
    poll_interval_ms: int = 10
    dedup_cache_size: int = 2048
    queue_size: int = 4096
    log_directory: Path | None = None
    dedup_state_path: Path | None = None

    @classmethod
    def from_project_config(cls, app_name: str) -> NodeSettings:
        endpoints_file = os.environ.get("HEIGHT_SORT_ENDPOINTS_FILE")
        if endpoints_file:
            value: Any = json.loads(Path(endpoints_file).read_text(encoding="utf-8"))
            if not isinstance(value, dict):
                raise TypeError("HEIGHT_SORT_ENDPOINTS_FILE must contain a JSON object")
            endpoints = value
        else:
            endpoints = load_json_config("config/endpoints.json")
        runtime = load_json_config("config/runtime.json")
        command = endpoints["command"]
        state = endpoints["state"]
        return cls(
            app_name=app_name,
            command_bind=str(command[app_name]["bind"]),
            state_bind=str(state[app_name]["bind"]),
            command_connect={name: str(command[name]["connect"]) for name in APP_NAMES},
            state_connect={name: str(state[name]["connect"]) for name in APP_NAMES},
            heartbeat_interval_s=float(endpoints["heartbeat_interval_ms"]) / 1000.0,
            heartbeat_timeout_s=float(endpoints["heartbeat_timeout_ms"]) / 1000.0,
            command_timeout_s=float(endpoints["command_timeout_ms"]) / 1000.0,
            command_max_attempts=int(endpoints["command_max_attempts"]),
            poll_interval_ms=int(endpoints["poll_interval_ms"]),
            dedup_cache_size=int(endpoints["dedup_cache_size"]),
            log_directory=Path(
                os.environ.get(
                    "HEIGHT_SORT_LOG_DIRECTORY",
                    str(PROJECT_ROOT / str(runtime["log_directory"]) / "messages"),
                )
            ),
        )


@dataclass(frozen=True, slots=True)
class NetworkEvent:
    envelope: MessageEnvelope
    transport: str
    duplicate: bool = False


@dataclass(frozen=True, slots=True)
class PeerSnapshot:
    state: str
    heartbeat_age_ms: int | None
    process_session_id: str | None


@dataclass(frozen=True, slots=True)
class NodeSnapshot:
    app_name: str
    running: bool
    peers: Mapping[str, PeerSnapshot]
    sent_count: int
    received_count: int
    command_ack_count: int
    duplicate_count: int
    invalid_count: int
    timeout_count: int
    sequence_gap_count: int
    last_message: str
    last_error: str
    record_path: str


@dataclass(slots=True)
class _MutableState:
    running: bool = False
    sent_count: int = 0
    received_count: int = 0
    command_ack_count: int = 0
    duplicate_count: int = 0
    invalid_count: int = 0
    timeout_count: int = 0
    sequence_gap_count: int = 0
    last_message: str = "尚无消息"
    last_error: str = "无"
    peer_heartbeats: dict[str, float] = field(default_factory=dict)
    peer_sessions: dict[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class _PendingCommand:
    envelope: MessageEnvelope
    encoded: bytes
    attempts: int = 0
    deadline: float = 0.0


class CommunicationNode:
    """One application's network worker; public methods never perform socket I/O."""

    def __init__(
        self,
        settings: NodeSettings,
        logger: logging.Logger | None = None,
        *,
        command_acceptor: Callable[[MessageEnvelope], tuple[bool, str]] | None = None,
    ) -> None:
        if settings.app_name not in APP_NAMES:
            raise ValueError(f"Unsupported app name: {settings.app_name}")
        self.settings = settings
        self.factory = MessageFactory(settings.app_name)
        self.codec = ProtocolCodec()
        self._logger = logger or logging.getLogger(settings.app_name)
        self._command_acceptor = command_acceptor
        self._inbound: queue.Queue[NetworkEvent] = queue.Queue(settings.queue_size)
        self._commands: queue.Queue[MessageEnvelope] = queue.Queue(settings.queue_size)
        self._states: queue.Queue[MessageEnvelope] = queue.Queue(settings.queue_size)
        self._stop_event = threading.Event()
        self._started_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._startup_error: BaseException | None = None
        self._state = _MutableState()
        self._state_lock = threading.Lock()
        log_root = settings.log_directory or PROJECT_ROOT / "logs" / "messages"
        self.record_path = log_root / (
            f"{settings.app_name}-{self.factory.process_session_id}.jsonl"
        )
        self.dedup_state_path = settings.dedup_state_path or (
            log_root.parent / "dedup" / f"{settings.app_name}.json"
        )

    def start(self, timeout_s: float = 5.0) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._started_event.clear()
        self._startup_error = None
        self._thread = threading.Thread(
            target=self._run,
            name=f"{self.settings.app_name}-network",
            daemon=False,
        )
        self._thread.start()
        if not self._started_event.wait(timeout_s):
            raise TimeoutError(f"Network node did not start within {timeout_s}s")
        if self._startup_error is not None:
            raise RuntimeError(f"Network node failed to start: {self._startup_error}") from self._startup_error

    def stop(self, timeout_s: float = 5.0) -> None:
        self._stop_event.set()
        thread = self._thread
        if thread is not None:
            thread.join(timeout_s)
            if thread.is_alive():
                raise TimeoutError(f"Network node did not stop within {timeout_s}s")

    def send_command(
        self,
        target: str,
        message_type: str,
        payload: Mapping[str, Any],
        *,
        trace_id: str | None = None,
    ) -> MessageEnvelope:
        envelope = self.factory.create(message_type, target, payload, trace_id=trace_id)
        self.send_command_envelope(envelope)
        return envelope

    def send_command_envelope(self, envelope: MessageEnvelope) -> None:
        self.codec.validate(envelope)
        try:
            self._commands.put_nowait(envelope)
        except queue.Full as exc:
            self._set_error("Command queue is full")
            raise RuntimeError("Command queue is full") from exc

    def publish_state(
        self,
        message_type: str,
        payload: Mapping[str, Any],
        *,
        target: str = "broadcast",
        trace_id: str | None = None,
    ) -> MessageEnvelope:
        envelope = self.factory.create(message_type, target, payload, trace_id=trace_id)
        self.codec.validate(envelope)
        try:
            self._states.put_nowait(envelope)
        except queue.Full as exc:
            self._set_error("State publish queue is full")
            raise RuntimeError("State publish queue is full") from exc
        return envelope

    def drain_events(self, limit: int = 100) -> list[NetworkEvent]:
        events: list[NetworkEvent] = []
        for _ in range(max(0, limit)):
            try:
                events.append(self._inbound.get_nowait())
            except queue.Empty:
                break
        return events

    def snapshot(self) -> NodeSnapshot:
        now = time.monotonic()
        with self._state_lock:
            peers: dict[str, PeerSnapshot] = {}
            for peer in APP_NAMES:
                if peer == self.settings.app_name:
                    continue
                heartbeat = self._state.peer_heartbeats.get(peer)
                age_ms = None if heartbeat is None else int((now - heartbeat) * 1000)
                if heartbeat is None:
                    state = "等待连接"
                elif now - heartbeat <= self.settings.heartbeat_timeout_s:
                    state = "在线"
                else:
                    state = "超时"
                peers[peer] = PeerSnapshot(
                    state=state,
                    heartbeat_age_ms=age_ms,
                    process_session_id=self._state.peer_sessions.get(peer),
                )
            return NodeSnapshot(
                app_name=self.settings.app_name,
                running=self._state.running,
                peers=peers,
                sent_count=self._state.sent_count,
                received_count=self._state.received_count,
                command_ack_count=self._state.command_ack_count,
                duplicate_count=self._state.duplicate_count,
                invalid_count=self._state.invalid_count,
                timeout_count=self._state.timeout_count,
                sequence_gap_count=self._state.sequence_gap_count,
                last_message=self._state.last_message,
                last_error=self._state.last_error,
                record_path=str(self.record_path),
            )

    def _run(self) -> None:
        context = zmq.Context()
        recorder: MessageRecorder | None = None
        sockets: list[zmq.Socket[bytes]] = []
        try:
            recorder = MessageRecorder(self.record_path)
            rep = context.socket(zmq.REP)
            pub = context.socket(zmq.PUB)
            sub = context.socket(zmq.SUB)
            sockets.extend((rep, pub, sub))
            for socket in sockets:
                socket.setsockopt(zmq.LINGER, 0)
            rep.bind(self.settings.command_bind)
            pub.bind(self.settings.state_bind)
            sub.setsockopt(zmq.SUBSCRIBE, b"")
            for peer, endpoint in self.settings.state_connect.items():
                if peer != self.settings.app_name:
                    sub.connect(endpoint)

            poller = zmq.Poller()
            poller.register(rep, zmq.POLLIN)
            poller.register(sub, zmq.POLLIN)
            request_sockets: dict[str, zmq.Socket[bytes]] = {}
            request_by_socket: dict[zmq.Socket[bytes], str] = {}
            waiting: dict[str, Deque[_PendingCommand]] = {
                app: collections.deque() for app in APP_NAMES if app != self.settings.app_name
            }
            active: dict[str, _PendingCommand] = {}
            seen_commands = self._load_seen_commands()
            seen_states: collections.OrderedDict[str, None] = collections.OrderedDict()
            last_state_sequence: dict[str, int] = {}
            last_heartbeat = 0.0

            with self._state_lock:
                self._state.running = True
            self._started_event.set()

            while not self._stop_event.is_set():
                now = time.monotonic()
                if now - last_heartbeat >= self.settings.heartbeat_interval_s:
                    self._publish(pub, recorder, self.factory.heartbeat())
                    last_heartbeat = now

                self._drain_state_queue(pub, recorder)
                self._drain_command_queue(waiting)
                for target, pending_queue in waiting.items():
                    if target not in active and pending_queue:
                        pending = pending_queue.popleft()
                        socket = self._request_socket(
                            context,
                            poller,
                            target,
                            request_sockets,
                            request_by_socket,
                        )
                        self._send_pending(socket, target, pending, active, recorder)

                events = dict(poller.poll(self.settings.poll_interval_ms))
                if rep in events:
                    self._handle_rep(rep, recorder, seen_commands)
                if sub in events:
                    self._handle_sub(sub, recorder, seen_states, last_state_sequence)
                for socket, target in list(request_by_socket.items()):
                    if socket in events:
                        self._handle_request_reply(socket, target, active, recorder)

                self._handle_command_timeouts(
                    context,
                    poller,
                    request_sockets,
                    request_by_socket,
                    active,
                    recorder,
                )
        except BaseException as exc:
            self._startup_error = exc
            self._set_error(f"Network worker failed: {exc}")
            self._logger.exception("network worker failed")
            self._started_event.set()
        finally:
            with self._state_lock:
                self._state.running = False
            for socket in sockets:
                socket.close(linger=0)
            context.destroy(linger=0)
            if recorder is not None:
                recorder.close()
            self._started_event.set()

    def _request_socket(
        self,
        context: zmq.Context[zmq.Socket[bytes]],
        poller: zmq.Poller,
        target: str,
        sockets: dict[str, zmq.Socket[bytes]],
        reverse: dict[zmq.Socket[bytes], str],
    ) -> zmq.Socket[bytes]:
        socket = sockets.get(target)
        if socket is None:
            socket = context.socket(zmq.REQ)
            socket.setsockopt(zmq.LINGER, 0)
            socket.setsockopt(zmq.REQ_RELAXED, 1)
            socket.setsockopt(zmq.REQ_CORRELATE, 1)
            socket.connect(self.settings.command_connect[target])
            poller.register(socket, zmq.POLLIN)
            sockets[target] = socket
            reverse[socket] = target
        return socket

    def _replace_request_socket(
        self,
        context: zmq.Context[zmq.Socket[bytes]],
        poller: zmq.Poller,
        target: str,
        sockets: dict[str, zmq.Socket[bytes]],
        reverse: dict[zmq.Socket[bytes], str],
    ) -> zmq.Socket[bytes]:
        old = sockets.pop(target, None)
        if old is not None:
            reverse.pop(old, None)
            poller.unregister(old)
            old.close(linger=0)
        return self._request_socket(context, poller, target, sockets, reverse)

    def _drain_state_queue(self, pub: zmq.Socket[bytes], recorder: MessageRecorder) -> None:
        for _ in range(100):
            try:
                envelope = self._states.get_nowait()
            except queue.Empty:
                return
            self._publish(pub, recorder, envelope)

    def _drain_command_queue(
        self, waiting: dict[str, Deque[_PendingCommand]]
    ) -> None:
        for _ in range(100):
            try:
                envelope = self._commands.get_nowait()
            except queue.Empty:
                return
            if envelope.target == self.settings.app_name or envelope.target == "broadcast":
                self._set_error("Command target must be another concrete application")
                continue
            waiting[envelope.target].append(
                _PendingCommand(envelope=envelope, encoded=self.codec.encode(envelope))
            )

    def _publish(
        self, pub: zmq.Socket[bytes], recorder: MessageRecorder, envelope: MessageEnvelope
    ) -> None:
        encoded = self.codec.encode(envelope)
        pub.send_multipart((envelope.type.encode("ascii"), encoded), flags=zmq.NOBLOCK)
        recorder.record_message("outbound", "pub", envelope)
        self._mark_sent(envelope)

    def _send_pending(
        self,
        socket: zmq.Socket[bytes],
        target: str,
        pending: _PendingCommand,
        active: dict[str, _PendingCommand],
        recorder: MessageRecorder,
    ) -> None:
        socket.send(pending.encoded, flags=zmq.NOBLOCK)
        pending.attempts += 1
        pending.deadline = time.monotonic() + self.settings.command_timeout_s
        active[target] = pending
        recorder.record_message("outbound", "req", pending.envelope)
        self._mark_sent(pending.envelope)

    def _handle_rep(
        self,
        rep: zmq.Socket[bytes],
        recorder: MessageRecorder,
        seen_commands: collections.OrderedDict[str, None],
    ) -> None:
        raw = rep.recv()
        try:
            envelope = self.codec.decode(raw)
            if envelope.target not in (self.settings.app_name, "broadcast"):
                raise ProtocolValidationError(
                    f"Command target {envelope.target} does not match {self.settings.app_name}"
                )
        except ProtocolValidationError as exc:
            recorder.record_invalid("inbound", "rep", raw, str(exc))
            self._mark_invalid(str(exc))
            nack = self._make_generic_ack(None, "broadcast", str(exc), False, False)
            rep.send(self.codec.encode(nack))
            recorder.record_message("outbound", "rep", nack)
            self._mark_sent(nack)
            return

        duplicate = envelope.message_id in seen_commands
        accepted = True
        reason = "duplicate acknowledged" if duplicate else "accepted"
        if duplicate:
            self._increment("duplicate_count")
        else:
            if self._command_acceptor is not None:
                try:
                    accepted, reason = self._command_acceptor(envelope)
                except Exception as exc:
                    accepted = False
                    reason = f"command acceptor failed: {exc}"
                    self._set_error(reason)
                    self._logger.exception("command acceptor failed")
            if accepted:
                self._remember(seen_commands, envelope.message_id)
                self._save_seen_commands(seen_commands)
                self._enqueue_event(NetworkEvent(envelope, "rep", False))
        recorder.record_message("inbound", "rep", envelope)
        self._mark_received(envelope)

        if self.settings.app_name == "robot_app" and envelope.type == "robot.start":
            ack = self.factory.create(
                "robot.command_ack",
                envelope.source,
                {
                    "command_message_id": envelope.message_id,
                    "accepted": accepted,
                    "reason": reason,
                    "duplicate": duplicate,
                    "program_number": envelope.payload["program_number"],
                },
                trace_id=envelope.trace_id,
            )
        else:
            ack = self._make_generic_ack(
                envelope.message_id,
                envelope.source,
                reason,
                accepted,
                duplicate,
                trace_id=envelope.trace_id,
            )
        rep.send(self.codec.encode(ack))
        recorder.record_message("outbound", "rep", ack)
        self._mark_sent(ack)

    def _make_generic_ack(
        self,
        command_message_id: str | None,
        target: str,
        reason: str,
        accepted: bool,
        duplicate: bool,
        *,
        trace_id: str | None = None,
    ) -> MessageEnvelope:
        return self.factory.create(
            "system.command_ack",
            target,
            {
                "command_message_id": command_message_id,
                "accepted": accepted,
                "reason": reason,
                "duplicate": duplicate,
            },
            trace_id=trace_id,
        )

    def _handle_sub(
        self,
        sub: zmq.Socket[bytes],
        recorder: MessageRecorder,
        seen_states: collections.OrderedDict[str, None],
        last_sequences: dict[str, int],
    ) -> None:
        frames = sub.recv_multipart()
        if len(frames) != 2:
            raw = b"".join(frames)
            recorder.record_invalid("inbound", "sub", raw, "Expected two PUB frames")
            self._mark_invalid("Expected two PUB frames")
            return
        topic, raw = frames
        try:
            envelope = self.codec.decode(raw)
            if topic.decode("ascii", errors="strict") != envelope.type:
                raise ProtocolValidationError("PUB topic and envelope type differ")
            if envelope.target not in (self.settings.app_name, "broadcast"):
                return
        except (ProtocolValidationError, UnicodeDecodeError) as exc:
            recorder.record_invalid("inbound", "sub", raw, str(exc))
            self._mark_invalid(str(exc))
            return
        if envelope.message_id in seen_states:
            self._increment("duplicate_count")
            return
        self._remember(seen_states, envelope.message_id)

        if envelope.type == "system.heartbeat":
            self._update_heartbeat(envelope, last_sequences)
        else:
            previous = last_sequences.get(envelope.source)
            if previous is not None and envelope.sequence > previous + 1:
                self._increment("sequence_gap_count")
            last_sequences[envelope.source] = max(envelope.sequence, previous or -1)
            self._enqueue_event(NetworkEvent(envelope, "sub", False))
        recorder.record_message("inbound", "sub", envelope)
        self._mark_received(envelope)

    def _update_heartbeat(
        self, envelope: MessageEnvelope, last_sequences: dict[str, int]
    ) -> None:
        session = str(envelope.payload["process_session_id"])
        with self._state_lock:
            old_session = self._state.peer_sessions.get(envelope.source)
            if old_session != session:
                last_sequences.pop(envelope.source, None)
            self._state.peer_sessions[envelope.source] = session
            self._state.peer_heartbeats[envelope.source] = time.monotonic()
        last_sequences[envelope.source] = envelope.sequence

    def _handle_request_reply(
        self,
        socket: zmq.Socket[bytes],
        target: str,
        active: dict[str, _PendingCommand],
        recorder: MessageRecorder,
    ) -> None:
        raw = socket.recv()
        pending = active.get(target)
        try:
            envelope = self.codec.decode(raw)
            expected_id = None if pending is None else pending.envelope.message_id
            actual_id = envelope.payload.get("command_message_id")
            if envelope.type not in ("system.command_ack", "robot.command_ack"):
                raise ProtocolValidationError(f"Unexpected command reply type: {envelope.type}")
            if actual_id != expected_id:
                raise ProtocolValidationError(
                    f"ACK message id mismatch: expected {expected_id}, got {actual_id}"
                )
        except ProtocolValidationError as exc:
            recorder.record_invalid("inbound", "req", raw, str(exc))
            self._mark_invalid(str(exc))
            active.pop(target, None)
            return
        active.pop(target, None)
        recorder.record_message("inbound", "req", envelope)
        self._enqueue_event(NetworkEvent(envelope, "req", bool(envelope.payload["duplicate"])))
        self._mark_received(envelope)
        self._increment("command_ack_count")

    def _handle_command_timeouts(
        self,
        context: zmq.Context[zmq.Socket[bytes]],
        poller: zmq.Poller,
        sockets: dict[str, zmq.Socket[bytes]],
        reverse: dict[zmq.Socket[bytes], str],
        active: dict[str, _PendingCommand],
        recorder: MessageRecorder,
    ) -> None:
        now = time.monotonic()
        for target, pending in list(active.items()):
            if now < pending.deadline:
                continue
            self._increment("timeout_count")
            socket = self._replace_request_socket(
                context, poller, target, sockets, reverse
            )
            if pending.attempts >= self.settings.command_max_attempts:
                active.pop(target, None)
                self._set_error(
                    f"Command {pending.envelope.message_id} to {target} timed out after "
                    f"{pending.attempts} attempts"
                )
                continue
            self._send_pending(socket, target, pending, active, recorder)

    def _enqueue_event(self, event: NetworkEvent) -> None:
        try:
            self._inbound.put_nowait(event)
        except queue.Full:
            self._set_error("Inbound event queue is full")

    def _remember(self, cache: collections.OrderedDict[str, None], message_id: str) -> None:
        cache[message_id] = None
        cache.move_to_end(message_id)
        while len(cache) > self.settings.dedup_cache_size:
            cache.popitem(last=False)

    def _load_seen_commands(self) -> collections.OrderedDict[str, None]:
        cache: collections.OrderedDict[str, None] = collections.OrderedDict()
        if not self.dedup_state_path.exists():
            return cache
        value: Any = json.loads(self.dedup_state_path.read_text(encoding="utf-8"))
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise ValueError(f"Invalid de-duplication state: {self.dedup_state_path}")
        for message_id in value[-self.settings.dedup_cache_size :]:
            cache[message_id] = None
        return cache

    def _save_seen_commands(self, cache: collections.OrderedDict[str, None]) -> None:
        self.dedup_state_path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.dedup_state_path.with_suffix(self.dedup_state_path.suffix + ".tmp")
        temporary.write_text(
            json.dumps(list(cache), ensure_ascii=False, separators=(",", ":")),
            encoding="utf-8",
        )
        temporary.replace(self.dedup_state_path)

    def _mark_sent(self, envelope: MessageEnvelope) -> None:
        with self._state_lock:
            self._state.sent_count += 1
            if envelope.type != "system.heartbeat":
                self._state.last_message = f"发送 {envelope.type} -> {envelope.target}"

    def _mark_received(self, envelope: MessageEnvelope) -> None:
        with self._state_lock:
            self._state.received_count += 1
            if envelope.type != "system.heartbeat":
                self._state.last_message = f"收到 {envelope.type} <- {envelope.source}"

    def _mark_invalid(self, error: str) -> None:
        with self._state_lock:
            self._state.invalid_count += 1
            self._state.last_error = error

    def _set_error(self, error: str) -> None:
        with self._state_lock:
            self._state.last_error = error
        self._logger.error(error)

    def _increment(self, field_name: str) -> None:
        with self._state_lock:
            setattr(self._state, field_name, getattr(self._state, field_name) + 1)
