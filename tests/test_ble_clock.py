from __future__ import annotations

import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import Mock, patch

from pixelbar import ble_clock as ble


class ProtocolTests(unittest.TestCase):
    def test_time_formats_and_no_format_change(self) -> None:
        now = datetime(2026, 12, 15, 12, 34, 56, tzinfo=timezone.utc)
        self.assertEqual(int(now.timestamp()).to_bytes(4, "big"), ble._clock_payload(bytes(20) + b"\x20", now))
        self.assertEqual(bytes([12, 34, 56, 0, 1]), ble._clock_payload(bytes(21) + b"\x01", now))
        self.assertEqual(
            bytes([0x07, 0xEA, 12, 15, 0, 34, 56, 0, 0]),
            ble._clock_payload(bytes(26) + b"\x08", now.replace(hour=0)),
        )
        with self.assertRaises(ble.ClockError):
            ble._clock_payload(bytes(27), now)

    def test_only_complete_matching_valid_reply_is_accepted(self) -> None:
        self.assertEqual(bytes.fromhex("aa ec d8 00 00 6e"), ble._packet(0xD8))
        # Echo, wrong opcode, bad checksum, then a split valid ACK.
        data = bytearray.fromhex("aa ec 77 00 00 0d bb ec d8 00 00 7f cc ec 77 00 01 01 00 cc ec 77 00 01")
        self.assertIsNone(ble._reply(data, 0x77))
        data.extend(bytes.fromhex("01 31"))
        self.assertEqual(b"\x01", ble._reply(data, 0x77))


def response(command: int, payload: bytes) -> bytes:
    data = bytes([0xBB, 0xEC, command, 0, len(payload)]) + payload
    return data + bytes([sum(data) % 256])


class BluetoothTests(unittest.IsolatedAsyncioTestCase):
    async def test_scan_selects_matching_audio_address_only_and_stops(self) -> None:
        address = bytes.fromhex("112233445566")
        watcher = Mock()

        def received(callback):
            for company, data, radio in [(0x07E0, bytes(6), 1), (0, address, 2), (0x07E0, address, 3)]:
                item = SimpleNamespace(company_id=company, data=data + b"\x02\x00")
                callback(None, SimpleNamespace(
                    advertisement=SimpleNamespace(manufacturer_data=[item]),
                    bluetooth_address=radio, bluetooth_address_type=0,
                ))
            return 123

        watcher.add_received.side_effect = received
        with patch.object(ble, "BluetoothLEAdvertisementWatcher", return_value=watcher):
            self.assertEqual((3, 0), await ble._scan(address))
        watcher.remove_received.assert_called_once_with(123)
        watcher.stop.assert_called_once()

    async def exchange(self, features: bytes, *acks: int) -> datetime:
        rx = Mock()
        tx = Mock(characteristic_properties=ble.Properties.WRITE_WITHOUT_RESPONSE)
        self.sent = []
        replies = iter([response(0xD8, features)] + [response(0x77, bytes([n])) for n in acks])

        async def subscribe(mode):
            self.assertEqual(ble.Subscription.NOTIFY, mode)
            return ble.GattCommunicationStatus.SUCCESS

        async def write(buffer, option):
            self.sent.append(bytes(buffer))
            reply = next(replies)
            callback = rx.add_value_changed.call_args.args[0]
            for part in (reply[:5], reply[5:]):
                callback(None, SimpleNamespace(characteristic_value=part))
            return ble.GattCommunicationStatus.SUCCESS

        rx.write_client_characteristic_configuration_descriptor_async = subscribe
        tx.write_value_with_option_async = write
        try:
            return await ble._calibrate(rx, tx)
        finally:
            rx.remove_value_changed.assert_called_once_with(rx.add_value_changed.return_value)

    async def test_resamples_on_request_and_requires_ack(self) -> None:
        features = bytes(21) + b"\x01"
        sent = await self.exchange(features, 2, 1)
        self.assertEqual([0xD8, 0x77, 0x77], [frame[2] for frame in self.sent])
        self.assertEqual(ble._packet(0x77, ble._clock_payload(features, sent)), self.sent[-1])
        with self.assertRaises(ble.ClockError):
            await self.exchange(features, 0)
        with self.assertRaises(ble.ClockError):
            await self.exchange(features, 2, 2)

    async def test_unsupported_firmware_never_receives_clock_write(self) -> None:
        with self.assertRaises(ble.ClockError):
            await self.exchange(bytes(27))
        self.assertEqual([ble._packet(0xD8)], self.sent)
