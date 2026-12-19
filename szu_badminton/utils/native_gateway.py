"""APK专用协议；本人OAuth授权的本机JWT验签+独立配对，Web仍走OAuth门禁。"""
import asyncio
import json
from html import escape
from urllib.parse import parse_qs,urlencode
from utils.pairing import PairingError


async def read_body(receive,limit=16384):
    chunks=[];size=0
    while True:
        message=await receive()
        if message['type']=='http.disconnect':raise ValueError('请求已断开')
        chunk=message.get('body',b'');size+=len(chunk)
        if size>limit:raise ValueError('请求过大')
        chunks.append(chunk)
        if not message.get('more_body'):break
    try:
        value=json.loads(b''.join(chunks) or b'{}')
        if not isinstance(value,dict):raise ValueError()
        return value
    except Exception:raise ValueError('请求格式无效') from None


async def handle_native(gate,scope,receive,send,context):
    service=gate.service;path=scope['path'];method=scope.get('method','GET');native=getattr(service,'native',None)
    if not native:return await gate._json(send,409,{'ok':False,'message':'此实例尚未启用Android接口'})
    auth=service.native_auth;headers=context['headers'];manager=service.pairing
    try:
        if path=='/mobile/authorize':
            if scope['type']!='http' or not context['remote'] or not context['principal'].startswith('ngrok:'):
                raise PairingError('请从已配置的HTTPS入口完成本人浏览器认证',403)
            params={k:v[0] for k,v in parse_qs(scope.get('query_string',b'').decode()).items()}
            if method=='GET':
                # 用户在系统浏览器中明确授权当前设备，代码只在短期PKCE流程内使用。
                hidden=''.join(f'<input type="hidden" name="{key}" value="{escape(params.get(key,""),quote=True)}">' for key in ('challenge','state'))
                html='<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><style>body{font:17px system-ui;background:#f0f8f6;padding:28px;color:#174a43}button{background:#0f766e;color:white;border:0;border-radius:14px;padding:16px;font:inherit}p{line-height:1.8}</style><h2>授权深羽有约Android端</h2><p>已通过本人Google身份认证。授权后返回APK，仍需电脑生成的6位配对码。不会自动预约或支付。</p><form method="post">'+hidden+'<button>授权并返回APK</button></form>'
                return await gate._response(send,200,html.encode())
            if method!='POST' or headers.get(b'origin')!=context['origin']:raise PairingError('认证来源不匹配',403)
            # 此表单只包含非秘密PKCE challenge/state，不读取任何Google凭据。
            chunks=await receive();body=chunks.get('body',b'')
            if len(body)>2048 or chunks.get('more_body'):raise ValueError('认证请求无效')
            values={k:v[0] for k,v in parse_qs(body.decode()).items()}
            code=auth.grant(values.get('challenge',''),values.get('state',''),context['principal'])
            location='szu-badminton://oauth/callback?'+urlencode({'code':code,'state':values['state']})
            return await gate._response(send,303,b'',[(b'location',location.encode())])
        if path=='/native/keys' and method=='GET':return await gate._json(send,200,auth.jwks())
        if path=='/native/exchange' and method=='POST':
            data=await read_body(receive)
            return await gate._json(send,200,{'ok':True,'access_token':auth.exchange(data.get('code',''),data.get('verifier',''))})
        bearer=headers.get(b'authorization','')
        try:claims=auth.verify(bearer[7:] if bearer.startswith('Bearer ') else '')
        except ValueError as exc:raise PairingError(str(exc),401) from None
        principal='ngrok:'+claims['email']
        if context['principal']!=principal:raise PairingError('设备身份不一致',403)
        token=headers.get(b'x-device-session','')
        paired=manager.valid_session(token,principal)
        if path=='/native/pairing' and method=='GET':return await gate._json(send,200,manager.public_status())
        if path=='/native/pair' and method=='POST':
            data=await read_body(receive)
            value,device=manager.pair(data.get('code',''),principal,data.get('name','Android'),trust=data.get('trust') is True)
            return await gate._json(send,200,{'ok':True,'device_token':value,'expires':device['expires'],'trusted':device['trusted'],'access_token':auth.issue(claims['email'])})
        if path=='/native/events' and scope['type']=='websocket':return await native_events(gate,scope,receive,send,principal,token)
        if not paired:raise PairingError('请先完成设备配对，或授权已到期/被撤销',401)
        if path=='/native/logout' and method=='POST':
            await read_body(receive)
            if not manager.valid_session(token,principal):raise PairingError('设备授权已撤销或过期',401)
            if service.school_login:service.school_login.release(manager._digest(token))
            manager.logout(token)
            # 只对本次明确退出回执绕过撤销后的发送看门狗，不再发送任何订单数据。
            return await gate._json(send,200,{'ok':True,'message':'已退出此设备，主机任务不受影响'})
        if not scope.get('_native_guarded'):
            async def guarded(inner_scope,inner_receive,inner_send):
                return await handle_native(gate,{**inner_scope,'_native_guarded':True},inner_receive,inner_send,context)
            # 沿用网页长请求的撤销看门狗；撤销后不再消费请求体或回传数据。
            return await gate._http(scope,receive,send,token,handler=guarded)
        if path=='/native/state' and method=='GET':return await gate._json(send,200,native.snapshot())
        if method!='POST':raise PairingError('不存在此控制操作',404)
        data=await read_body(receive)
        if path=='/native/config':native.save_booking(data.get('booking'),data.get('revision'));result={'ok':True,'message':'预约配置已保存'}
        elif path=='/native/court':native.move_court(data.get('court'),data.get('group'),data.get('index'),data.get('revision'));result={'ok':True,'message':'场地顺序已更新'}
        elif path=='/native/start':result=await native.start(data.get('revision'))
        elif path=='/native/stop':result=native.stop()
        elif path=='/native/payment':result=await native.payment(data.get('order_id'))
        elif path=='/native/decision':
            result={'ok':native.tasks.resolve_decision(data.get('order_id'),data.get('answer') is True),'message':'选择已处理'}
        elif path.startswith('/native/school/'):
            owner=manager._digest(token);helper=service.school_login
            if not helper:raise ValueError('学校浏览器尚未就绪')
            action=path.rsplit('/',1)[-1]
            if action=='begin':result=await helper.begin(owner,native=True)
            elif action=='frame':result=await helper.snapshot(owner,True,native=True)
            elif action=='status':result=await helper.snapshot(owner)
            elif action=='action':result=await helper.action(owner,data)
            elif action=='close':helper.release(owner);result={'ok':True}
            else:raise ValueError('学校操作不存在')
        else:raise PairingError('不存在此控制操作',404)
        return await gate._json(send,200,result)
    except (PairingError,ValueError) as exc:
        if scope['type']=='websocket':return await send({'type':'websocket.close','code':4401})
        return await gate._json(send,getattr(exc,'status',400),{'ok':False,'message':str(exc),'reason':getattr(exc,'reason','rejected'),'retry_after':getattr(exc,'retry_after',0)})
    except Exception:
        if scope['type']=='websocket':return await send({'type':'websocket.close','code':1011})
        return await gate._json(send,503,{'ok':False,'message':'主机操作暂未完成，请重新连接后核对真实状态；不会自动重复下单'})


async def native_events(gate,scope,receive,send,principal,token):
    native=gate.service.native;manager=gate.service.pairing;authenticated=bool(token)
    queue=asyncio.Queue(maxsize=1)
    def changed(*_):
        if queue.empty():queue.put_nowait(None)
    task_sub=native.tasks.subscribe(changed);pref_sub=native.preferences.subscribe(changed)
    await send({'type':'websocket.accept'})
    gate.service.note_transport(gate.service.config.remote_url,'websocket',True)
    receiver=asyncio.create_task(receive());last='';sent_at=0
    try:
        while True:
            paired=manager.valid_session(token,principal)
            if authenticated and not paired:
                await send({'type':'websocket.close','code':4401});break
            data={'pairing':manager.public_status(),'paired':paired}
            if paired:data['snapshot']=native.snapshot()
            comparable={**data}
            comparable['pairing']={k:v for k,v in data['pairing'].items() if k!='server_time'}
            if paired:comparable['snapshot']={k:v for k,v in data['snapshot'].items() if k!='server_time'}
            signature=json.dumps(comparable,ensure_ascii=False)
            now=asyncio.get_running_loop().time()
            if signature!=last or now-sent_at>=15:
                await send({'type':'websocket.send','text':json.dumps(data,ensure_ascii=False)});last=signature
                sent_at=now
            if receiver.done():
                if receiver.result()['type']=='websocket.disconnect':break
                receiver=asyncio.create_task(receive())
            try:await asyncio.wait_for(queue.get(),timeout=.5)
            except asyncio.TimeoutError:pass
    finally:
        receiver.cancel();await asyncio.gather(receiver,return_exceptions=True)
        native.tasks.unsubscribe(task_sub);native.preferences.unsubscribe(pref_sub)
        gate.service.note_transport(gate.service.config.remote_url,'websocket',False)
