"""Check a real robot, feature by feature, and report what the firmware accepts.

    python tools/hardware_check.py                 # first toy found
    python tools/hardware_check.py --name SB-1234  # a specific toy
    python tools/hardware_check.py --drive         # also roll/spin (put the robot on the floor!)

The robot must be awake (off the charger, shaken/tapped until it lights up). Without ``--drive`` nothing moves.
Every command's firmware answer is recorded: a command the robot rejects, or never answers, is reported as FAIL.
"""
import argparse
import os
import sys
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from spherov2 import scanner  # noqa: E402
from spherov2.commands.io import FrameRotationOptions  # noqa: E402
from spherov2.sphero_edu import SpheroEduAPI, EventType  # noqa: E402
from spherov2.toy.bolt import BOLT  # noqa: E402
from spherov2.types import Color  # noqa: E402

results = []


def watch_errors(toy):
    """Record every response whose error code is not success."""
    original = toy._execute
    toy.rejected = []

    def _execute(packet):
        response = original(packet)
        err = getattr(response, 'err', None) or getattr(response, 'mrsp', None)
        if err not in (None, 0):
            toy.rejected.append((packet.did, packet.cid, err))
        return response

    toy._execute = _execute


def check(name, fn, toy, look=None):
    toy.rejected.clear()
    try:
        value = fn()
        if toy.rejected:
            results.append((name, 'FAIL', f'robot rejected {toy.rejected}'))
        else:
            results.append((name, 'ok', '' if value is None else repr(value)))
        if look:
            print(f'   look: {look}')
    except Exception as e:  # noqa
        results.append((name, 'FAIL', f'{type(e).__name__}: {e}'))
        if '-v' in sys.argv:
            traceback.print_exc()
    print(f'{results[-1][1]:>4}  {name}  {results[-1][2]}')


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--name', help='toy name, e.g. SB-1234')
    parser.add_argument('--drive', action='store_true', help='also run movement checks')
    parser.add_argument('--timeout', type=float, default=10.0)
    parser.add_argument('-v', action='store_true', help='print tracebacks')
    parser.add_argument('--fake', action='store_true', help='dry run against a virtual BOLT (no Bluetooth)')
    args = parser.parse_args()

    print('Scanning...')
    adapter = None
    if args.fake:
        from spherov2.adapter.fake_adapter import FakeAdapter, _Device
        FakeAdapter.devices = [_Device('SB-FAKE', '00:00:00:00:00:00')]
        adapter = FakeAdapter
    toy = scanner.find_toy(toy_name=args.name, timeout=args.timeout, adapter=adapter)
    print(f'Found {toy} -> {type(toy).__name__}')
    watch_errors(toy)

    with SpheroEduAPI(toy) as api:
        is_bolt = isinstance(toy, BOLT)
        info = [('battery voltage', 'get_battery_voltage'), ('battery percentage', 'get_battery_percentage'),
                ('charger state', 'get_charger_state'), ('main app version', 'get_main_app_version'),
                ('bluetooth name', 'get_bluetooth_name'), ('sku', 'get_sku'), ('mac address', 'get_mac_address'),
                ('api protocol version', 'get_api_protocol_version'), ('versions', 'get_versions'),
                ('ambient light (direct)', 'get_ambient_light_sensor_value')]
        for label, method in info:
            if hasattr(toy, method):
                check(label, getattr(toy, method), toy)

        check('main LED red', lambda: api.set_main_led(Color(255, 0, 0)), toy, 'robot is red')
        time.sleep(1)
        check('back LED', lambda: api.set_back_led(Color(0, 0, 255) if is_bolt else 255), toy, 'back light blue')
        if is_bolt:
            check('front LED', lambda: api.set_front_led(Color(0, 255, 0)), toy, 'front light green')
            time.sleep(1)
            check('matrix clear', lambda: api.set_main_led(Color(0, 0, 0)), toy)
            check('matrix pixel', lambda: api.set_matrix_pixel(0, 0, Color(255, 255, 0)), toy, 'one yellow corner')
            check('matrix line', lambda: api.set_matrix_line(0, 7, 7, 0, Color(0, 255, 255)), toy, 'cyan diagonal')
            check('matrix fill', lambda: api.set_matrix_fill(2, 2, 5, 5, Color(255, 0, 255)), toy, 'magenta square')
            time.sleep(2)
            check('matrix character', lambda: api.set_matrix_character('A', Color(255, 255, 255)), toy, 'letter A')
            time.sleep(1)
            check('matrix rotation 90', lambda: api.set_matrix_rotation(FrameRotationOptions.ROTATE_90_DEGREES), toy,
                  'A turned 90 degrees')
            time.sleep(1)
            api.set_matrix_rotation(FrameRotationOptions.NORMAL)
            start = time.time()
            check('scroll text (waits for done notification)',
                  lambda: (api.scroll_matrix_text('Hi BOLT', Color(0, 255, 0), fps=15, wait=True, timeout=20),
                           round(time.time() - start, 1))[1], toy,
                  'scrolls "Hi BOLT"; value = seconds waited (~20 means the done notification never came)')
            heart = [[0, 1, 1, 0, 0, 1, 1, 0], [1, 2, 2, 1, 1, 2, 2, 1], [1, 2, 2, 2, 2, 2, 2, 1],
                     [1, 2, 2, 2, 2, 2, 2, 1], [0, 1, 2, 2, 2, 2, 1, 0], [0, 0, 1, 2, 2, 1, 0, 0],
                     [0, 0, 0, 1, 1, 0, 0, 0], [0, 0, 0, 0, 0, 0, 0, 0]]
            blank = [[0] * 8 for _ in range(8)]
            check('matrix animation', lambda: (
                api.register_matrix_animation([heart, blank], [Color(0, 0, 0), Color(255, 255, 255),
                                                               Color(255, 0, 0)], fps=4, transition=False),
                api.play_matrix_animation(0, loop=True)), toy, 'blinking heart')
            time.sleep(3)
            check('pause animation', api.pause_matrix_animation, toy)
            check('clear animation', api.clear_matrix, toy)

            check('IR broadcast start/stop', lambda: (api.start_ir_broadcast(0, 1), api.stop_ir_broadcast()), toy)
            check('IR send message', lambda: api.send_ir_message(3, 32), toy)
            check('IR listen', lambda: api.listen_for_ir_message([0, 1, 2, 3], 2000), toy)

        time.sleep(1.5)  # let sensor streaming fill in
        check('accelerometer', api.get_acceleration, toy)
        check('orientation', api.get_orientation, toy)
        check('gyroscope', api.get_gyroscope, toy)
        check('location', api.get_location, toy)
        check('velocity', api.get_velocity, toy)
        if is_bolt:
            check('luminosity (streamed)', api.get_luminosity, toy)
            if args.drive:
                check('compass calibrate', lambda: api.calibrate_compass(20), toy, 'BOLT spins to find north')
                check('compass direction', api.get_compass_direction, toy)

        if args.drive:
            check('roll forward 1s', lambda: api.roll(0, 60, 1), toy, 'rolls forward a little')
            check('spin 360', lambda: api.spin(360, 1), toy, 'spins once')
            check('raw motors', lambda: api.raw_motor(80, -80, .5), toy, 'twists in place')
            check('reset aim', api.reset_aim, toy)
        api.set_main_led(Color(0, 0, 0))

    failed = [r for r in results if r[1] != 'ok']
    print(f'\n{len(results) - len(failed)}/{len(results)} checks passed')
    for name, _, detail in failed:
        print(f'  FAIL {name}: {detail}')
    return 1 if failed else 0


if __name__ == '__main__':
    sys.exit(main())
