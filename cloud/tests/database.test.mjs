// 本地真实PostgreSQL WASM测试；auth.uid由测试JWT上下文替代，不是Supabase端到端验收。
import {PGlite} from '@electric-sql/pglite';
import {readFile} from 'node:fs/promises';
import {test} from 'node:test';
import assert from 'node:assert/strict';

test('tenant isolation, registration cap, task deduplication and fencing',async()=>{
  const db=new PGlite();
  try {
    await db.exec(`create role anon;create role authenticated;
      create role service_role bypassrls;
      create schema auth;create table auth.users(id uuid primary key);
      create function auth.uid() returns uuid language sql stable as
        $$ select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid $$;
      create function auth.jwt() returns jsonb language sql stable as
        $$ select jsonb_build_object('session_id',current_setting('request.jwt.claim.session_id',true)) $$;
      grant usage on schema auth to authenticated,anon;
      grant execute on function auth.uid(),auth.jwt() to authenticated,anon;`);
    const migration=await readFile(new URL('../supabase/migrations/202611110001_control_plane.sql',import.meta.url),'utf8').catch(e=>e.code==='ENOENT'?'':Promise.reject(e));
    await db.exec(migration);
    // 新版本只加迁移；旧文件在真实项目已部署，禁止修改或重放。
    const followup=await readFile(new URL('../supabase/migrations/202611110002_order_snapshot.sql',import.meta.url),'utf8').catch(e=>e.code==='ENOENT'?'':Promise.reject(e));
    await db.exec(followup);
    await db.exec(await readFile(new URL('../supabase/migrations/202611110003_device_pairing.sql',import.meta.url),'utf8'));
    const one='00000000-0000-4000-8000-000000000001',two='00000000-0000-4000-8000-000000000002';
    await db.query('insert into auth.users values ($1),($2)',[one,two]);
    async function asUser(id,sql,args=[],session=id) {
      await db.exec('set role authenticated');
      await db.query("select set_config('request.jwt.claim.sub',$1,false)",[id]);
      await db.query("select set_config('request.jwt.claim.session_id',$1,false)",[session]);
      try{return await db.query(sql,args);}finally{await db.exec('reset role');}
    }
    await asUser(one,'select public.platform_join()');
    await asUser(two,'select public.platform_join()');
    assert.equal((await asUser(one,'select * from public.platform_profiles')).rows.length,1);
    await assert.rejects(()=>asUser(one,'insert into public.platform_profiles(owner_id) values($1)',[two]),/permission denied/);
    const settings={operation_mode:'scavenge',time_slots:['19:00-20:00','20:00-21:00'],monitor_duration_seconds:3600,
      allow_different_courts:true,allow_single_fallback:true,display_name:'离线测试',court_groups:{high:['B6'],
        normal:'ABCD'.split('').flatMap(a=>Array.from({length:8},(_,i)=>a+(i+1))).filter(x=>!['B6','D8'].includes(x)),low:[],excluded:['D8']}};
    await asUser(one,'select public.platform_save_config($1,0)',[settings]);
    assert.equal((await asUser(two,'select * from public.platform_configs')).rows.length,0);
    await assert.rejects(()=>asUser(one,'select public.platform_save_config($1,0)',[settings]),/配置版本冲突/);
    await assert.rejects(()=>asUser(one,'select public.platform_save_config($1,null)',[settings]),/配置版本/);
    await assert.rejects(()=>asUser(one,'select public.platform_save_config($1,1)',[{...settings,password:'forbidden-test-secret'}]),/不允许同步/);
    const device='10000000-0000-4000-8000-000000000001';
    await asUser(one,'select public.platform_register_device($1,$2)',[device,'offline-windows']);
    await assert.rejects(()=>asUser(two,'select public.platform_register_device($1,$2)',[device,'other']),/设备归属/);
    const day=(await db.query("select ((now() at time zone 'Asia/Shanghai')::date+1)::text as day")).rows[0].day;
    const request='20000000-0000-4000-8000-000000000001';
    async function create(key=request,mode='windows',dev=device){
      return asUser(one,'select * from public.platform_create_task($1,$2,$3,$4,$5)',[key,mode,dev,day,settings]);
    }
    const task=(await create()).rows[0];
    assert.equal(task.state,'queued');
    assert.equal((await create()).rows[0].id,task.id,'重放只能返回同一任务');
    await assert.rejects(()=>create('20000000-0000-4000-8000-000000000002'),/已有同日期/);
    assert.equal((await asUser(two,'select * from public.platform_tasks')).rows.length,0);
    await assert.rejects(()=>asUser(two,'select public.platform_claim_windows($1,$2)',[task.id,device]),/不属于/);
    const claimed=(await asUser(one,'select * from public.platform_claim_windows($1,$2)',[task.id,device])).rows[0];
    assert.equal(claimed.state,'claimed');assert.ok(claimed.lease_token);
    await assert.rejects(()=>asUser(one,'select public.platform_update_task($1,$2,$3,$4)',[task.id,claimed.lease_token,'stopped',{}],two),/设备会话/);
    await assert.rejects(()=>asUser(one,'select public.platform_claim_windows($1,$2)',[task.id,device]),/不可重复领取/);
    const originalDeadline=claimed.deadline;
    await assert.rejects(()=>asUser(one,'select public.platform_update_task($1,$2,$3,$4)',[task.id,claimed.lease_token,'running',{result:{cookie:'must-not-upload'}}]),/敏感字段/);
    for(const unsafe of [{credentials:{pwd:'offline-password'}},{result:[{name:'JSESSIONID',value:'offline-session',domain:'school.example'}]}])
      await assert.rejects(()=>asUser(one,'select public.platform_update_task($1,$2,$3,$4)',[task.id,claimed.lease_token,'running',unsafe]),/快照/);
    const running=(await asUser(one,'select * from public.platform_update_task($1,$2,$3,$4)',[task.id,claimed.lease_token,'running',{status:'正在监测'}])).rows[0];
    assert.equal(String(running.deadline),String(originalDeadline));
    await asUser(one,'select public.platform_request_stop($1)',[task.id]);
    const stopping=(await asUser(one,'select * from public.platform_update_task($1,$2,$3,$4)',[task.id,claimed.lease_token,'running',{}])).rows[0];
    assert.equal(stopping.state,'stop_requested','心跳不可覆盖用户停止指令');
    await asUser(one,'select public.platform_update_task($1,$2,$3,$4)',[task.id,claimed.lease_token,'stopped',{}]);
    const beforeFollow=(await asUser(one,'select * from public.platform_tasks where id=$1',[task.id])).rows[0];
    const paidSnapshot={status:'监测已停止',result:{monitoring:false,payment_monitoring:true,
      records:[{order_id:'offline-order',time_slot:'19:00-20:00',status:'已支付'}]}};
    const followed=(await asUser(one,'select * from public.platform_update_order_snapshot($1,$2,$3)',
      [task.id,claimed.lease_token,paidSnapshot])).rows[0];
    assert.equal(followed.state,'stopped');assert.deepEqual(followed.snapshot,paidSnapshot);
    for(const field of ['deadline','lease_token','lease_until'])assert.equal(String(followed[field]),String(beforeFollow[field]),field+'不得改变');
    await assert.rejects(()=>asUser(two,'select public.platform_update_order_snapshot($1,$2,$3)',[task.id,claimed.lease_token,paidSnapshot]),/订单同步授权/);
    await assert.rejects(()=>asUser(one,'select public.platform_update_order_snapshot($1,$2,$3)',[task.id,claimed.lease_token,paidSnapshot],two),/设备会话/);
    await assert.rejects(()=>asUser(one,'select public.platform_update_order_snapshot($1,$2,$3)',[task.id,claimed.lease_token,{result:{monitoring:true}}]),/只能同步订单/);
    await assert.rejects(()=>asUser(one,'select public.platform_update_order_snapshot($1,$2,$3)',[task.id,claimed.lease_token,{state:'running'}]),/不允许的字段/);
    await assert.rejects(()=>create('20000000-0000-4000-8000-000000000003','cloud',null),/云端执行尚未/);
    const second=(await create('20000000-0000-4000-8000-000000000004')).rows[0];
    const lease=(await asUser(one,'select * from public.platform_claim_windows($1,$2)',[second.id,device])).rows[0];
    await db.query("update public.platform_tasks set lease_until=now()-interval '1 second' where id=$1",[second.id]);
    const expired=(await asUser(one,'select * from public.platform_update_task($1,$2,$3,$4)',[second.id,lease.lease_token,'running',{}])).rows[0];
    assert.equal(expired.state,'needs_review');
    await assert.rejects(()=>create('20000000-0000-4000-8000-000000000005'),/已有同日期/);
    // 未领取且已过期的任务可安全停止；已领取租约失联的任务不可自动重派。
    await db.query("update public.platform_tasks set state='stopped' where id=$1",[second.id]);
    const queued=(await create('20000000-0000-4000-8000-000000000006')).rows[0];
    await db.query("update public.platform_tasks set deadline=now()-interval '1 second' where id=$1",[queued.id]);
    await asUser(one,'select public.platform_reconcile()');
    assert.equal((await asUser(one,'select state from public.platform_tasks where id=$1',[queued.id])).rows[0].state,'stopped');
    const inFlight=(await create('20000000-0000-4000-8000-000000000007')).rows[0];
    const lateLease=(await asUser(one,'select * from public.platform_claim_windows($1,$2)',[inFlight.id,device])).rows[0];
    await db.exec('begin');
    await db.query("update public.platform_tasks set lease_until=clock_timestamp()+interval '30 milliseconds' where id=$1",[inFlight.id]);
    await db.exec('select pg_sleep(0.08)');
    const late=(await asUser(one,'select * from public.platform_update_task($1,$2,$3,$4)',[inFlight.id,lateLease.lease_token,'completed',{}])).rows[0];
    assert.equal(late.state,'needs_review','事务启动时未过期，但实际获锁处理时已过期，不得放行');
    await db.exec('commit');
    await asUser(one,'select public.platform_revoke_device($1)',[device]);
    await assert.rejects(()=>asUser(one,'select public.platform_register_device($1,$2)',[device,'revoked']),/会话已撤销/);
    assert.equal((await asUser(one,'select * from public.platform_tasks')).rows.length,0,'撤销的会话不能继续读取订单与任务');
    await assert.rejects(()=>asUser(one,'select public.platform_register_device($1,$2)',['10000000-0000-4000-8000-000000000099','bypass']),/会话已撤销/);
    await assert.rejects(()=>asUser(one,'select public.platform_update_task($1,$2,$3,$4)',[inFlight.id,lateLease.lease_token,'failed',{}]),/租约不属于/);
    // 平台准入上限为50；不把注册人数当作浏览器并发承诺。
    for(let i=3;i<=50;i++) {
      const id=`00000000-0000-4000-8000-${String(i).padStart(12,'0')}`;
      await db.query('insert into auth.users values($1)',[id]);
      await asUser(id,'select public.platform_join()');
    }
    const last='00000000-0000-4000-8000-000000000051';
    await db.query('insert into auth.users values($1)',[last]);
    await assert.rejects(()=>asUser(last,'select public.platform_join()'),/50/);
    await db.exec('set role anon');
    await assert.rejects(()=>db.query('select * from public.platform_tasks'),/permission denied/);
    await assert.rejects(()=>db.query('select public.platform_join()'),/permission denied/);
    await assert.rejects(()=>db.query('select public.platform_update_order_snapshot(null,null,null)'),/permission denied/);
  } finally {await db.close();}
});
