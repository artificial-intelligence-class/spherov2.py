import threading
import time
from collections import OrderedDict, defaultdict
from concurrent import futures
from functools import partial
from queue import SimpleQueue
from typing import NamedTuple, Callable

from spherov2.controls.v1 import Packet as PacketV1
from spherov2.controls.v2 import Packet as PacketV2
from spherov2.types import ToyType


class ToySensor(NamedTuple):
    bit: int
    min_value: float
    max_value: float
    modifier: Callable[[float], float] = None


class Toy:
    toy_type = ToyType('Robot', None, 'Sphero', .06)
    sensors = OrderedDict()
    extended_sensors = OrderedDict()

    _send_uuid = '22bb746f-2ba1-7554-2d6f-726568705327'
    _response_uuid = '22bb746f-2ba6-7554-2d6f-726568705327'
    _handshake = [('22bb746f-2bbd-7554-2d6f-726568705327', bytearray(b'011i3')),
                  ('22bb746f-2bb2-7554-2d6f-726568705327', bytearray([7]))]
    _packet = PacketV1
    _require_target = False

    def __init__(self, toy, adapter_cls):
        self.address = toy.address
        self.name = toy.name
        self._device = toy  # what the scan returned; adapters that can use it connect faster and more reliably

        self.__adapter = None
        self.__adapter_cls = adapter_cls
        self._packet_manager = self._packet.Manager()
        self.__decoder = self._packet.Collector(self.__new_packet)
        self.__waiting = defaultdict(SimpleQueue)
        self.__listeners = defaultdict(dict)
        self._sensor_controller = None

        self.__thread = None
        self.__link_lost = False
        self.__packet_queue = SimpleQueue()

    def __repr__(self):
        return f'{self.name} ({self.address})'

    connect_attempts = 2
    probe_timeout = 3.0  # seconds to wait for the ping that proves a new connection really works

    def __enter__(self):
        if self.__adapter is not None:
            raise RuntimeError('Toy already in context manager')
        for attempt in range(1, self.connect_attempts + 1):
            try:
                self.__open()
                return self
            except Exception:
                if self.__adapter is not None:
                    self.__exit__(None, None, None)
                if attempt == self.connect_attempts:
                    raise
                time.sleep(1)

    def __open(self):
        target = self._device if getattr(self.__adapter_cls, 'accepts_device', False) else self.address
        self.__link_lost = False
        self.__adapter = self.__adapter_cls(target)
        if hasattr(self.__adapter, 'on_disconnect'):
            self.__adapter.on_disconnect = self.__on_link_lost
        self.__thread = threading.Thread(target=self.__process_packet, daemon=True)
        for uuid, data in self._handshake:
            self.__adapter.write(uuid, data)
        self.__adapter.set_callback(self._response_uuid, self.__api_read)
        self.__thread.start()
        # A fresh BLE link (Windows especially) can flap for a few seconds and silently drop what is sent: make sure
        # the robot actually answers before handing the connection out
        ping = getattr(self, 'ping', None)
        if ping is not None:
            self._response_timeout = self.probe_timeout
            try:
                ping(proc=1) if self._require_target else ping()
            except futures.TimeoutError:
                raise ConnectionError(f'{self} connected but did not answer') from None
            finally:
                del self._response_timeout

    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            self.__adapter.close()
        except Exception:
            pass  # the link is already gone
        self.__adapter = None
        if self.__thread is not None and self.__thread.is_alive():
            self.__packet_queue.put(None)
            self.__thread.join()
        self.__packet_queue = SimpleQueue()

    def __process_packet(self):
        while self.__adapter is not None:
            payload = self.__packet_queue.get()
            if payload is None:
                break
            # print('request ' + ' '.join([hex(c) for c in payload]))
            adapter = self.__adapter
            try:
                while payload and adapter is not None:
                    adapter.write(self._send_uuid, payload[:20])
                    payload = payload[20:]
            except Exception:
                pass  # link dropped: the caller waiting for the answer gets a TimeoutError instead of a dead thread
            time.sleep(self.toy_type.cmd_safe_interval)

    def __on_link_lost(self):
        """The robot dropped the Bluetooth link: fail everything waiting for an answer now, not after a timeout."""
        self.__link_lost = True
        for queue in list(self.__waiting.values()):
            while not queue.empty():
                future = queue.get()
                if not future.done():
                    future.set_exception(self.__link_lost_error())

    def __link_lost_error(self):
        return ConnectionError(f'{self} dropped the Bluetooth connection. Keep it close to the PC, and make sure it '
                               f'is not paired in Windows Bluetooth settings or open in another app.')

    def _execute(self, packet):
        if self.__adapter is None:
            raise RuntimeError('Use toys in context manager')
        if self.__link_lost:
            raise self.__link_lost_error()
        self.__packet_queue.put(packet.build())
        return self._wait_packet(packet.id)

    _response_timeout = 10.0

    def _wait_packet(self, key, timeout=None, check_error=False):
        future = futures.Future()
        self.__waiting[key].put(future)
        if self.__link_lost and not future.done():  # dropped between sending and registering
            future.set_exception(self.__link_lost_error())
        packet = future.result(timeout or self._response_timeout)
        if check_error:
            packet.check_error()
        return packet

    def _add_listener(self, key, listener: Callable):
        self.__listeners[key[0]][listener] = partial(key[1], listener)

    def _remove_listener(self, key, listener: Callable):
        self.__listeners[key[0]].pop(listener)

    def __api_read(self, char, data):
        self.__decoder.add(data)

    def __new_packet(self, packet):
        # print('response ' + ' '.join([hex(c) for c in packet.build()]))
        key = packet.id
        queue = self.__waiting[key]
        while not queue.empty():
            queue.get().set_result(packet)
        for f in self.__listeners[key].values():
            threading.Thread(target=f, args=(packet,)).start()

    @classmethod
    def implements(cls, method, with_target=False):
        m = getattr(cls, method.__name__, None)
        if m is method:
            return with_target == cls._require_target
        if hasattr(m, '_partialmethod'):
            f = m._partialmethod
            return f.func is method and (
                    ('proc' in f.keywords and not with_target) or with_target == cls._require_target)
        return False


class ToyV2(Toy):
    _packet = PacketV2
    _handshake = []

    _response_uuid = _send_uuid = '00010002-574f-4f20-5370-6865726f2121'
