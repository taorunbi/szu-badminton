import json

from utils.pwa import register_pwa


def test_pwa_brand_keeps_icon_sizes_and_no_sensitive_cache():
    class Routes:
        def __init__(self): self.routes = {}
        def get(self, path):
            def decorate(fn):
                self.routes[path] = fn
                return fn
            return decorate
    app = Routes()
    register_pwa(app)
    response = app.routes['/manifest.webmanifest']()
    value = json.loads(response.body)
    assert value['name'] == '深羽有约'
    assert value['short_name'] == '深羽有约'
    assert {icon['sizes'] for icon in value['icons']} == {'192x192', '512x512'}
    assert response.headers['cache-control'] == 'no-store'
    # Windows 的 SVG MIME 注册表可能返回 image/svg，浏览器不会渲染该类型。
    icon = app.routes['/pwa/{name}']('icon.svg')
    assert icon.headers['content-type'] == 'image/svg+xml'
