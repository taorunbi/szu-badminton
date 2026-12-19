"""已认证HTTPS手机仅操作学校认证页；敏感值只填入原主机浏览器，不回传。"""
import asyncio
import base64
import logging
import math
import secrets
import time
from pathlib import Path
from urllib.parse import urlsplit

from booking.browser import BrowserManager
from booking.login import LoginManager
from config.settings import AppSettings

AUTH_HOSTS={'authserver.szu.edu.cn','authserver-443.webvpn.szu.edu.cn','webvpn.szu.edu.cn'}
APP_HOSTS={'ehall.szu.edu.cn','ehall-443.webvpn.szu.edu.cn'}
WX_HOSTS={'open.work.weixin.qq.com','open.weixin.qq.com'}
RESOURCE_HOSTS=AUTH_HOSTS|APP_HOSTS|WX_HOSTS|{'res.wx.qq.com','wwcdn.weixin.qq.com','www1.szu.edu.cn'}


def allowed_auth_url(url):
    try:
        parsed=urlsplit(url)
        if parsed.scheme!='https' or parsed.username or parsed.password or parsed.port not in (None,443):return False
        host,path=parsed.hostname,(parsed.path or '/')
        if any(x in path.casefold() for x in ('retrieve-password','activation','passwordreset','accountactivation')):return False
        if host in AUTH_HOSTS:return path.startswith('/authserver/') or (host=='webvpn.szu.edu.cn' and path in ('/','/login'))
        if host in APP_HOSTS:return path.startswith('/qljfwapp/sys/lwSzuCgyy/')
        if host in WX_HOSTS:return path.startswith(('/wwopen/sso/','/connect/qrconnect','/connect/oauth2/'))
        return False
    except ValueError:return False


def allowed_resource_url(url):
    try:
        parsed=urlsplit(url)
        return (parsed.scheme=='https' and parsed.hostname in RESOURCE_HOSTS
            and not parsed.username and not parsed.password and parsed.port in (None,443))
    except ValueError:return False


def validate_action(action,width,height):
    kind=action.get('kind')
    def point(x,y):
        return (isinstance(x,(int,float)) and isinstance(y,(int,float)) and math.isfinite(x) and math.isfinite(y)
                and 0<=x<width and 0<=y<height)
    if kind=='click':
        if not point(action.get('x'),action.get('y')):raise ValueError('点击位置无效，请刷新认证画面')
    elif kind=='drag':
        points=action.get('points',[])
        if not isinstance(points,list) or not 2<=len(points)<=30 or any(not isinstance(p,list) or len(p)!=2 or not point(*p) for p in points):
            raise ValueError('拖动数据无效，请重试')
    elif kind in ('fill','replace'):
        if not isinstance(action.get('field'),str) or not isinstance(action.get('value'),str) or len(action['value'])>2048:
            raise ValueError('输入数据无效')
        if kind=='replace' and (not isinstance(action.get('seq'),int) or not 0<=action['seq']<2**53):raise ValueError('输入顺序无效')
    elif kind=='key':
        if action.get('key') not in ('Enter','Tab','Backspace','Escape','ArrowLeft','ArrowRight','ArrowUp','ArrowDown'):
            raise ValueError('不支持该按键')
    elif kind=='scroll':
        if action.get('direction') not in ('up','down'):raise ValueError('滚动方向无效')
    else:raise ValueError('仅支持学校认证页的填写、点击、拖动和滚动')


class SchoolLoginService:
    def __init__(self,task_service):
        self.tasks=task_service;self.owner=None;self._until=0;self._lock=asyncio.Lock()
        self._owned=None;self._page=None;self._guarded=None;self._revision='';self._fields={}
        self._frame_url='';self._completed=False;self._last_frame=0
        self._guard_handler=self._route_guard
        self._sensitive=[]
        self._owned_ready=False;self.is_initializing=False
        self._guard_context=None;self._other_pages=[];self._cdp=None
        self._cleanup_tasks=set()
        self._edit_seq=-1
        self._original_viewport=None

    def claim(self,owner):
        now=time.monotonic()
        if self.owner and self.owner!=owner and now<self._until:raise PermissionError('另一台设备正在进行学校认证，请稍后再试')
        self.owner=owner;self._until=now+600

    def release(self,owner):
        if self.owner==owner:
            # 页面仍然保留输入和错误提示，离页不能丢掉相应遮罩上下文。
            self.owner=None;self._until=0;self._revision=''
            fields=list(self._fields.values());self._fields={}
            if fields:
                task=asyncio.create_task(self._dispose_fields(fields));self._cleanup_tasks.add(task)
                task.add_done_callback(self._cleanup_tasks.discard)

    @staticmethod
    async def _dispose_fields(fields):
        await asyncio.gather(*(field.dispose() for field in fields),return_exceptions=True)

    def _check(self,owner):
        if self.owner!=owner or time.monotonic()>=self._until:raise PermissionError('认证操作已结束或超过10分钟，请重新打开学校登录')

    def _browser(self):
        engine=self.tasks.engine
        if engine and getattr(engine,'browser',None):
            page=getattr(engine.browser,'page',None)
            if self.tasks.busy or (page and not page.is_closed()):return engine.browser
        return self._owned

    async def begin(self,owner,native=False):
        async with self._lock:
            self.claim(owner);self._completed=False;self._edit_seq=-1
            browser=self._browser()
            if not browser:
                settings=AppSettings.from_env()
                # 不将手机输入赋值给settings或普通偏好；本机原有环境凭据不回传。
                self._owned=BrowserManager(settings,logging.getLogger('szu-auth-window'))
                self._owned_ready=False;self.is_initializing=True
                browser=self._owned
                self.tasks._login('检测中')
                try:
                    await browser.start();self._owned_ready=True
                except Exception:
                    await browser.close();self._owned=None;self.tasks._login('登录失败');raise
                finally:self.is_initializing=False
            self._page=getattr(browser,'page',None)
            # 活跃任务的初始化/恢复导航由引擎负责；这里绝不重新导航它。
            if self._page and not self.tasks.busy and self._owned is browser:
                if not allowed_auth_url(self._page.url):raise PermissionError('学校认证入口不在允许范围内')
            await self._install_guard()
            return await self._snapshot(owner,True,native)

    async def _install_guard(self):
        browser=self._browser();page=getattr(browser,'page',None) if browser else None
        if page and not page.is_closed() and self._guarded is not page:
            await self._remove_guard()
            # page.route覆盖不了popup首次请求；context护栏仅限制认证页及新弹出页。
            self._other_pages=[p for p in page.context.pages if p is not page]
            await page.context.route('**/*',self._guard_handler)
            self._guard_context=page.context
            # Chromium请求层逐跳拦截，避免Playwright跳过重定向后续请求的限制。
            self._cdp=await page.context.new_cdp_session(page)
            self._cdp.on('Fetch.requestPaused',self._on_cdp_request)
            await self._cdp.send('Fetch.enable',{'patterns':[{'urlPattern':'*','requestStage':'Request'}]})
            page.on('popup',self._close_popup)
            self._guarded=page

    async def _close_popup(self,page):
        # 学校当前统一认证已观察为同页/二维码；不开放弹出任意浏览器的控制能力。
        if self.owner and time.monotonic()<self._until and not self._completed:await page.close()

    async def _route_guard(self,route):
        request=route.request
        # 成功后解除限制，原引擎可正常导航资源/核验订单。
        if not self.owner or self._completed or time.monotonic()>=self._until:return await route.fallback()
        try:
            if request.frame.page in self._other_pages:return await route.fallback()
            if request.frame.page is not self._guarded:return await route.abort()
        except Exception:
            return await route.abort()
        if request.is_navigation_request():
            allowed=allowed_auth_url(request.url)
        else:
            allowed=allowed_resource_url(request.url)
        if not allowed:return await route.abort()
        await route.fallback()

    def _on_cdp_request(self,event):
        task=asyncio.create_task(self._cdp_guard(event,self._cdp));self._cleanup_tasks.add(task)
        task.add_done_callback(self._cleanup_tasks.discard)

    async def _cdp_guard(self,event,session):
        active=self.owner and not self._completed and time.monotonic()<self._until
        url=event['request']['url']
        allowed=not active or (allowed_auth_url(url) if event.get('resourceType')=='Document' else allowed_resource_url(url))
        method='Fetch.continueRequest' if allowed else 'Fetch.failRequest'
        params={'requestId':event['requestId']}
        if not allowed:params['errorReason']='BlockedByClient'
        try:
            await session.send(method,params)
        except Exception:
            # 页关闭/认证护栏卸载的竞态不能把URL、凭据或原始异常送入日志。
            pass

    async def snapshot(self,owner,image=False,native=False):
        async with self._lock:return await self._snapshot(owner,image,native)

    async def _snapshot(self,owner,image,native=False):
        self._check(owner)
        browser=self._browser();page=getattr(browser,'page',None) if browser else None
        if not page or page.is_closed():return {'state':'preparing','message':'主机正在准备学校浏览器，请稍后刷新','image':None}
        self._page=page
        settings=browser.settings
        login=LoginManager(settings,logging.getLogger('szu-auth-window'),Path(__file__).resolve().parents[1]/'config/selectors.json')
        # 主机受保护预约应用真的已进入，才保存正常Session、通知手机返回；不靠固定延时假定登录。
        if await login.is_authenticated(page):
            if not self._completed:
                if self._original_viewport:
                    await page.set_viewport_size(self._original_viewport);self._original_viewport=None
                await browser.save_state();self._completed=True;self._sensitive.clear();self.tasks._login('已登录')
                await self._dispose_fields(list(self._fields.values()));self._fields={}
                await self._remove_guard()
            return {'state':'authenticated','message':'主机学校会话已恢复，正在返回；原任务继续按学校核验结果执行','image':None}
        if not allowed_auth_url(page.url) or urlsplit(page.url).hostname in APP_HOSTS:
            return {'state':'preparing','message':'学校认证页面尚未就绪；不操作非认证页面','image':None}
        await self._install_guard();self.tasks._login('未登录')
        result={'state':'waiting_login','message':'请在下方填写原认证页面，验证码/滑块由你人工完成。输入值不会回传到画面。',
                'image':None,'fields':[],'revision':self._revision}
        if not image:return result
        if time.monotonic()-self._last_frame<.2:raise ValueError('画面刷新过快，请稍后再试')
        self._last_frame=time.monotonic()
        if native and not self._original_viewport:
            self._original_viewport=page.viewport_size or {'width':1440,'height':920}
            await page.set_viewport_size({'width':390,'height':844})
        await self._dispose_fields(list(self._fields.values()))
        self._fields={};self._revision=secrets.token_hex(12);self._frame_url=page.url
        masks=[]
        for frame in page.frames:
            if not allowed_auth_url(frame.url):continue
            # 学校错误提示可能回显已清空的学号；在浏览器内标记匹配文本，仅回传遮盖后的像素。
            await frame.evaluate('''values=>{
                const saved=window.__szuPrivateValues||(window.__szuPrivateValues=new Set());
                for(const v of values)if(v)saved.add(v);
                for(const e of document.querySelectorAll('input:not([type=hidden]),textarea,[contenteditable]')){
                    const v=e.isContentEditable?e.textContent:e.value;if(v)saved.add(v);}
                values=[...saved];
                if(values.length>512){document.body.setAttribute('data-szu-private-mask','1');return;}
                const walker=document.createTreeWalker(document.body,NodeFilter.SHOW_TEXT);
                const nodes=[];while(walker.nextNode())nodes.push(walker.currentNode);
                for(const node of nodes){const p=node.parentElement;if(!p||['SCRIPT','STYLE','TEXTAREA'].includes(p.tagName))continue;
                    if(values.some(v=>v&&node.textContent.includes(v)))p.setAttribute('data-szu-private-mask','1');}
            }''',list(self._sensitive))
            masks.append(frame.locator('input,textarea,[contenteditable]'))
            fields=frame.locator('input:not([type=hidden]):not([type=checkbox]):not([type=radio]):not([type=submit]):not([type=button]):not([type=file]),textarea')
            for i in range(min(await fields.count(),24)):
                field=await fields.nth(i).element_handle()
                if field is None:continue
                if not await field.is_visible():await field.dispose();continue
                # 只回传占位提示/类型；遮罩在浏览器内读可见值，但不回传值或隐藏Token。
                meta=await field.evaluate('(e)=>({placeholder:e.getAttribute("placeholder")||"学校输入框",password:e.type==="password"})')
                identifier=secrets.token_hex(8);self._fields[identifier]=field
                result['fields'].append({'id':identifier,'label':meta['placeholder'][:60],'password':meta['password']})
                if native and await field.evaluate('(e)=>e===e.ownerDocument.activeElement'):
                    result['focused']={'id':identifier,'password':meta['password'],'position':i,'box':await field.bounding_box()}
        viewport=page.viewport_size or {'width':1440,'height':920}
        # 所有输入（含其他frame）都遮盖；图形验证码图像和滑块保留以供正常人工验证。
        masks=[f.locator('input,textarea,[contenteditable],[data-szu-private-mask]') for f in page.frames]
        options={}
        if native:
            # 原生画面保留学校输入框外观/占位提示，但任何填写值均不可进入截图。
            masks=[f.locator('[contenteditable],[data-szu-private-mask]') for f in page.frames]
            options['style']='input,textarea{color:transparent!important;-webkit-text-fill-color:transparent!important;caret-color:transparent!important;text-shadow:none!important}input::placeholder,textarea::placeholder{color:#888!important;-webkit-text-fill-color:#888!important}'
        shot=await page.screenshot(type='jpeg',quality=65,mask=masks,mask_color='#f020cc',timeout=5000,**options)
        result.update(image=base64.b64encode(shot).decode('ascii'),width=viewport['width'],height=viewport['height'],revision=self._revision)
        return result

    async def action(self,owner,action):
        async with self._lock:
            self._check(owner);page=self._page
            if not page or page.is_closed() or action.get('revision')!=self._revision or page.url!=self._frame_url:
                raise ValueError('认证画面已变化，请刷新后操作')
            if not allowed_auth_url(page.url) or urlsplit(page.url).hostname in APP_HOSTS:
                raise PermissionError('仅允许操作学校认证页面')
            viewport=page.viewport_size or {'width':1440,'height':920};validate_action(action,viewport['width'],viewport['height'])
            kind=action['kind']
            try:
                if kind in ('fill','replace'):
                    field=self._fields.get(action['field'])
                    if field is None or not await field.is_visible():raise ValueError('输入框已变化')
                    if kind=='replace':
                        if not await field.evaluate('(e)=>e===e.ownerDocument.activeElement'):raise ValueError('焦点已变化，请点击学校输入框重试')
                        if action['seq']<=self._edit_seq:return {'ok':True}
                        self._edit_seq=action['seq']
                    if action['value'] and action['value'] not in self._sensitive:
                        if len(self._sensitive)>=256:raise ValueError('认证输入次数过多，请关闭学校浏览器后重试')
                        self._sensitive.append(action['value'])
                    await field.fill(action['value'],timeout=3000)
                elif kind in ('click','drag'):
                    points=action.get('points') if kind=='drag' else [[action['x'],action['y']]]
                    safe=await page.evaluate('''p=>{const e=document.elementFromPoint(p[0],p[1]);if(!e)return false;const link=e.closest('a');if(link&&/retrieve|activat|passwordreset/i.test(link.href))return false;return !e.closest('input[type=file]')}''',points[0])
                    if not safe:raise PermissionError('此操作不属于允许的认证流程')
                    if kind=='click':await page.mouse.click(*points[0])
                    else:
                        await page.mouse.move(*points[0]);await page.mouse.down()
                        try:
                            for point in points[1:]:await page.mouse.move(*point);await asyncio.sleep(.015)
                        finally:await page.mouse.up()
                elif kind=='key':await page.keyboard.press(action['key'])
                elif kind=='scroll':await page.mouse.wheel(0,450 if action['direction']=='down' else -450)
            except (PermissionError,ValueError):raise
            except Exception:raise ValueError('学校页面未完成此操作，请刷新画面后重试') from None
            # 控件值仅留在原学校页面；动作响应不再携带图片，按需刷新减少公网流量。
            return {'ok':True,'message':'操作已发送至主机学校页面，请核对画面'}

    async def _remove_guard(self):
        if self._cdp:
            session=self._cdp;self._cdp=None
            try:
                await session.send('Fetch.disable');await session.detach()
            except Exception:pass
        if self._guard_context:
            try:await self._guard_context.unroute('**/*',self._guard_handler)
            except Exception:pass
        self._guard_context=None;self._other_pages=[]
        if self._guarded and not self._guarded.is_closed():
            self._guarded.remove_listener('popup',self._close_popup)
        self._guarded=None

    def take_browser(self,settings,logger):
        # 独立登录后启动预约，交接同一个主机浏览器，不创建第二套登录会话。
        if self._owned_ready and not self.is_initializing and self._owned and self._owned.page and not self._owned.page.is_closed():
            browser=self._owned;self._owned=None;self._owned_ready=False;browser.settings=settings;browser.logger=logger;return browser
        return None

    async def shutdown(self):
        await self._remove_guard()
        if self._owned:await self._owned.close();self._owned=None
        await self._dispose_fields(list(self._fields.values()))
        if self._cleanup_tasks:await asyncio.gather(*self._cleanup_tasks,return_exceptions=True)
        self.owner=None;self._fields.clear();self._sensitive.clear()
