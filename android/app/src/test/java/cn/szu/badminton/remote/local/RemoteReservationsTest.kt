package cn.szu.badminton.remote.local
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class RemoteReservationsTest {
    @Test fun previousTerminalTaskCannotClearANewUnconfirmedRequest() {
        val guard=RemoteReservations();guard.request("new-request")
        guard.observe(JSONObject().put("request_id","old-request").put("state","completed"))
        assertTrue(guard.blocked())
        val restored=RemoteReservations(guard.json())
        restored.observe(JSONObject().put("request_id","new-request").put("state","running"));assertTrue(restored.blocked())
        restored.observe(JSONObject().put("request_id","new-request").put("state","stopped"));assertFalse(restored.blocked())
    }
    @Test fun independentRemoteRequestsOnlyReleaseTheirOwnReservation() {
        val guard=RemoteReservations();guard.request("a");guard.request("b");guard.reject("a");assertTrue(guard.blocked())
        guard.observe(JSONObject().put("request_id","b").put("state","unknown-future-state"));assertTrue(guard.blocked())
        guard.observe(JSONObject().put("request_id","b").put("state","failed"));assertFalse(guard.blocked())
    }
}
