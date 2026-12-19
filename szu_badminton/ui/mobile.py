"""手机独立视图组合、触控尺寸与前端连接告知；不持有预约任务。"""
from nicegui import ui

MOBILE_CSS = '''
.mobile-nav,.mobile-court-page,.connection-banner { display:none; }
.connection-banner[data-offline="true"] { display:block; position:fixed; z-index:8000; inset:0 0 auto; padding:14px 20px; background:#fff4df; color:#854d0e; font-weight:600; }
body.szu-offline .app-shell,body.szu-offline .mobile-nav,body.szu-offline .q-dialog { pointer-events:none; }
body.szu-offline .payment-clock { visibility:hidden; }
@media(max-width:767px) {
  .nicegui-content { padding:0!important; }
  .app-shell { padding:12px!important; gap:12px!important; padding-bottom:calc(150px + env(safe-area-inset-bottom))!important; }
  .hero { padding:18px 16px; border-radius:16px; gap:10px; }
  .hero .text-2xl { font-size:20px; }
  .hero .text-sm { display:none; }
  .hero .text-base { font-size:13px; }
  .hero>div:last-child { width:100%; justify-content:space-between; }
  .dashboard-grid { display:flex; flex-direction:column; gap:12px; }
  .primary-stack { display:contents; }
  .card { width:100%; padding:16px; gap:12px; border-radius:16px; box-shadow:0 3px 14px rgba(20,35,60,.04); }
  .summary-row { order:-1; flex-direction:column; gap:12px; }
  .summary-row>.summary-item { width:100%; }
  .summary-row>.summary-item+ .summary-item { border-left:0; border-top:1px solid #e2e8f0; padding:12px 0 0; display:grid; grid-template-columns:80px minmax(0,1fr); align-items:center; gap:5px 10px; }
  .summary-row>.summary-item+ .summary-item> :last-child { grid-column:1 / -1; }
  .summary-value { font-size:17px; }
  .config-fields { gap:10px; }
  .config-card .q-field__control,.config-card .q-field__marginal { min-height:52px; height:52px; }
  .q-field__native { font-size:16px; }
  .config-fields .q-field__native { font-size:14px; }
  .config-fields .q-field__control { padding:0 10px; }
  .config-fields .q-field__append { padding-left:3px; }
  .config-card .q-toggle { min-height:44px; }
  .actions { position:fixed; z-index:2000; left:0; right:0; bottom:calc(62px + env(safe-area-inset-bottom)); width:auto!important; padding:10px 12px!important; margin:0!important; background:rgba(245,249,249,.98); border-top:1px solid #dce7e7; box-shadow:0 -3px 12px rgba(20,35,60,.05); gap:10px; }
  .actions .q-btn { min-height:48px; font-size:15px; }
  .mobile-nav { display:flex; position:fixed; z-index:2100; left:0; right:0; bottom:0; gap:0; padding:4px 12px calc(4px + env(safe-area-inset-bottom)); height:calc(62px + env(safe-area-inset-bottom)); background:white; border-top:1px solid #dce7e7; }
  .mobile-nav .q-btn { flex:1; color:#64748b; min-height:50px; border-radius:12px; }
  .mobile-nav .active { background:#effaf7; color:#0f766e; }
  .mobile-nav .q-btn__content { flex-direction:column; gap:2px; font-size:12px; line-height:1.3; }
  .mobile-nav .q-icon { font-size:23px; margin:0!important; }
  .app-shell[data-view="booking"] .results-card,.app-shell[data-view="booking"] .payment-card,.app-shell[data-view="booking"] .log-card { display:none!important; }
  .app-shell[data-view="records"] .config-card,.app-shell[data-view="records"] .summary-row { display:none!important; }
  .app-shell[data-view="courts"] .dashboard-grid { display:none!important; }
  .app-shell[data-view="courts"] .mobile-court-page { display:flex; }
  .app-shell[data-view="records"],.app-shell[data-view="courts"] { padding-bottom:calc(85px + env(safe-area-inset-bottom))!important; }
  .court-manager { width:100%!important; max-width:100%!important; padding:16px!important; box-shadow:none; }
  .mobile-court-page .court-manager-close,.mobile-court-page .court-manager-done { display:none; }
  .court-manager-grid { grid-template-columns:1fr; gap:12px; }
  .court-group { padding:12px; }
  .court-group .priority-track { display:grid; grid-template-columns:repeat(4,minmax(0,1fr)); gap:8px; min-height:48px; }
  .court-chip { max-width:none; min-width:0; min-height:44px; padding:8px 5px; font-size:14px; touch-action:pan-y; }
  .court-chip .drag-handle { touch-action:none; }
  .court-chip:focus-visible { outline:3px solid #7ccbbd; outline-offset:2px; }
  .result-slot { padding:12px; }
  .court-code { font-size:30px; }
  .result-time { font-size:17px; }
  .payment-order .q-btn { min-height:44px; }
  .q-dialog .q-card { max-width:calc(100vw - 24px)!important; padding:20px!important; }
  .q-dialog .q-btn { min-height:44px; }
  .szu-toast { width:calc(100vw - 24px); max-width:430px; margin:6px 12px!important; }
  .q-notifications__list--top-right { right:0!important; top:8px!important; left:0!important; align-items:center; }
  .szu-toast .q-notification__actions .q-btn { min-height:40px; }
}
'''


def add_mobile_assets():
    ui.add_head_html('<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">'
        '<meta name="theme-color" content="#0f766e"><link rel="manifest" href="/manifest.webmanifest">'
        '<link rel="apple-touch-icon" href="/pwa/icon-192.png">'
        '<meta name="apple-mobile-web-app-capable" content="yes">'
        '<style>'+MOBILE_CSS+'</style>')
    ui.add_body_html('''<div class="connection-banner" role="alert" data-offline="false">连接已中断，主机任务状态未知。请检查 Windows 主机是否仍在运行；重连后自动核验。</div>
<script>
(() => {
 const boot=()=>{
  if(!window.socket){window.setTimeout(boot,100);return;}
  const mark=(offline)=>{
   document.body.classList.toggle('szu-offline',offline);
   document.querySelector('.connection-banner').dataset.offline=String(offline);
   // 弹窗是body下的独立portal，不能仅禁用页面根节点。
   document.querySelectorAll('.app-shell,.mobile-nav,.q-dialog').forEach(e=>e.inert=offline);
   if(offline) socket.sendBuffer=socket.sendBuffer.filter(packet=>packet.data?.[0]!=='event');
  };
  const emit=socket.emit.bind(socket);
  socket.emit=function(name,...args){
   // NiceGUI断线后仍可能emit；不让离线业务事件进入Socket.IO重连队列。
   if(name==='event' && (!socket.connected || document.body.classList.contains('szu-offline')))return socket;
   return emit(name,...args);
  };
  for(const type of ['click','keydown','submit','touchstart','pointerdown']) document.addEventListener(type,e=>{
   if(!socket.connected || document.body.classList.contains('szu-offline')){
    e.preventDefault();e.stopImmediatePropagation();
   }
   else if((type==='pointerdown' || type==='touchstart') && e.target.closest('.drag-handle'))window.szuDragRevision=window.szuPreferenceRevision;
  },true);
  new MutationObserver(()=>{
   if(document.body.classList.contains('szu-offline'))document.querySelectorAll('.q-dialog').forEach(e=>e.inert=true);
  }).observe(document.body,{childList:true,subtree:true});
  socket.on('disconnect',()=>mark(true)); socket.on('connect',()=>mark(false));
  window.addEventListener('offline',()=>mark(true));
  window.addEventListener('online',()=>{if(socket.connected)mark(false);});
  mark(!socket.connected);
 };
 boot();
 if(window.isSecureContext && 'serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(()=>{});
})();
</script>''')
