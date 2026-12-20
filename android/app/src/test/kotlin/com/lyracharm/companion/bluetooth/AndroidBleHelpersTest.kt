package com.lyracharm.companion.bluetooth

import com.lyracharm.companion.protocol.LyraMode
import com.lyracharm.companion.protocol.LyraProtocol
import com.lyracharm.companion.protocol.LyraResponse
import com.lyracharm.companion.protocol.LyraStatus
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.runTest
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.UUID
import java.util.concurrent.atomic.AtomicInteger

class AndroidBleHelpersTest {

    @Test
    fun duplicateConnectScanGuardPreventsConcurrentStartScanAndStopsFirst() = runTest {
        val events = mutableListOf<String>()
        val startCount = AtomicInteger(0)
        var state = ConnectionState.DISCONNECTED
        val controller = BleScanController(preScanDelayMs = 150L, retryDelayMs = 250L)

        // Fire two concurrent connect/scan requests (like switching transport + permission callback)
        val results = listOf(
            async {
                controller.beginScan(
                    currentState = { state },
                    onPrepareScanning = {
                        events.add("prepare")
                        state = ConnectionState.SCANNING
                    },
                    onStopScan = { events.add("stop") },
                    onStartScan = {
                        events.add("start")
                        startCount.incrementAndGet()
                    }
                )
            },
            async {
                controller.beginScan(
                    currentState = { state },
                    onPrepareScanning = {
                        events.add("prepare-dup")
                        state = ConnectionState.SCANNING
                    },
                    onStopScan = { events.add("stop-dup") },
                    onStartScan = {
                        events.add("start-dup")
                        startCount.incrementAndGet()
                    }
                )
            }
        ).awaitAll()

        assertEquals(1, startCount.get())
        assertTrue(results.contains(ScanStartOutcome.STARTED))
        assertTrue(results.contains(ScanStartOutcome.ALREADY_SCANNING))
        assertEquals(listOf("stop", "prepare", "start"), events)
        assertTrue(controller.isScanning)

        // Duplicate scan-result match only fires once
        var stops = 0
        assertTrue(controller.markFoundAndStop { stops++ })
        assertFalse(controller.markFoundAndStop { stops++ })
        assertEquals(1, stops)
        assertFalse(controller.isScanning)
    }

    @Test
    fun scanFailedAlreadyStartedRetriesOnceAfterStopAndDelayWithoutError() = runTest {
        val events = mutableListOf<String>()
        val controller = BleScanController(preScanDelayMs = 150L, retryDelayMs = 250L)

        var state = ConnectionState.DISCONNECTED
        val initial = controller.beginScan(
            currentState = { state },
            onPrepareScanning = { state = ConnectionState.SCANNING },
            onStopScan = { events.add("stop-initial") },
            onStartScan = { events.add("start-initial") }
        )
        assertEquals(ScanStartOutcome.STARTED, initial)

        // First SCAN_FAILED_ALREADY_STARTED (code 1) retries once cleanly
        val firstFailure = controller.handleScanFailed(
            errorCode = BleScanController.SCAN_FAILED_ALREADY_STARTED_CODE,
            onStopScan = { events.add("stop-retry") },
            onStartScan = { events.add("start-retry") }
        )
        assertEquals(ScanFailureOutcome.RETRIED, firstFailure)
        assertTrue(controller.isScanning)
        assertEquals(
            listOf("stop-initial", "start-initial", "stop-retry", "start-retry"),
            events
        )

        // A second SCAN_FAILED_ALREADY_STARTED fails cleanly rather than infinite looping
        val secondFailure = controller.handleScanFailed(
            errorCode = BleScanController.SCAN_FAILED_ALREADY_STARTED_CODE,
            onStopScan = { events.add("stop-should-not-run") },
            onStartScan = { events.add("start-should-not-run") }
        )
        assertEquals(ScanFailureOutcome.FAILED, secondFailure)
        assertFalse(controller.isScanning)

        // Non-code-1 error fails immediately
        val otherError = controller.handleScanFailed(
            errorCode = 2,
            onStopScan = {},
            onStartScan = {}
        )
        assertEquals(ScanFailureOutcome.FAILED, otherError)
    }

    @Test
    fun unfilteredDeviceMatcherMatchesServiceUuidExactNameAndLyraSubstring() {
        assertTrue(BleDeviceMatcher.matches(null, listOf(LyraProtocol.SERVICE_UUID)))
        assertTrue(BleDeviceMatcher.matches("Lyra-Charm", emptyList()))
        assertTrue(BleDeviceMatcher.matches("lyra-charm", emptyList()))
        assertTrue(BleDeviceMatcher.matches("My Lyra S3 Dev", emptyList()))
        assertFalse(BleDeviceMatcher.matches("Pixel Watch 4", listOf(UUID.randomUUID())))
        assertFalse(BleDeviceMatcher.matches("", emptyList()))
    }

    @Test
    fun chunkedMultiPacketNdjsonReassembles180ByteBleNotificationsAndUtf8() {
        val reassembler = NdjsonLineReassembler()

        // ~480+ byte realistic status JSON with multi-byte UTF-8 character in SSID
        val fullStatus = LyraStatus(
            deviceName = "Lyra-Charm",
            firmwareVersion = "0.2.0-lyra",
            batteryPct = 97,
            charging = true,
            voltageMv = 4166,
            activeMode = LyraMode.ANTIGRAVITY.wireValue,
            sleeping = false,
            idleSec = 4,
            sleepTimeoutSec = 150,
            cardTimeoutSec = 8,
            brightnessPct = 88,
            fontStyle = "rounded",
            micReady = true,
            speakerReady = true,
            wifiConnected = true,
            activeSsid = "Café-Lyra-WiFi-Long-Name-5GHz",
            rssi = -59,
            savedWifiCount = 6
        )
        val statusWire = LyraProtocol.encodeStatus(fullStatus)
        val wifiWire = """{"type":"wifi_list","active_ssid":"Home-WiFi","networks":[{"ssid":"Home-WiFi","connected":true,"rssi":-61},{"ssid":"Pixel-Hotspot","connected":false,"rssi":-72}]}""" + "\n"
        val combinedBytes = (statusWire + wifiWire).toByteArray(Charsets.UTF_8)

        // Slice into <= 180-byte chunks just like ESP32 NimBLE sendTelemetry()
        val frames = mutableListOf<String>()
        var offset = 0
        while (offset < combinedBytes.size) {
            val end = minOf(combinedBytes.size, offset + 180)
            val chunk = combinedBytes.copyOfRange(offset, end)
            frames.addAll(reassembler.append(chunk))
            offset = end
        }

        assertEquals(2, frames.size)

        val decodedStatus = LyraProtocol.decodeResponse(frames[0])
        assertTrue(decodedStatus is LyraResponse.Status)
        val status = (decodedStatus as LyraResponse.Status).status
        assertEquals(97, status.batteryPct)
        assertEquals(4166, status.voltageMv)
        assertEquals(LyraMode.ANTIGRAVITY, status.modeEnum)
        assertEquals("Café-Lyra-WiFi-Long-Name-5GHz", status.activeSsid)
        assertEquals(6, status.savedWifiCount)

        val decodedWifi = LyraProtocol.decodeResponse(frames[1])
        assertTrue(decodedWifi is LyraResponse.WifiList)
        val networks = (decodedWifi as LyraResponse.WifiList).networks
        assertEquals(2, networks.size)
        assertEquals("Home-WiFi", networks[0].ssid)
        assertTrue(networks[0].connected)
    }

    @Test
    fun gattWriteQueueSerializesDescriptorWriteBeforeCharacteristicWrites() = runTest {
        val queue = GattWriteQueue(opTimeoutMs = 2_000L)
        val order = mutableListOf<String>()

        val job1 = launch {
            val ok = queue.enqueueDescriptorWrite {
                order.add("cccd-start")
                true
            }
            assertTrue(ok)
            order.add("cccd-done")
        }

        val job2 = launch {
            delay(10)
            val ok = queue.enqueueCharacteristicWrite {
                order.add("get_status-start")
                true
            }
            assertTrue(ok)
            order.add("get_status-done")
        }

        val job3 = launch {
            delay(20)
            val ok = queue.enqueueCharacteristicWrite {
                order.add("wifi_list-start")
                true
            }
            assertTrue(ok)
            order.add("wifi_list-done")
        }

        // Complete descriptor write first -> only now may get_status begin
        delay(30)
        assertEquals(listOf("cccd-start"), order)
        queue.onDescriptorWrite(GattWriteQueue.GATT_SUCCESS_CODE)

        delay(30)
        assertEquals(listOf("cccd-start", "cccd-done", "get_status-start"), order)
        queue.onCharacteristicWrite(GattWriteQueue.GATT_SUCCESS_CODE)

        delay(30)
        assertEquals(
            listOf("cccd-start", "cccd-done", "get_status-start", "get_status-done", "wifi_list-start"),
            order
        )
        queue.onCharacteristicWrite(GattWriteQueue.GATT_SUCCESS_CODE)

        job1.join()
        job2.join()
        job3.join()

        assertEquals(
            listOf(
                "cccd-start",
                "cccd-done",
                "get_status-start",
                "get_status-done",
                "wifi_list-start",
                "wifi_list-done"
            ),
            order
        )
    }

    @Test
    fun framedAudioReassemblerHandlesOutOfOrderDropsSelectiveRetransmitAndRejectsBadFrames() {
        val totalBytes = 2500
        val chunkSize = 440
        val payload = ByteArray(totalBytes) { i -> ((i * 31 + 7) and 0xFF).toByte() }
        val expectedChunks = (totalBytes + chunkSize - 1) / chunkSize // 6 chunks

        val reassembler = BleFramedAudioReassembler(
            reqId = 42,
            expectedBytes = totalBytes,
            expectedChunks = expectedChunks,
            chunkSize = chunkSize
        )

        fun frameFor(seq: Int): ByteArray {
            val start = seq * chunkSize
            val end = minOf(totalBytes, start + chunkSize)
            return BleFramedAudioReassembler.buildFrame(42, seq, payload.copyOfRange(start, end))
        }

        // Wrong req_id, out-of-range seq, and truncated frames are rejected cleanly
        assertFalse(reassembler.acceptFrame(BleFramedAudioReassembler.buildFrame(99, 0, byteArrayOf(1, 2, 3))))
        assertFalse(reassembler.acceptFrame(BleFramedAudioReassembler.buildFrame(42, expectedChunks, byteArrayOf(1, 2))))
        assertFalse(reassembler.acceptFrame(byteArrayOf(42, 0, 0)))
        assertEquals(0, reassembler.receivedChunkCount())

        // Deliver window out of order with chunks 1 and 4 dropped
        assertTrue(reassembler.acceptFrame(frameFor(0)))
        assertTrue(reassembler.acceptFrame(frameFor(3)))
        assertTrue(reassembler.acceptFrame(frameFor(2)))
        assertTrue(reassembler.acceptFrame(frameFor(5)))

        assertEquals(listOf(1, 4), reassembler.missingInRange(6))
        assertEquals(1, reassembler.contiguousNextSeq())
        // Incomplete -> assembleIfComplete MUST return null!
        assertNull(reassembler.assembleIfComplete())

        // Retransmit only missing chunks 1 and 4
        assertTrue(reassembler.acceptFrame(frameFor(4)))
        assertEquals(listOf(1), reassembler.missingInRange(6))
        assertTrue(reassembler.acceptFrame(frameFor(1)))

        assertTrue(reassembler.missingInRange(6).isEmpty())
        assertEquals(expectedChunks, reassembler.contiguousNextSeq())

        val assembled = reassembler.assembleIfComplete()
        assertNotNull(assembled)
        assertArrayEquals(payload, assembled)

        // Truncated expectedBytes mismatch must also return null
        val badLengthReassembler = BleFramedAudioReassembler(
            reqId = 7,
            expectedBytes = 20,
            expectedChunks = 1,
            chunkSize = 440
        )
        assertTrue(badLengthReassembler.acceptFrame(BleFramedAudioReassembler.buildFrame(7, 0, ByteArray(10))))
        assertNull(badLengthReassembler.assembleIfComplete())
    }
}
