package cn.szu.badminton.remote

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.drawable.AdaptiveIconDrawable
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.*
import org.junit.Test
import java.io.File

/** 校验实际安装包资源，不连接学校或平台。 */
class BrandingTest {
    @Test fun installedAppUsesUnifiedBrandAndAdaptiveLauncherIcon() {
        val app=InstrumentationRegistry.getInstrumentation().targetContext
        assertEquals("深羽有约",app.applicationInfo.loadLabel(app.packageManager).toString())
        assertEquals("深大羽毛球智能预约助手",app.getString(R.string.brand_subtitle))
        assertEquals("好场不再错过",app.getString(R.string.brand_slogan))
        assertTrue(app.applicationInfo.icon!=0)
        val drawable=app.packageManager.getApplicationIcon(app.packageName)
        assertTrue(drawable is AdaptiveIconDrawable)
        val bitmap=Bitmap.createBitmap(512,512,Bitmap.Config.ARGB_8888)
        drawable.setBounds(0,0,512,512);drawable.draw(Canvas(bitmap))
        val folder=File(app.filesDir,"test-screenshots").apply {mkdirs()}
        File(folder,"brand-launcher-icon.png").outputStream().use {bitmap.compress(Bitmap.CompressFormat.PNG,100,it)}
    }
}
