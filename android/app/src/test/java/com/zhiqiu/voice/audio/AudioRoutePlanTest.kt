package com.zhiqiu.voice.audio

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/** 三档音频通道：认不出的值必须回默认档（配置坏掉也不能改变现状）。 */
class AudioRoutePlanTest {

    @Test
    fun unknownOrBlankFallsBackToMedia() {
        assertEquals(AudioChannel.MEDIA, AudioChannel.fromKey(null))
        assertEquals(AudioChannel.MEDIA, AudioChannel.fromKey(""))
        assertEquals(AudioChannel.MEDIA, AudioChannel.fromKey("voice"))
    }

    @Test
    fun threeKeysRoundTrip() {
        AudioChannel.entries.forEach {
            assertEquals(it, AudioChannel.fromKey(it.key))
        }
    }

    @Test
    fun defaultPlanIsMediaAndAecOff() {
        val plan = AudioRoutePlan()
        assertEquals(AudioChannel.MEDIA, plan.channel)
        assertFalse(plan.forceAec)
    }

    @Test
    fun nullKeyKeepsAecFlag() {
        val plan = AudioRoutePlan.from(null, forceAec = true)
        assertEquals(AudioChannel.MEDIA, plan.channel)
        assertTrue(plan.forceAec)
    }

    @Test
    fun mediaKeepsNormalModeAndNoSpeakerForce() {
        val plan = AudioRoutePlan.from("media", forceAec = false)
        assertFalse(plan.channel.inCommunicationMode)
        assertFalse(plan.channel.forceSpeakerphone)
        assertFalse(plan.forceAec)
    }

    @Test
    fun commSwitchesModeOnly() {
        val plan = AudioRoutePlan.from("comm", forceAec = true)
        assertTrue(plan.channel.inCommunicationMode)
        assertFalse(plan.channel.forceSpeakerphone)
        assertTrue(plan.forceAec)
    }

    @Test
    fun commSpeakerForcesSpeakerphone() {
        val plan = AudioRoutePlan.from("comm_speaker", forceAec = false)
        assertTrue(plan.channel.inCommunicationMode)
        assertTrue(plan.channel.forceSpeakerphone)
    }
}
