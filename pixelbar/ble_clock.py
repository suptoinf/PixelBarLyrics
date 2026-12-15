"""Halo PixelBar clock control over the speaker's separate Edifier BLE service."""

from __future__ import annotations

import asyncio
import ctypes
from contextlib import ExitStack
from ctypes import wintypes
from datetime import datetime
from uuid import UUID

from winrt.windows.devices.bluetooth import BluetoothAddressType, BluetoothLEDevice
from winrt.windows.devices.bluetooth.advertisement import (
    BluetoothLEAdvertisementWatcher,
    BluetoothLEScanningMode,
)
from winrt.windows.devices.bluetooth.genericattributeprofile import (
    GattCharacteristic,
    GattCharacteristicProperties as Properties,
    GattClientCharacteristicConfigurationDescriptorValue as Subscription,
    GattCommunicationStatus,
    GattWriteOption,
)
from winrt.windows.storage.streams import DataWriter


class ClockError(Exception):
    """A clock failure that can be shown to the user without affecting lyrics."""


class _Search(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD), ("authenticated", wintypes.BOOL),
        ("remembered", wintypes.BOOL), ("unknown", wintypes.BOOL),
        ("connected", wintypes.BOOL), ("inquiry", wintypes.BOOL),
        ("timeout", wintypes.BYTE), ("radio", wintypes.HANDLE),
    ]


class _Device(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD), ("address", ctypes.c_uint64), ("class_of_device", wintypes.DWORD),
        ("connected", wintypes.BOOL), ("remembered", wintypes.BOOL), ("authenticated", wintypes.BOOL),
        ("last_seen", wintypes.WORD * 8), ("last_used", wintypes.WORD * 8), ("name", wintypes.WCHAR * 248),
    ]


def connected_pixelbar() -> bytes | None:
    """Use Windows' existing Classic BT connections, without issuing an inquiry."""
    api = ctypes.WinDLL("bthprops.cpl", use_last_error=True)
    api.BluetoothFindFirstDevice.restype = wintypes.HANDLE
    api.BluetoothFindNextDevice.argtypes = (wintypes.HANDLE, ctypes.POINTER(_Device))
    api.BluetoothFindDeviceClose.argtypes = (wintypes.HANDLE,)
    search = _Search(size=ctypes.sizeof(_Search), connected=True)
    info = _Device(size=ctypes.sizeof(_Device))
    handle = api.BluetoothFindFirstDevice(ctypes.byref(search), ctypes.byref(info))
    if not handle:
        if ctypes.get_last_error() == 259:  # ERROR_NO_MORE_ITEMS
            return None
        raise ctypes.WinError(ctypes.get_last_error())
    addresses = set()
    try:
        while True:
            if (
                info.connected and info.authenticated
                and info.name.strip().casefold().endswith("halo pixelbar")
            ):
                addresses.add(info.address.to_bytes(6, "big"))
            if not api.BluetoothFindNextDevice(handle, ctypes.byref(info)):
                if ctypes.get_last_error() != 259:
                    raise ctypes.WinError(ctypes.get_last_error())
                break
    finally:
        api.BluetoothFindDeviceClose(handle)
    if len(addresses) > 1:
        raise ClockError("请只连接一台 Halo PixelBar")
    return next(iter(addresses), None)


async def _scan(address: bytes) -> tuple[int, BluetoothAddressType]:
    # "EDIFIER BLE" is shared by different products. The manufacturer field
    # carries the Classic address in network byte order, unlike the BLE address.
    loop = asyncio.get_running_loop()
    found = loop.create_future()
    watcher = BluetoothLEAdvertisementWatcher()
    watcher.scanning_mode = BluetoothLEScanningMode.ACTIVE

    def accept(result):
        if not found.done():
            found.set_result(result)

    def received(_sender, event):
        for item in event.advertisement.manufacturer_data:
            if item.company_id == 0x07E0 and bytes(item.data).startswith(address):
                loop.call_soon_threadsafe(accept, (event.bluetooth_address, event.bluetooth_address_type))

    token = watcher.add_received(received)
    try:
        watcher.start()
        return await asyncio.wait_for(found, timeout=10)
    except TimeoutError:
        raise ClockError("未发现音响的 BLE 广播，请关闭手机端连接后重试") from None
    finally:
        watcher.remove_received(token)
        watcher.stop()


def _packet(command: int, payload: bytes = b"") -> bytes:
    frame = bytes((0xAA, 0xEC, command)) + len(payload).to_bytes(2, "big") + payload
    return frame + bytes((sum(frame) & 0xFF,))


def _reply(buffer: bytearray, command: int) -> bytes | None:
    """Reassemble split notifications, rejecting echoes, other opcodes and bad checksums."""
    while len(buffer) >= 5:
        if buffer[0] not in (0xBB, 0xCC) or buffer[1] != 0xEC:
            del buffer[0]
            continue
        size = int.from_bytes(buffer[3:5], "big") + 6
        if size > 512:
            del buffer[0]
            continue
        if len(buffer) < size:
            return None
        frame = buffer[:size]
        del buffer[:size]
        if frame[2] == command and sum(frame[:-1]) & 0xFF == frame[-1]:
            return bytes(frame[5:-1])
    return None


def _clock_payload(features: bytes, now: datetime) -> bytes:
    # D8 flags select the 77 format. Zero preserves the user's 12/24-hour setting.
    if len(features) > 20 and features[20] & 0x20:
        return round(now.timestamp()).to_bytes(4, "big")
    clock = bytes((now.hour, now.minute, now.second, 0, int(now.hour >= 12)))
    if len(features) > 21 and features[21] & 1:
        return clock
    if len(features) > 26 and features[26] & 8:
        return now.year.to_bytes(2, "big") + bytes((now.month, now.day)) + clock
    raise ClockError("音响未报告支持的校时格式")


def _check(status: GattCommunicationStatus) -> None:
    if status != GattCommunicationStatus.SUCCESS:
        raise ClockError(f"蓝牙通信失败（{status.name}）")


async def _calibrate(rx: GattCharacteristic, tx: GattCharacteristic) -> datetime:
    loop = asyncio.get_running_loop()
    notifications = asyncio.Queue()
    option = (
        GattWriteOption.WRITE_WITHOUT_RESPONSE
        if tx.characteristic_properties & Properties.WRITE_WITHOUT_RESPONSE
        else GattWriteOption.WRITE_WITH_RESPONSE
    )

    def changed(_sender, event):
        loop.call_soon_threadsafe(notifications.put_nowait, bytes(event.characteristic_value))

    async def exchange(command: int, payload: bytes = b"") -> bytes:
        writer = DataWriter()
        writer.write_bytes(_packet(command, payload))
        _check(await tx.write_value_with_option_async(writer.detach_buffer(), option))
        buffer = bytearray()
        try:
            async with asyncio.timeout(3):
                while True:
                    buffer.extend(await notifications.get())
                    reply = _reply(buffer, command)
                    if reply is not None:
                        return reply
        except TimeoutError:
            raise ClockError(f"音响未确认指令 {command:02X}") from None

    token = rx.add_value_changed(changed)
    try:
        _check(await rx.write_client_characteristic_configuration_descriptor_async(Subscription.NOTIFY))
        features = await exchange(0xD8)
        for _ in range(2):
            now = datetime.now()
            ack = await exchange(0x77, _clock_payload(features, now))
            if ack == b"\x01":
                return now
            if ack != b"\x02":  # Speaker requests a fresh sample.
                break
        raise ClockError("音响未接受校时")
    finally:
        rx.remove_value_changed(token)


_RX = UUID("48090001-1a48-11e9-ab14-d663bd873d93")
_TX = UUID("48090002-1a48-11e9-ab14-d663bd873d93")


async def sync_clock(address: bytes) -> datetime:
    ble_address, kind = await _scan(address)
    async with asyncio.timeout(20):
        device = await BluetoothLEDevice.from_bluetooth_address_with_bluetooth_address_type_async(
            ble_address, kind
        )
        if device is None:
            raise ClockError("Windows 无法打开音响的 BLE 连接")
        with ExitStack() as stack:
            stack.callback(device.close)
            result = await device.get_gatt_services_async()
            _check(result.status)
            services = list(result.services)
            for service in services:
                stack.callback(service.close)
            for service in services:
                if not str(service.uuid).endswith("-1a48-11e9-ab14-d663bd873d93"):
                    continue
                result = await service.get_characteristics_async()
                _check(result.status)
                chars = {c.uuid: c for c in result.characteristics}
                if _RX in chars and _TX in chars:
                    return await _calibrate(chars[_RX], chars[_TX])
            raise ClockError("未找到音响的校时服务")
