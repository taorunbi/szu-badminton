"""开发用：以本地SVG生成各端成品。无外部资源请求，不访问任何学校页面。"""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
from playwright.sync_api import sync_playwright

ROOT=Path(__file__).resolve().parents[1]

def render():
    svg=(ROOT/'branding/mark.svg').read_text(encoding='utf-8')
    preview=ROOT/'branding/mark-1024.png'
    with sync_playwright() as p:
        browser=p.chromium.launch(channel='msedge',headless=True)
        page=browser.new_page(viewport={'width':1024,'height':1024})
        page.set_content('<style>html,body{margin:0;background:transparent}svg{display:block;width:100vw;height:100vh}</style>'+svg)
        page.screenshot(path=str(preview),omit_background=True)
        browser.close()
    image=Image.open(preview).convert('RGBA')
    target=ROOT/'szu_badminton/static/pwa'
    for size in (192,512):image.resize((size,size),Image.Resampling.LANCZOS).save(target/f'icon-{size}.png')
    image.save(target/'icon.ico',format='ICO',sizes=[(n,n) for n in (16,24,32,48,64,128,256)])
    # Android标准系统启动屏品牌区域；不额外延长启动或创建阻塞欢迎页面。
    splash=Image.new('RGBA',(720,240),(0,0,0,0));draw=ImageDraw.Draw(splash)
    regular=Path('C:/Windows/Fonts/msyh.ttc');bold=Path('C:/Windows/Fonts/msyhbd.ttc')
    for text,y,size,font,color in [('深羽有约',43,64,bold,'#0F766E'),('深大羽毛球智能预约助手',123,42,regular,'#52696B'),('好场不再错过',191,36,regular,'#0F766E')]:
        draw.text((360,y),text,font=ImageFont.truetype(str(font),size),anchor='mm',fill=color)
    folder=ROOT/'android/app/src/main/res/drawable-nodpi';folder.mkdir(parents=True,exist_ok=True)
    splash.save(folder/'brand_splash_wordmark.png')

if __name__=='__main__':render()
