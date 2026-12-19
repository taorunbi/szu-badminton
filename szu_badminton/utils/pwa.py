"""PWA资源：只缓存离线告知，不缓存订单或控制台认证数据。"""
from pathlib import Path
from starlette.responses import FileResponse,JSONResponse

STATIC = Path(__file__).resolve().parents[1]/'static'/'pwa'


def register_pwa(app):
    @app.get('/manifest.webmanifest')
    def manifest():
        return JSONResponse({'id':'/','name':'深羽有约','short_name':'深羽有约','description':'深大羽毛球智能预约助手 · 好场不再错过','lang':'zh-CN',
            'start_url':'/','scope':'/','display':'standalone','background_color':'#f5f7fb','theme_color':'#0f766e',
            'icons':[{'src':f'/pwa/icon-{size}.png','sizes':f'{size}x{size}','type':'image/png','purpose':'any maskable'} for size in (192,512)]},
            media_type='application/manifest+json',headers={'Cache-Control':'no-store'})

    @app.get('/sw.js')
    def worker():
        return FileResponse(STATIC/'sw.js',media_type='application/javascript',headers={'Cache-Control':'no-cache','Service-Worker-Allowed':'/'})

    @app.get('/pwa/{name}')
    def asset(name:str):
        if name not in ('icon.svg','icon-192.png','icon-512.png','offline.html'):
            from starlette.responses import Response
            return Response(status_code=404)
        # 显式指定 SVG，避免 Windows 注册表推断成无法渲染的 image/svg。
        return FileResponse(STATIC/name,media_type='image/svg+xml' if name.endswith('.svg') else None,
                            headers={'Cache-Control':'no-cache'})
