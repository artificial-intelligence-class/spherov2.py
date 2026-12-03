"""Offline tests: the full SpheroEduAPI -> ToyUtil -> toy -> packet path, against a virtual robot.

Run with ``python -m unittest discover tests`` (or ``pytest``). No robot or Bluetooth needed.
"""
import os
import subprocess
import sys
import threading
import time
import unittest

from spherov2.adapter.fake_adapter import FakeAdapter, fake_toy
from spherov2.commands.io import FrameRotationOptions
from spherov2.sphero_edu import SpheroEduAPI, EventType
from spherov2.toy.bb8 import BB8
from spherov2.toy.bolt import BOLT
from spherov2.toy.mini import Mini
from spherov2.toy.r2d2 import R2D2
from spherov2.toy.rvr import RVR
from spherov2.toy.sphero import Sphero
from spherov2.types import Color

IO, SENSOR, DRIVE, POWER = 26, 24, 22, 19
SECONDARY = 2


class BoltTests(unittest.TestCase):
    def setUp(self):
        FakeAdapter.responses = {}
        self.toy = fake_toy(BOLT)

    def adapter(self):
        return FakeAdapter.last

    def test_session_starts_and_closes(self):
        with SpheroEduAPI(self.toy):
            adapter = self.adapter()
            self.assertTrue(adapter.commands(POWER, 13), 'wake was not sent')
        self.assertTrue(adapter.closed)
        self.assertTrue(adapter.commands(POWER, 1), 'sleep was not sent on exit')

    def test_main_led_fills_matrix_on_secondary(self):
        with SpheroEduAPI(self.toy) as api:
            api.set_main_led(Color(1, 2, 3))
            sent = self.adapter().commands(IO, 47)[-1]
            self.assertEqual((sent.target, sent.data), (SECONDARY, bytes([1, 2, 3])))
            self.assertEqual(api.get_matrix_pixel(5, 6), Color(1, 2, 3))

    def test_matrix_line_any_direction(self):
        with SpheroEduAPI(self.toy) as api:
            api.set_matrix_line(7, 0, 0, 3, Color(9, 9, 9))  # not straight, not 45 degrees, right to left
            sent = self.adapter().commands(IO, 61)[-1]
            self.assertEqual(sent.data, bytes([7, 0, 0, 3, 9, 9, 9]))
            self.assertEqual(api.get_matrix_pixel(7, 0), Color(9, 9, 9))
            self.assertEqual(api.get_matrix_pixel(0, 3), Color(9, 9, 9))
            with self.assertRaises(ValueError):
                api.set_matrix_line(0, 0, 8, 0, Color(1, 1, 1))

    def test_matrix_fill_and_pixel(self):
        with SpheroEduAPI(self.toy) as api:
            api.set_matrix_fill(4, 4, 2, 2, Color(5, 5, 5))
            self.assertEqual(api.get_matrix_pixel(3, 3), Color(5, 5, 5))
            api.set_matrix_pixel(0, 7, Color(255, 0, 0))
            self.assertEqual(self.adapter().commands(IO, 45)[-1].data, bytes([0, 7, 255, 0, 0]))

    def test_scroll_text_waits_for_robot(self):
        with SpheroEduAPI(self.toy) as api:
            adapter = self.adapter()
            adapter.on_command = lambda s: s.cid == 59 and threading.Timer(
                .3, adapter.notify_v2, (IO, 60, b'\x00', SECONDARY)).start()
            start = time.time()
            api.scroll_matrix_text('Hi', Color(0, 255, 0), fps=12, wait=True, timeout=5)
            self.assertGreaterEqual(time.time() - start, .25, 'did not wait for the scrolling-done notification')
            self.assertLess(time.time() - start, 4, 'scrolling-done notification was not picked up')
            sent = adapter.commands(IO, 59)[-1]
            self.assertEqual(sent.data, bytes([0, 255, 0, 12, 0]) + b'Hi\x00')

    def test_compass(self):
        with SpheroEduAPI(self.toy) as api:
            adapter = self.adapter()
            adapter.on_command = lambda s: s.did == SENSOR and s.cid == 37 and threading.Timer(
                .1, adapter.notify_v2, (SENSOR, 38, (300).to_bytes(2, 'big'), SECONDARY)).start()
            with self.assertRaises(RuntimeError):
                api.get_compass_direction()
            api.calibrate_compass(timeout=5)
            self.assertEqual(adapter.commands(SENSOR, 37)[-1].target, SECONDARY)
            api.set_compass_direction(90)  # east = north yaw + 90
            self.assertEqual(api.get_heading(), (300 + 90) % 360)

    def test_ir_uses_bolt_commands_on_secondary(self):
        with SpheroEduAPI(self.toy) as api:
            api.send_ir_message(3, 20)
            sent = self.adapter().commands(SENSOR, 42)[-1]
            self.assertEqual((sent.target, sent.data), (SECONDARY, bytes([3, 20, 20, 20, 20])))
            api.listen_for_ir_message([1, 2], 5000)
            listens = self.adapter().commands(SENSOR, 43)
            self.assertEqual([s.data for s in listens[-2:]],
                             [bytes([1]) + (5000).to_bytes(4, 'big'), bytes([2]) + (5000).to_bytes(4, 'big')])
            api.start_ir_broadcast(0, 1)
            self.assertEqual(self.adapter().commands(SENSOR, 39)[-1].target, SECONDARY)

    def test_ir_message_event(self):
        got = threading.Event()
        received = []
        with SpheroEduAPI(self.toy) as api:
            api.register_event(EventType.on_ir_message, lambda _api, ch: (received.append(ch), got.set()))
            self.adapter().notify_v2(SENSOR, 44, b'\x05', SECONDARY)
            self.assertTrue(got.wait(2))
            self.assertEqual(received, [5])
            self.assertEqual(api.get_last_ir_message(), 5)
            api.register_event(EventType.on_ir_message, None)
            api.register_event(EventType.on_ir_message, None)  # removing twice is fine

    def test_matrix_rotation_and_character(self):
        with SpheroEduAPI(self.toy) as api:
            api.set_matrix_rotation(FrameRotationOptions.ROTATE_90_DEGREES)
            self.assertEqual(self.adapter().commands(IO, 58)[-1].data, b'\x01')
            api.set_matrix_character('Z', Color(1, 2, 3))
            self.assertEqual(self.adapter().commands(IO, 66)[-1].data, bytes([1, 2, 3, ord('Z')]))

    def test_matrix_animation(self):
        frame = [[(x + y) % 2 for x in range(8)] for y in range(8)]
        with SpheroEduAPI(self.toy) as api:
            api.register_matrix_animation([frame], [Color(0, 0, 0), Color(255, 0, 0)], fps=5, transition=False)
            saved = self.adapter().commands(IO, 48)[-1]
            self.assertEqual(len(saved.data), 2 + 32)
            anim = self.adapter().commands(IO, 49)[-1]
            self.assertEqual(anim.data[:4], bytes([0, 5, 0, 2]))
            api.play_matrix_animation(0, loop=False)
            self.assertEqual(self.adapter().commands(IO, 67)[-1].data, bytes([0, 0]))

    def test_power_queries_go_to_primary(self):
        FakeAdapter.responses = {(POWER, 3): (412).to_bytes(2, 'big')}
        with self.toy:
            self.assertAlmostEqual(self.toy.get_battery_voltage(), 4.12)
            self.assertEqual(self.adapter().commands(POWER, 3)[-1].target, 1)

    def test_sensor_streaming_event_gets_data(self):
        got = threading.Event()
        with SpheroEduAPI(self.toy) as api:
            api.register_event(EventType.on_sensor_streaming_data, lambda _api, data: got.set())
            api._sensor_data_listener({'accelerometer': {'x': 0., 'y': 0., 'z': 1.}})
            self.assertTrue(got.wait(2))


class OtherToyTests(unittest.TestCase):
    def run_basic_session(self, toy_cls):
        toy = fake_toy(toy_cls)
        with SpheroEduAPI(toy) as api:
            api.set_main_led(Color(10, 20, 30))
            api.set_back_led(Color(0, 0, 255) if toy_cls in (R2D2, RVR, Mini) else 128)
            api.set_matrix_pixel(0, 0, Color(1, 1, 1))  # not a BOLT: must be a silent no-op
            api.scroll_matrix_text('x', Color(1, 1, 1))
            api.calibrate_compass()
            api.set_heading(90)
            api.stop_roll()
        return FakeAdapter.last

    def test_sessions(self):
        for toy_cls in (Mini, BB8, R2D2, RVR, Sphero):
            with self.subTest(toy=toy_cls.__name__):
                adapter = self.run_basic_session(toy_cls)
                self.assertGreater(len(adapter.sent), 3)
                self.assertTrue(adapter.closed)


class ProtocolAuditTest(unittest.TestCase):
    def test_audit_against_official_app(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        result = subprocess.run([sys.executable, os.path.join(root, 'tools', 'audit.py')],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
