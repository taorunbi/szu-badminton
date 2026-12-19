package cn.szu.badminton.remote

import org.junit.Assert.*
import org.junit.Test

class ProtocolTest {
    @Test fun onlyFixedHttpsRootIsAccepted() {
        assertEquals("https://assigned.ngrok-free.app", Protocol.baseUrl("https://assigned.ngrok-free.app/"))
        for (url in listOf("http://assigned.ngrok-free.app", "https://evil.test", "https://a.ngrok-free.app/path", "https://user@a.ngrok-free.app")) {
            assertNull(Protocol.baseUrl(url))
        }
    }
    @Test fun unavailableExpiredAndCooldownDisablePairing() {
        assertFalse(Protocol.canPair(false, 120, 0, 100))
        assertFalse(Protocol.canPair(true, 100, 0, 100))
        assertFalse(Protocol.canPair(true, 200, 110, 100))
        assertTrue(Protocol.canPair(true, 200, 100, 100))
    }
    @Test fun remainingTimeNeverMeansReleased() {
        assertEquals("支付时限已到，等待学校核验", Protocol.paymentText(0))
        assertEquals("45:00", Protocol.paymentText(2700))
        assertEquals("01:01", Protocol.paymentText(61))
        assertEquals("2026-11-14 00:05:54",Protocol.paymentDeadlineText("2026-11-13T16:05:54Z"))
        assertEquals("2026-11-14 00:05:54",Protocol.paymentDeadlineText("2026-11-14T00:05:54+08:00"))
    }
}
