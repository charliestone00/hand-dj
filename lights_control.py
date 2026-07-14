"""Govee H617C over Bluetooth: keep-alive, auto-reconnect, color."""

import asyncio
import colorsys
import os
import threading
import time

CONTROL_SERVICE_UUID = "00010203-0405-0607-0809-0a0b0c0d1910"
CONTROL_CHAR_UUID = "00010203-0405-0607-0809-0a0b0c0d2b11"

PACKET_LENGTH = 20
SEND_INTERVAL = 0.2
KEEPALIVE_INTERVAL = 2.0
CONNECT_TIMEOUT = 8.0
SCAN_TIMEOUT = 6.0


def _make_packet(command_byte, payload=b"", header=0x33):
    frame = bytearray(PACKET_LENGTH)
    frame[0] = header
    frame[1] = command_byte
    frame[2:2 + len(payload)] = bytes(payload)
    checksum = 0
    for byte in frame[:-1]:
        checksum ^= byte
    frame[-1] = checksum
    return bytes(frame)


KEEPALIVE_PACKET = _make_packet(0x01, header=0xAA)


def _make_color_packet(red, green, blue, mode="rgbic"):
    if mode == "legacy":
        return _make_packet(0x05, [0x02, red, green, blue])
    # 0x15 = manual segment color, 0xFF 0x7F = apply to all segments
    return _make_packet(
        0x05, [0x15, 0x01, red, green, blue, 0, 0, 0, 0, 0, 0xFF, 0x7F])


class GoveeLights:
    def __init__(self, demo_mode=False):
        self.demo_mode = demo_mode
        self.power_on = True
        self.brightness = 70

        self._address = os.environ.get("GOVEE_BLE_ADDRESS", "").strip()
        self._name_filter = os.environ.get("GOVEE_BLE_NAME", "H617C").strip()
        self._brightness_scale = int(
            os.environ.get("GOVEE_BLE_BRIGHTNESS_SCALE", "100"))
        self._color_mode = os.environ.get(
            "GOVEE_BLE_COLOR_MODE", "rgbic").strip().lower()

        self._loop = None
        self._client = None
        self._device = None
        self._ready = threading.Event()
        self._lock = threading.Lock()
        self._target_brightness = None
        self._last_send_time = 0.0
        self._last_error_print = 0.0
        self._reconnecting = False
        self.color_cycling = False
        self._hue = 0.0

        if not self.demo_mode:
            try:
                import bleak  # noqa: F401
            except ImportError:
                print("[lights] 'bleak' is missing (pip install bleak). Demo mode.")
                self.demo_mode = True

        if not self.demo_mode:
            threading.Thread(target=self._run_loop, daemon=True).start()
            self._ready.wait(timeout=(CONNECT_TIMEOUT + 7) * 3 + SCAN_TIMEOUT)
            if not (self._client and self._client.is_connected):
                print("[lights] Could not connect over Bluetooth. Demo mode. "
                      "(Check --scan, and force-quit the Govee phone app.)")
                self.demo_mode = True

        threading.Thread(target=self._brightness_worker, daemon=True).start()
        threading.Thread(target=self._color_cycle_worker, daemon=True).start()

    def _run_loop(self):
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self._first_connect())
        self._loop.create_task(self._keepalive())
        self._loop.run_forever()

    async def _find_device(self):
        from bleak import BleakScanner

        if self._address:
            device = await BleakScanner.find_device_by_address(
                self._address, timeout=SCAN_TIMEOUT)
            if device is None:
                print(f"[lights] No device found at '{self._address}'")
            return device

        print(f"[lights] Scanning for '{self._name_filter}' ({SCAN_TIMEOUT:.0f}s)...")
        found = await BleakScanner.discover(timeout=SCAN_TIMEOUT)
        for candidate in found:
            if candidate.name and self._name_filter.lower() in candidate.name.lower():
                return candidate
        seen = ", ".join(d.name for d in found if d.name) or "(nothing named)"
        print(f"[lights] No match for '{self._name_filter}'. Nearby: {seen}")
        return None

    async def _attempt_connect(self):
        from bleak import BleakClient

        if self._device is None:
            self._device = await self._find_device()
            if self._device is None:
                return False

        try:
            self._client = BleakClient(self._device)
            await self._client.connect(timeout=CONNECT_TIMEOUT)
            for _ in range(25):
                if list(self._client.services):
                    break
                await asyncio.sleep(0.2)
            if not list(self._client.services):
                await self._client.disconnect()
                return False
            await self._client.write_gatt_char(
                CONTROL_CHAR_UUID, KEEPALIVE_PACKET, response=False)
            print(f"[lights] Connected to {self._device.address}")
            return True
        except Exception as error:
            detail = str(error) or type(error).__name__
            print(f"[lights] Connect attempt failed: {detail}")
            try:
                if self._client:
                    await self._client.disconnect()
            except Exception:
                pass
            return False

    async def _first_connect(self):
        for attempt in range(3):
            if await self._attempt_connect():
                break
            await asyncio.sleep(1.0)
        self._ready.set()

    async def _keepalive(self):
        while True:
            await asyncio.sleep(KEEPALIVE_INTERVAL)
            client = self._client
            if client and client.is_connected:
                try:
                    await client.write_gatt_char(
                        CONTROL_CHAR_UUID, KEEPALIVE_PACKET, response=False)
                    continue
                except Exception:
                    pass
            if not self._reconnecting:
                self._reconnecting = True
                print("[lights] Connection dropped; reconnecting...")
                await self._attempt_connect()
                self._reconnecting = False

    def power_on_light(self):
        self.power_on = True
        if self.demo_mode:
            print("[lights] power on")
            return
        self._send(_make_packet(0x01, [1]))

    def power_off_light(self):
        self.power_on = False
        if self.demo_mode:
            print("[lights] power off")
            return
        self._send(_make_packet(0x01, [0]))

    def toggle_power(self):
        self.power_on = not self.power_on
        state = "on" if self.power_on else "off"
        if self.demo_mode:
            print(f"[lights] power {state}")
            return
        self._send(_make_packet(0x01, [1 if self.power_on else 0]))

    def set_brightness(self, value):
        clamped = max(1, min(100, int(value)))
        self.brightness = clamped
        with self._lock:
            self._target_brightness = clamped

    def toggle_color_cycle(self):
        self.color_cycling = not self.color_cycling
        state = "on" if self.color_cycling else "off"
        print(f"[lights] color cycle {state}")

    def set_color(self, red, green, blue):
        self.color_cycling = False
        red, green, blue = (max(0, min(255, int(v)))
                            for v in (red, green, blue))
        if self.demo_mode:
            print(f"[lights] color -> ({red}, {green}, {blue})")
            return
        self._send(_make_color_packet(red, green, blue, self._color_mode))

    def disconnect(self):
        if self.demo_mode or not (self._loop and self._client):
            return

        async def _close():
            try:
                await self._client.disconnect()
            except Exception:
                pass

        future = asyncio.run_coroutine_threadsafe(_close(), self._loop)
        try:
            future.result(timeout=3)
        except Exception:
            pass

    def _send(self, packet):
        if not self._loop:
            return

        async def _write():
            for attempt in range(3):
                client = self._client
                if not (client and client.is_connected):
                    await asyncio.sleep(0.4)
                    continue
                try:
                    await client.write_gatt_char(
                        CONTROL_CHAR_UUID, packet, response=False)
                    return
                except Exception as error:
                    if attempt < 2:
                        await asyncio.sleep(0.3)
                        continue
                    now = time.time()
                    if now - self._last_error_print > 2.0:
                        print(f"[lights] send failed: {error}")
                        self._last_error_print = now

        asyncio.run_coroutine_threadsafe(_write(), self._loop)

    def _color_cycle_worker(self):
        while True:
            time.sleep(0.25)
            if not self.color_cycling or self.demo_mode:
                continue
            self._hue = (self._hue + 0.02) % 1.0
            red, green, blue = (
                int(v * 255) for v in colorsys.hsv_to_rgb(self._hue, 1, 1))
            self._send(_make_color_packet(red, green, blue,
                                          self._color_mode))

    def _brightness_worker(self):
        last_sent = None
        while True:
            time.sleep(0.05)
            with self._lock:
                target = self._target_brightness
            due = (time.time() - self._last_send_time) >= SEND_INTERVAL
            if target is None or target == last_sent or not due:
                continue

            self._last_send_time = time.time()
            last_sent = target
            if self.demo_mode:
                print(f"[lights] brightness -> {target}%")
            else:
                scaled = round(target / 100 * self._brightness_scale)
                self._send(_make_packet(0x04, [scaled]))


async def _scan():
    from bleak import BleakScanner
    print(f"Scanning for {SCAN_TIMEOUT:.0f} seconds...")
    devices = await BleakScanner.discover(timeout=SCAN_TIMEOUT)
    if not devices:
        print("No BLE devices found. Is Bluetooth on?")
        return
    for device in devices:
        print(f"  {device.address}   {device.name or '(unnamed)'}")


def _command_line_test():
    import argparse

    parser = argparse.ArgumentParser(description="Test Govee BLE control")
    parser.add_argument("--scan", action="store_true")
    parser.add_argument("--on", action="store_true")
    parser.add_argument("--off", action="store_true")
    parser.add_argument("--toggle", action="store_true")
    parser.add_argument("--brightness", type=int)
    parser.add_argument("--color", nargs=3, type=int, metavar=("R", "G", "B"))
    args = parser.parse_args()

    if args.scan:
        asyncio.run(_scan())
        return

    lights = GoveeLights()
    if lights.demo_mode:
        print("(demo mode - nothing real will change)")

    if args.on:
        lights.power_on_light()
    if args.off:
        lights.power_off_light()
    if args.toggle:
        lights.toggle_power()
    if args.brightness is not None:
        lights.set_brightness(args.brightness)
    if args.color is not None:
        lights.set_color(*args.color)
    if (args.on or args.off or args.toggle
            or args.brightness is not None or args.color is not None):
        time.sleep(1.5)
        lights.disconnect()
        print("Done.")


if __name__ == "__main__":
    _command_line_test()
