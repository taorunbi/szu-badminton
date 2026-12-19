package cn.szu.badminton.remote

import org.json.JSONObject

/** 界面共用的控制合同；Windows和手机执行器各自持有任务，不复制界面策略。 */
interface BookingControls {
    suspend fun saveAwait(booking: JSONObject, expectedRevision: Int): Boolean
    fun move(court: String, group: String, index: Int)
    fun start(expectedRevision: Int)
    fun stop()
    fun payment(id: String)
    fun decide(id: String, answer: Boolean)
    fun acknowledgeReview() {}
}
