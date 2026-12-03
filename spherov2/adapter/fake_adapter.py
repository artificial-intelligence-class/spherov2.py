"""A virtual robot for testing without hardware.

``FakeAdapter`` stands in for :class:`BleakAdapter`: it decodes every packet the library sends, answers it the way
the firmware does (an empty success response, or canned data), and lets tests push notifications from the "robot"::

    from spherov2.adapter.fake_adapter import FakeAdapter, fake_toy
    from spherov2.toy.bolt import BOLT

    toy = fake_toy(BOLT)
    with SpheroEduAPI(toy) as api:
        api.set_main_led(Color(255, 0, 0))
    print(FakeAdapter.last.sent)        # [(did, cid, target, data), ...]
"""
import threading
from collections import namedtuple

from spherov2.controls.v1 import Packet as PacketV1
from spherov2.controls.v2 import Packet as PacketV2

Sent = namedtuple('Sent', ('did', 'cid', 'target', 'data'))
_Device = namedtuple('_Device', ('name', 'address'))


class FakeAdapter:
    last = None  # the most recently created adapter, so tests can inspect it
    devices = []  # what scan_toys() returns
    responses = {}  # (did, cid) -> response payload bytes; anything else gets an empty success response

    @classmethod
    def scan_toys(cls, timeout: float = 5.0):
        return list(cls.devices)

    @classmethod
    def scan_toy(cls, name: str, timeout: float = 5.0):
        return next((d for d in cls.devices if d.name == name), None)

    def __init__(self, address):
        self.address = address
        self.sent = []
        self.raw_writes = []
        self.on_command = None  # optional hook(Sent) -> None, e.g. to push a notification in reaction
        self.__callbacks = {}
        self.__lock = threading.Lock()
        self.__v1_buffer = bytearray()
        self.__v2_buffer = bytearray()
        self.closed = False
        FakeAdapter.last = self

    def close(self, disconnect=True):
        self.closed = True

    def set_callback(self, uuid, cb):
        self.__callbacks[uuid] = cb

    def write(self, uuid, data):
        data = bytes(data)
        self.raw_writes.append((uuid, data))
        if uuid.startswith('00010002'):
            self.__v2_buffer.extend(data)
            self.__drain_v2(uuid)
        elif uuid.startswith('22bb746f-2ba1'):
            self.__v1_buffer.extend(data)
            self.__drain_v1()

    # --- v2 (BOLT, Mini, BB-9E, R2-D2, RVR ...)
    def __drain_v2(self, uuid):
        while PacketV2.Encoding.end in self.__v2_buffer:
            end = self.__v2_buffer.index(PacketV2.Encoding.end)
            raw, self.__v2_buffer = self.__v2_buffer[:end + 1], self.__v2_buffer[end + 1:]
            packet = PacketV2.parse_response(raw)
            target = packet.tid & 0xf if packet.tid is not None else None
            sent = Sent(packet.did, packet.cid, target, bytes(packet.data))
            self.__record(sent)
            if packet.flags & PacketV2.Flags.requests_response:
                flags = PacketV2.Flags.is_response
                tid = sid = None
                if packet.tid is not None:
                    flags |= PacketV2.Flags.has_target_id | PacketV2.Flags.has_source_id
                    tid, sid = packet.sid, packet.tid
                reply = PacketV2(flags, packet.did, packet.cid, packet.seq, tid, sid,
                                 bytearray(self.responses.get((packet.did, packet.cid), b'')), PacketV2.Error.success)
                self.__deliver(uuid, reply.build())
            if self.on_command:
                self.on_command(sent)

    def notify_v2(self, did, cid, data=b'', source=None):
        """Push an unsolicited notification from the robot (e.g. compass calibrated, text scrolling done)."""
        flags = PacketV2.Flags(0)
        sid = None
        if source is not None:
            flags |= PacketV2.Flags.has_source_id
            sid = 0x10 | source
        packet = PacketV2(flags, did, cid, 0xff, None, sid, bytearray(data))
        self.__deliver('00010002-574f-4f20-5370-6865726f2121', packet.build())

    # --- v1 (Sphero, SPRK+, Ollie, BB-8)
    def __drain_v1(self):
        while len(self.__v1_buffer) >= 6:
            dlen = self.__v1_buffer[5]
            if len(self.__v1_buffer) < 6 + dlen:
                return
            raw, self.__v1_buffer = self.__v1_buffer[:6 + dlen], self.__v1_buffer[6 + dlen:]
            did, cid, seq = raw[2], raw[3], raw[4]
            sent = Sent(did, cid, None, bytes(raw[6:-1]))
            self.__record(sent)
            reply = PacketV1.Response(PacketV1.Error.command_succeeded, seq,
                                      bytearray(self.responses.get((did, cid), b'')))
            self.__deliver('22bb746f-2ba6-7554-2d6f-726568705327', reply.build())
            if self.on_command:
                self.on_command(sent)

    def __record(self, sent):
        with self.__lock:
            self.sent.append(sent)

    def __deliver(self, uuid, data):
        cb = self.__callbacks.get(uuid)
        if cb is not None:
            cb(uuid, bytearray(data))

    def commands(self, did, cid):
        """Every packet sent with this device/command id."""
        return [s for s in self.sent if s.did == did and s.cid == cid]


def fake_toy(toy_cls, name=None, address='00:00:00:00:00:00'):
    """Create a toy of ``toy_cls`` wired to a :class:`FakeAdapter`."""
    if name is None:
        name = (toy_cls.toy_type.prefix or toy_cls.toy_type.filter_prefix) + 'FAKE'
    return toy_cls(_Device(name, address), FakeAdapter)
