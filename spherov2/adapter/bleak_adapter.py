import asyncio
import threading

import bleak
from bleak.exc import BleakDeviceNotFoundError


class BleakAdapter:
    accepts_device = True  # Toy passes the BLEDevice found by the scan, not just its address
    connect_timeout = 15.0  # the first connection on Windows also reads every GATT service, which can be slow
    connect_attempts = 2

    @staticmethod
    def scan_toys(timeout: float = 5.0):
        return asyncio.run(bleak.BleakScanner.discover(timeout))

    @staticmethod
    def scan_toy(name: str, timeout: float = 5.0):
        return asyncio.run(
            bleak.BleakScanner.find_device_by_filter(
                lambda _, a: a.local_name == name, timeout))

    def __init__(self, device):
        self.on_disconnect = None  # called (no arguments) if the robot drops the link
        """``device`` is a ``BLEDevice`` from a scan (preferred) or an address string."""
        self.__event_loop = asyncio.new_event_loop()
        self.__lock = threading.Lock()
        self.__thread = threading.Thread(target=self.__event_loop.run_forever, daemon=True)
        self.__thread.start()
        self.__device = None
        try:
            self.__execute(self.__connect(device))
        except BaseException:
            self.close(False)
            raise

    async def __connect(self, device):
        address = device if isinstance(device, str) else device.address
        last_error = None
        for attempt in range(self.connect_attempts):
            if attempt:  # the robot may have stopped advertising since the scan: look for it again
                found = await bleak.BleakScanner.find_device_by_address(address, timeout=self.connect_timeout)
                if found is not None:
                    device = found
            # Reading the GATT table from the robot is where Sphero toys tend to drop the link on Windows; once
            # Windows has cached it, reuse it (only the first-ever connection has to read it from the robot)
            client = bleak.BleakClient(device, timeout=self.connect_timeout, winrt={"use_cached_services": True},
                                       disconnected_callback=self.__disconnected)
            try:
                await client.connect()
                self.__device = client
                return
            except (BleakDeviceNotFoundError, asyncio.TimeoutError, OSError) as e:
                last_error = e
            except asyncio.CancelledError as e:
                # Windows cancels service discovery when the robot drops the link mid-connect; only give up if
                # it was this task that got cancelled
                if asyncio.current_task().cancelling():
                    raise
                last_error = e
            await self.__safe_disconnect(client)
        raise ConnectionError(
            f'Could not connect to {address} after {self.connect_attempts} attempts. Make sure the robot is awake '
            f'(off the charger, shake or tap it until it lights up), charged, and not connected to another app or '
            f'device. A robot with a nearly empty battery is often found by the scan but drops the connection.'
        ) from last_error

    def __disconnected(self, client):
        if client is self.__device and self.on_disconnect is not None:
            self.on_disconnect()

    @staticmethod
    async def __safe_disconnect(client):
        try:
            await client.disconnect()
        except Exception:
            pass

    def __execute(self, coroutine):
        with self.__lock:
            return asyncio.run_coroutine_threadsafe(coroutine, self.__event_loop).result()

    def close(self, disconnect=True):
        if disconnect and self.__device is not None:
            try:
                self.__execute(self.__device.disconnect())
            except Exception:
                pass
        with self.__lock:
            self.__event_loop.call_soon_threadsafe(self.__event_loop.stop)
            self.__thread.join()
        self.__event_loop.close()

    def set_callback(self, uuid, cb):
        self.__execute(self.__device.start_notify(uuid, cb))

    def write(self, uuid, data):
        self.__execute(self.__device.write_gatt_char(uuid, data, True))
