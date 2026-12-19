"""统一原创矢量标志：同一组路径输出SVG与Android自适应前景，不依赖字体。"""
from pathlib import Path
from xml.sax.saxutils import escape

ROOT=Path(__file__).resolve().parents[1]
PATHS=[
 ('#73DCC8','M28,57 C23,42 31,28 43,23',None,2.2),
 ('#FFFFFF','M49,51 L35,34 Q32,30 36,27 Q39,25 42,29 L55,48 Z',None,None),
 ('#B7F4E7','M52,49 L44,29 Q43,25 47,24 Q51,23 53,28 L59,48 Z',None,None),
 ('#FFFFFF','M57,49 L55,28 Q55,24 59,24 Q64,24 64,29 L63,51 Z',None,None),
 ('#D7FAF1','M61,51 L65,31 Q66,27 70,29 Q74,31 72,36 L65,54 Z',None,None),
 ('#FFFFFF','M49,52 L62,49 L66,58 Q66,64 60,66 Q54,67 52,62 Z',None,None),
 ('#56CDB6','M50,53 L63,50',None,2.4),
 ('#FFFFFF','M46,70 C43,68 37,69 37,72 C37,75 46,72 46,76 C46,80 39,81 36,78',None,2.8),
 ('#FFFFFF','M51,70 L60,70 L51,79 L61,79',None,2.8),
 ('#FFFFFF','M66,70 L66,76 C66,81 75,81 75,76 L75,70',None,2.8),
]

def generate():
    res=ROOT/'android/app/src/main/res'
    for folder in ('drawable','mipmap-anydpi-v26','mipmap-anydpi-v33','values','values-v31'):(res/folder).mkdir(parents=True,exist_ok=True)
    svg=['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 108 108" role="img" aria-label="深羽有约：羽毛球与szu标志">','<rect width="108" height="108" rx="24" fill="#0F766E"/>']
    vector=['<vector xmlns:android="http://schemas.android.com/apk/res/android" android:width="108dp" android:height="108dp" android:viewportWidth="108" android:viewportHeight="108">']
    for color,path,_,width in PATHS:
        if width:
            svg.append(f'<path d="{path}" fill="none" stroke="{color}" stroke-width="{width}" stroke-linecap="round" stroke-linejoin="round"/>')
            vector.append(f'<path android:pathData="{path}" android:fillColor="#00000000" android:strokeColor="{color}" android:strokeWidth="{width}" android:strokeLineCap="round" android:strokeLineJoin="round"/>')
        else:
            svg.append(f'<path d="{path}" fill="{color}"/>')
            vector.append(f'<path android:pathData="{path}" android:fillColor="{color}"/>')
    svg.append('</svg>');vector.append('</vector>')
    (ROOT/'branding/mark.svg').write_text('\n'.join(svg),encoding='utf-8')
    (res/'drawable/brand_foreground.xml').write_text('\n'.join(vector),encoding='utf-8')
    for v in ('v26','v33'):
        adaptive='<adaptive-icon xmlns:android="http://schemas.android.com/apk/res/android"><background android:drawable="@color/brand_teal"/><foreground android:drawable="@drawable/brand_foreground"/>'
        if v=='v33':adaptive+='<monochrome android:drawable="@drawable/brand_foreground"/>'
        adaptive+='</adaptive-icon>'
        for name in ('ic_launcher','ic_launcher_round'):(res/f'mipmap-anydpi-{v}'/f'{name}.xml').write_text(adaptive,encoding='utf-8')
    (res/'values/brand.xml').write_text('''<resources>
<string name="app_name">深羽有约</string>
<string name="brand_subtitle">深大羽毛球智能预约助手</string>
<string name="brand_slogan">好场不再错过</string>
<color name="brand_teal">#0F766E</color><color name="brand_background">#F2F7F6</color>
<style name="Theme.Shenyu.Base" parent="android:style/Theme.Material.Light.NoActionBar">
<item name="android:windowLightStatusBar">true</item><item name="android:windowLightNavigationBar">true</item>
<item name="android:statusBarColor">@color/brand_background</item><item name="android:navigationBarColor">#FFFFFF</item>
</style><style name="Theme.Shenyu" parent="Theme.Shenyu.Base"/>
</resources>''',encoding='utf-8')
    (res/'values-v31/brand.xml').write_text('''<resources><style name="Theme.Shenyu" parent="Theme.Shenyu.Base">
<item name="android:windowSplashScreenBackground">@color/brand_background</item>
<item name="android:windowSplashScreenAnimatedIcon">@mipmap/ic_launcher</item>
<item name="android:windowSplashScreenBrandingImage">@drawable/brand_splash_wordmark</item>
</style></resources>''',encoding='utf-8')
    dest=ROOT/'szu_badminton/static/pwa';dest.mkdir(parents=True,exist_ok=True)
    (dest/'icon.svg').write_text('\n'.join(svg),encoding='utf-8')

if __name__=='__main__':generate()
