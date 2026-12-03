package com.zhiqiu.voice.audio

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** BT 通信设备在场时的裁决：媒体档也必须升双工；有 BT 时禁止强制免提。 */
class AudioRouteResolveTest {

    @Test
    fun bluetoothOverridesMediaToDuplexVoice() {
        val plan = AudioRoutePlan.from("media", forceAec = true)
        val intent = AudioRouteResolve.resolve(plan, bluetoothCommAvailable = true)
        assertTrue(intent.inCommunicationMode)
        assertFalse(intent.forceSpeakerphone)
        assertTrue(intent.preferBluetoothComm)
        assertEquals(PlaybackUsage.VOICE_COMMUNICATION, intent.playbackUsage)
        assertTrue(intent.forceAec)
    }

    @Test
    fun bluetoothOverridesCommSpeakerSpeakerphone() {
        val plan = AudioRoutePlan.from("comm_speaker", forceAec = true)
        val intent = AudioRouteResolve.resolve(plan, bluetoothCommAvailable = true)
        assertTrue(intent.inCommunicationMode)
        assertFalse("BT 下免提会顶掉 Hands-Free", intent.forceSpeakerphone)
        assertTrue(intent.preferBluetoothComm)
        assertEquals(PlaybackUsage.VOICE_COMMUNICATION, intent.playbackUsage)
    }

    @Test
    fun noBluetoothHonorsCommSpeaker() {
        val plan = AudioRoutePlan.from("comm_speaker", forceAec = true)
        val intent = AudioRouteResolve.resolve(plan, bluetoothCommAvailable = false)
        assertTrue(intent.inCommunicationMode)
        assertTrue(intent.forceSpeakerphone)
        assertFalse(intent.preferBluetoothComm)
        assertEquals(PlaybackUsage.MEDIA, intent.playbackUsage)
        assertTrue(intent.forceAec)
    }

    @Test
    fun noBluetoothMediaStaysMedia() {
        val plan = AudioRoutePlan.from("media", forceAec = false)
        val intent = AudioRouteResolve.resolve(plan, bluetoothCommAvailable = false)
        assertFalse(intent.inCommunicationMode)
        assertFalse(intent.forceSpeakerphone)
        assertFalse(intent.preferBluetoothComm)
        assertEquals(PlaybackUsage.MEDIA, intent.playbackUsage)
        assertFalse(intent.forceAec)
    }

    @Test
    fun noBluetoothCommNoSpeakerForce() {
        val plan = AudioRoutePlan.from("comm", forceAec = true)
        val intent = AudioRouteResolve.resolve(plan, bluetoothCommAvailable = false)
        assertTrue(intent.inCommunicationMode)
        assertFalse(intent.forceSpeakerphone)
        assertEquals(PlaybackUsage.MEDIA, intent.playbackUsage)
    }
}
