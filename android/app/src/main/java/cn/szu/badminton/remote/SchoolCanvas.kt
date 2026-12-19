package cn.szu.badminton.remote

import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.RectF
import android.text.Editable
import android.text.InputType
import android.text.TextWatcher
import android.view.MotionEvent
import android.view.View
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputMethodManager
import android.widget.EditText
import android.widget.FrameLayout
import kotlinx.coroutines.*
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import org.json.JSONArray
import org.json.JSONObject

/** 只呈现主机受限认证页；原生键盘直接编辑真实焦点，不另建学校登录表单。 */
class SchoolCanvas(context:Context,private val model:RemoteModel) : FrameLayout(context) {
    private var frame=JSONObject()
    private var bitmap:Bitmap?=null
    private var scope=CoroutineScope(SupervisorJob()+Dispatchers.Main)
    private val mutex=Mutex()
    private var typing:Job?=null
    private var sequence=0L
    private var field=""
    private var position=-1
    private var silent=false
    private var edited=false
    private val editor=EditText(context).apply {
        alpha=0f;isSingleLine=true;importantForAutofill=View.IMPORTANT_FOR_AUTOFILL_NO_EXCLUDE_DESCENDANTS
        imeOptions=EditorInfo.IME_ACTION_GO or EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING
    }
    var onError:(String)->Unit={}
    private val surface=object:View(context) {
        val paint=Paint(Paint.ANTI_ALIAS_FLAG)
        var points=ArrayList<Pair<Float,Float>>()
        override fun onDraw(canvas:Canvas) {
            super.onDraw(canvas)
            bitmap?.let { canvas.drawBitmap(it,null,RectF(0f,0f,width.toFloat(),height.toFloat()),paint) }
            val focus=frame.optJSONObject("focused")
            val box=focus?.optJSONObject("box")
            if(box!=null && editor.text.isNotEmpty()) {
                val scale=width.toFloat()/frame.optInt("width",390)
                paint.color=android.graphics.Color.rgb(25,45,48);paint.textSize=14*scale
                val text=if(focus.optBoolean("password")) "•".repeat(editor.text.length.coerceAtMost(30)) else editor.text.toString()
                canvas.drawText(text.take(40),(box.optDouble("x").toFloat()+10)*scale,(box.optDouble("y").toFloat()+box.optDouble("height").toFloat()/2+5)*scale,paint)
            }
        }
        override fun onTouchEvent(event:MotionEvent):Boolean {
            val sx=frame.optInt("width",390).toFloat()/width.coerceAtLeast(1)
            val sy=frame.optInt("height",844).toFloat()/height.coerceAtLeast(1)
            val p=Pair((event.x*sx).coerceIn(0f,frame.optInt("width",390)-1f),(event.y*sy).coerceIn(0f,frame.optInt("height",844)-1f))
            when(event.actionMasked) {
                MotionEvent.ACTION_DOWN -> { points=arrayListOf(p);parent.requestDisallowInterceptTouchEvent(true) }
                MotionEvent.ACTION_MOVE -> if(points.size<29) points.add(p)
                MotionEvent.ACTION_UP -> {
                    points.add(p);parent.requestDisallowInterceptTouchEvent(false)
                    val track=points.toList();val first=track.first();val last=track.last()
                    val dragged=kotlin.math.abs(last.first-first.first)+kotlin.math.abs(last.second-first.second)>10
                    operate {
                        if(dragged) JSONObject().put("kind","drag").put("points",JSONArray().also { a -> track.forEach { a.put(JSONArray().put(it.first).put(it.second)) } })
                        else JSONObject().put("kind","click").put("x",p.first).put("y",p.second)
                    }
                }
                MotionEvent.ACTION_CANCEL -> parent.requestDisallowInterceptTouchEvent(false)
            }
            return true
        }
    }
    init {
        addView(surface,LayoutParams(LayoutParams.MATCH_PARENT,LayoutParams.MATCH_PARENT))
        addView(editor,LayoutParams(1,1))
        editor.addTextChangedListener(object:TextWatcher {
            override fun beforeTextChanged(s:CharSequence?,start:Int,count:Int,after:Int) {}
            override fun onTextChanged(s:CharSequence?,start:Int,before:Int,count:Int) {
                surface.invalidate()
                if(!silent) { edited=true;typing?.cancel();typing=scope.launch { delay(180);safely { mutex.withLock { flush() } } } }
            }
            override fun afterTextChanged(s:Editable?) {}
        })
        editor.setOnEditorActionListener { _,_,_ -> operate { JSONObject().put("kind","key").put("key","Enter") };true }
    }
    private suspend fun flush() {
        if(field.isBlank() || !edited) return
        val text=editor.text.toString()
        model.schoolAction(JSONObject().put("kind","replace").put("field",field).put("value",text).put("seq",++sequence).put("revision",frame.optString("revision")))
        if(editor.text.toString()==text) edited=false
    }
    private suspend fun safely(block:suspend()->Unit) {
        try { block() } catch(e:CancellationException) { throw e } catch(_:Exception) { onError("学校画面暂未同步，请刷新后重试；输入不会记录到日志") }
    }
    private fun operate(action:()->JSONObject) {
        typing?.cancel()
        scope.launch { safely { mutex.withLock {
            try { flush() } catch(e:CancellationException) { throw e } catch(_:Exception) {
                edited=false;position=-1;applyFrame(model.schoolFrame());onError("页面已变化，未重放旧输入；请在当前学校页面重新输入");return@withLock
            }
            model.schoolAction(action().put("revision",frame.optString("revision")))
            delay(300);applyFrame(model.schoolFrame())
        } } }
    }
    fun refresh() { typing?.cancel();scope.launch { safely { mutex.withLock {
        try { flush() } catch(e:CancellationException) { throw e } catch(_:Exception) { edited=false;position=-1;onError("旧输入未同步，请在新画面重新输入") }
        applyFrame(model.schoolFrame())
    } } } }
    fun scroll(down:Boolean) = operate { JSONObject().put("kind","scroll").put("direction",if(down) "down" else "up") }
    fun applyFrame(value:JSONObject) {
        val image=value.optString("image")
        if(image.isBlank()) return
        frame=value
        scope.launch {
            val decoded=model.client.image(image)
            val previous=bitmap;bitmap=decoded;surface.invalidate();previous?.recycle()
            val focus=value.optJSONObject("focused")
            field=focus?.optString("id").orEmpty()
            if(field.isNotBlank()) {
                val pos=focus!!.optInt("position",-1)
                silent=true
                if(pos!=position) { editor.setText("");edited=false;position=pos }
                editor.inputType=InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS or
                    if(focus.optBoolean("password")) InputType.TYPE_TEXT_VARIATION_PASSWORD else InputType.TYPE_TEXT_VARIATION_NORMAL
                silent=false
                editor.requestFocus();(context.getSystemService(Context.INPUT_METHOD_SERVICE) as InputMethodManager).showSoftInput(editor,InputMethodManager.SHOW_IMPLICIT)
            } else {
                position=-1;edited=false;silent=true;editor.setText("");silent=false
                (context.getSystemService(Context.INPUT_METHOD_SERVICE) as InputMethodManager).hideSoftInputFromWindow(editor.windowToken,0)
            }
        }
    }
    override fun onDetachedFromWindow() { typing?.cancel();scope.cancel();silent=true;editor.setText("");bitmap?.recycle();bitmap=null;super.onDetachedFromWindow() }
}
