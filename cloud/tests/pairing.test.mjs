// Real PostgreSQL WASM behavior; all identities and codes are disposable fixtures.
import {PGlite} from '@electric-sql/pglite';
import {readFile} from 'node:fs/promises';
import {randomUUID} from 'node:crypto';
import {test} from 'node:test';
import assert from 'node:assert/strict';

const migration = new URL('../supabase/migrations/202611110003_device_pairing.sql', import.meta.url);
const owner='00000000-0000-4000-8000-000000000001', other='00000000-0000-4000-8000-000000000002';
const win='10000000-0000-4000-8000-000000000001', win2='10000000-0000-4000-8000-000000000002';
const phones=Array.from({length:8},(_,i)=>`20000000-0000-4000-8000-${String(i+1).padStart(12,'0')}`);
const device='30000000-0000-4000-8000-000000000001', device2='30000000-0000-4000-8000-000000000002';
const settings={operation_mode:'scavenge',time_slots:['19:00-20:00'],monitor_duration_seconds:900,
  allow_different_courts:true,allow_single_fallback:true,display_name:'offline',
  court_groups:{high:[],normal:'ABCD'.split('').flatMap(a=>Array.from({length:8},(_,i)=>a+(i+1))),low:[],excluded:[]}};

async function setup({apply=true, publication}={}) {
  const db=new PGlite();
  await db.exec(`create role anon;create role authenticated;create role service_role bypassrls;
    create schema auth;create table auth.users(id uuid primary key);
    create function auth.uid() returns uuid language sql stable as
      $$ select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid $$;
    create function auth.jwt() returns jsonb language sql stable as
      $$ select jsonb_build_object('session_id',current_setting('request.jwt.claim.session_id',true)) $$;
    grant usage on schema auth to authenticated,anon;
    grant execute on function auth.uid(),auth.jwt() to authenticated,anon;`);
  for(const name of ['202611110001_control_plane.sql','202611110002_order_snapshot.sql'])
    await db.exec(await readFile(new URL('../supabase/migrations/'+name,import.meta.url),'utf8'));
  if(publication) await db.exec(publication);
  if(apply) await db.exec(await readFile(migration,'utf8').catch(e=>e.code==='ENOENT'?'':Promise.reject(e)));
  async function asUser(uid,sid,sql,args=[]) {
    await db.exec('set role authenticated');
    await db.query("select set_config('request.jwt.claim.sub',$1,false),set_config('request.jwt.claim.session_id',$2,false)",[uid,sid]);
    try{return await db.query(sql,args);}finally{await db.exec('reset role');}
  }
  const rpc=async(uid,sid,name,args=[])=>(await asUser(uid,sid,`select public.${name}(${args.map((_,i)=>'$'+(i+1)).join(',')}) as value`,args)).rows[0].value;
  await db.query('insert into auth.users values($1),($2)',[owner,other]);
  await rpc(owner,win,'platform_join');await rpc(other,other,'platform_join');
  await rpc(owner,win,'platform_register_device',[device,'offline Windows']);
  await rpc(owner,win2,'platform_register_device',[device2,'second Windows']);
  const dates=(await db.query("select (clock_timestamp() at time zone 'Asia/Shanghai')::date::text as today,((clock_timestamp() at time zone 'Asia/Shanghai')::date+1)::text as tomorrow")).rows[0];
  return {db,asUser,rpc,...dates,
    state:(sid=win)=>rpc(owner,sid,'platform_pairing_state',[device]),
    issue:(code='123456',generation=randomUUID())=>rpc(owner,win,'platform_issue_pairing',[device,code,generation]),
    pair:(sid,code,trust=false,label='offline phone')=>rpc(owner,sid,'platform_pair_device',[device,code,trust,label]),
    create:async(sid,request=randomUUID(),dev=device,config=settings,day=dates.tomorrow)=>(await asUser(owner,sid,'select * from public.platform_create_task($1,$2,$3,$4,$5)',[request,'windows',dev,day,config])).rows[0],
  };
}

test('003 pairing, durable throttling, independent grants and target-scoped control',async t=>{
  const f=await setup();const {db,rpc,asUser}=f;
  try {
    await t.test('unpaired phone cannot create, stop or read a Windows task; original Windows works',async()=>{
      await assert.rejects(()=>f.create(phones[0]),/配对|授权/);
      const task=await f.create(win);
      assert.equal((await asUser(owner,win,'select * from public.platform_tasks')).rows.length,1);
      assert.equal((await asUser(owner,phones[0],'select * from public.platform_tasks')).rows.length,0);
      assert.equal((await asUser(owner,win2,'select * from public.platform_tasks')).rows.length,0);
      await assert.rejects(()=>rpc(owner,phones[0],'platform_request_stop',[task.id]),/配对|授权/);
      assert.equal((await rpc(owner,win,'platform_can_control',[device])),true);
      assert.equal((await rpc(owner,phones[0],'platform_can_control',[device])),false);
      await rpc(owner,win,'platform_request_stop',[task.id]);
    });
    await db.exec('delete from public.platform_tasks');

    await t.test('date_choice is optional for legacy settings and consistent when provided',async()=>{
      await rpc(owner,win,'platform_save_config',[settings,0]);
      assert.equal(Object.hasOwn((await asUser(owner,win,'select settings from public.platform_configs')).rows[0].settings,'date_choice'),false);
      await rpc(owner,win,'platform_save_config',[{...settings,date_choice:'今天'},1]);
      await rpc(owner,win,'platform_save_config',[{...settings,date_choice:'明天'},2]);
      await assert.rejects(()=>rpc(owner,win,'platform_save_config',[{...settings,date_choice:'other'},3]),/日期/);
      await assert.rejects(()=>rpc(owner,win,'platform_save_config',[{...settings,operation_mode:'release',date_choice:'今天'},3]),/日期/);
      await assert.rejects(()=>f.create(win,randomUUID(),device,{...settings,date_choice:'今天'},f.tomorrow),/日期/);
      const task=await f.create(win,randomUUID(),device,{...settings,date_choice:'今天'},f.today);
      assert.equal(task.target_date.toISOString().slice(0,10),f.today);
      await rpc(owner,win,'platform_request_stop',[task.id]);
    });

    await t.test('only executor issues six ASCII digits; generation replay never extends or changes the code',async()=>{
      const absent=await f.state();assert.equal(absent.reason,'no_code');assert.equal(absent.completed_generation,null);
      await assert.rejects(()=>rpc(owner,phones[0],'platform_issue_pairing',[device,'123456',randomUUID()]),/Windows|主机|会话/);
      await assert.rejects(()=>f.issue('１２３４５６'),/六位|6位/);
      const generation=randomUUID(), issued=await f.issue('123456',generation);
      assert.equal(issued.available,true);assert.equal(issued.generation,generation);
      assert.ok(issued.expires-issued.server_time>299 && issued.expires-issued.server_time<=300);
      assert.equal((await f.issue('123456',generation)).expires,issued.expires);
      await assert.rejects(()=>f.issue('654321',generation),/编号|generation|配对码/);
      await assert.rejects(()=>rpc(owner,phones[0],'platform_revoke_pairing_code',[device,generation]),/Windows|主机|会话/);
      await assert.rejects(()=>rpc(other,other,'platform_revoke_pairing_code',[device,generation]),/Windows|主机|会话/);
      assert.equal((await f.state()).available,true);
      const stored=(await db.query('select * from public.platform_pair_codes where device_id=$1',[device])).rows[0];
      assert.equal(Object.values(stored).some(v=>v==='123456'),false);
      assert.equal(stored.code_hash.length,32);
      for(const key of ['code','code_hash','salt','auth_session_id'])assert.equal(Object.hasOwn(issued,key),false);
      await assert.rejects(()=>rpc(other,other,'platform_pairing_state',[device]),/归属|本人|授权/);
      await assert.rejects(()=>rpc(owner,phones[0],'platform_list_controls',[device]),/Windows|主机|会话/);
    });

    await t.test('five wrong attempts persist and cool down; issuing a new code cannot erase that cooldown',async()=>{
      await f.issue('234567');
      for(let i=1;i<=5;i++) {
        const result=await f.pair(phones[0],'000000');
        assert.equal(result.ok,false);assert.equal(result.reason,'invalid_code');
        if(i===5)assert.ok(result.retry_after>=29 && result.retry_after<=30);
      }
      assert.equal((await db.query('select total_attempts from public.platform_pair_codes where device_id=$1',[device])).rows[0].total_attempts,5);
      assert.equal((await f.pair(phones[0],'234567')).reason,'cooldown');
      await f.issue('345678');
      assert.equal((await f.pair(phones[0],'345678')).reason,'cooldown');
      assert.equal((await db.query('select total_attempts from public.platform_pair_codes where device_id=$1',[device])).rows[0].total_attempts,0);
      await db.query("update public.platform_pair_limits set cooldown_until=clock_timestamp()-interval '1 second' where device_id=$1",[device]);
      const invalid=await f.pair(phones[0],'000000');assert.equal(invalid.reason,'invalid_code');assert.equal(invalid.retry_after,0);
    });

    await t.test('ten wrong attempts across sessions exhaust this generation without completion',async()=>{
      const issued=await f.issue('456789');
      for(const sid of [phones[1],phones[2]])for(let i=0;i<5;i++)assert.equal((await f.pair(sid,'000000')).reason,'invalid_code');
      const state=await f.state();assert.equal(state.available,false);assert.equal(state.reason,'exhausted');assert.equal(state.completed_generation,null);
      assert.equal((await f.pair(phones[3],'456789')).reason,'exhausted');
      assert.equal((await db.query('select total_attempts from public.platform_pair_codes where generation=$1',[issued.generation])).rows[0].total_attempts,10);
    });

    let temporary, trusted;
    await t.test('real pairing consumes once, records generation, and creates fixed 12h or 3d grants',async()=>{
      const first=await f.issue('567890');
      temporary=await f.pair(phones[3],'567890');assert.equal(temporary.ok,true);assert.equal(temporary.trusted,false);
      const serverTime=(await f.state()).server_time;assert.ok(temporary.expires-serverTime>43195 && temporary.expires-serverTime<=43200);
      assert.equal((await f.state()).completed_generation,first.generation);
      assert.equal((await f.state()).paired,false);
      assert.equal((await f.state(phones[3])).paired,true);
      assert.equal((await f.pair(phones[4],'567890')).reason,'used');
      const replay=await f.pair(phones[3],'567890',true,'changed label');assert.deepEqual(replay,temporary);
      const second=await f.issue('678901');
      assert.equal((await f.state()).completed_generation,null);assert.equal((await f.state(phones[3])).paired,true);
      assert.deepEqual(await f.pair(phones[3],'678901',true),temporary);
      assert.equal((await f.state()).completed_generation,null,'an existing grant replay must not consume the new code');
      trusted=await f.pair(phones[4],'678901',true);assert.equal(trusted.ok,true);assert.equal(trusted.trusted,true);
      const time=(await f.state()).server_time;assert.ok(trusted.expires-time>259195 && trusted.expires-time<=259200);
      assert.equal((await f.state()).completed_generation,second.generation);
      assert.equal((await rpc(owner,phones[3],'platform_can_control',[device2])),false);
    });

    await t.test('revocation removes read/create/stop permission but preserves accepted autonomous execution',async()=>{
      const request=randomUUID(), task=await f.create(phones[3],request);
      const claimed=(await asUser(owner,win,'select * from public.platform_claim_windows($1,$2)',[task.id,device])).rows[0];
      await rpc(owner,win,'platform_update_task',[task.id,claimed.lease_token,'running',{}]);
      assert.equal((await asUser(owner,phones[3],'select * from public.platform_tasks where id=$1',[task.id])).rows.length,1);
      await assert.rejects(()=>f.create(phones[3],randomUUID(),device2),/配对|授权/);
      await assert.rejects(()=>rpc(other,other,'platform_revoke_control',[temporary.control_id]),/归属|授权/);
      await assert.rejects(()=>rpc(owner,phones[0],'platform_revoke_control',[trusted.control_id]),/归属|授权/);
      await rpc(owner,phones[3],'platform_revoke_control',[temporary.control_id]);
      assert.equal((await db.query('select state from public.platform_tasks where id=$1',[task.id])).rows[0].state,'running');
      assert.equal((await asUser(owner,phones[3],'select * from public.platform_tasks where id=$1',[task.id])).rows.length,0);
      await assert.rejects(()=>f.create(phones[3],request),/配对|授权/);
      await assert.rejects(()=>rpc(owner,phones[3],'platform_request_stop',[task.id]),/配对|授权/);
      assert.equal((await asUser(owner,phones[4],'select * from public.platform_tasks where id=$1',[task.id])).rows.length,1);
      const controls=await rpc(owner,win,'platform_list_controls',[device]);assert.ok(controls.length>=2);
      assert.equal(controls.some(c=>Object.hasOwn(c,'auth_session_id') || Object.hasOwn(c,'session_id')),false);
      await rpc(owner,win,'platform_revoke_control',[trusted.control_id]);
      assert.equal((await db.query('select state from public.platform_tasks where id=$1',[task.id])).rows[0].state,'running');
      assert.equal((await rpc(owner,phones[4],'platform_can_control',[device])),false);
      await rpc(owner,win,'platform_request_stop',[task.id]);
      await rpc(owner,win,'platform_update_task',[task.id,claimed.lease_token,'stopped',{}]);
    });

    await t.test('expired grants need a new code; offline devices preserve existing grants; stale revoke cannot touch a new generation',async()=>{
      await f.issue('789012');const old=await f.pair(phones[5],'789012');
      await db.query("update public.platform_control_sessions set created_at=clock_timestamp()-interval '13 hours',expires_at=clock_timestamp()-interval '1 second' where id=$1",[old.control_id]);
      assert.equal((await f.state(phones[5])).paired,false);assert.equal((await rpc(owner,phones[5],'platform_can_control',[device])),false);
      assert.equal((await f.pair(phones[5],'789012')).ok,false);
      const fresh=await f.issue('890123'), renewed=await f.pair(phones[5],'890123',true);assert.equal(renewed.ok,true);assert.notEqual(renewed.control_id,old.control_id);
      const next=await f.issue('901234');
      await rpc(owner,win,'platform_revoke_pairing_code',[device,fresh.generation]);
      assert.equal((await f.state()).generation,next.generation);assert.equal((await f.state()).available,true);
      await db.query("update public.platform_devices set last_seen=clock_timestamp()-interval '46 seconds' where id=$1",[device]);
      const offline=await f.state(phones[5]);assert.equal(offline.available,false);assert.equal(offline.reason,'offline');assert.equal(offline.paired,true);
      assert.deepEqual(await f.pair(phones[5],'890123'),renewed);
      assert.equal((await f.pair(phones[6],'901234')).reason,'offline');
      await db.query('update public.platform_devices set last_seen=clock_timestamp() where id=$1',[device]);
      await rpc(owner,win,'platform_revoke_pairing_code',[device,next.generation]);
      assert.equal((await f.state()).available,false);assert.equal((await f.state()).completed_generation,null);
      await f.issue('012345');await db.query("update public.platform_pair_codes set expires_at=clock_timestamp()-interval '1 second' where device_id=$1",[device]);
      assert.equal((await f.state()).reason,'expired');assert.equal((await f.pair(phones[7],'012345')).reason,'expired');
    });

    await t.test('private tables have RLS and no user or anonymous direct access',async()=>{
      for(const name of ['platform_pair_codes','platform_pair_limits','platform_control_sessions']) {
        assert.equal((await db.query('select relrowsecurity from pg_class where oid=$1::regclass',['public.'+name])).rows[0].relrowsecurity,true);
        await assert.rejects(()=>asUser(owner,win,`select * from public.${name}`),/permission denied/);
        await assert.rejects(()=>asUser(owner,win,`delete from public.${name}`),/permission denied/);
        assert.equal((await db.query('select has_table_privilege($1,$2,$3) as allowed',['authenticated','public.'+name,'INSERT,UPDATE,DELETE'])).rows[0].allowed,false);
      }
      const denied=await rpc(other,other,'platform_pair_device',[device,'012345',false,'other']);assert.equal(denied.ok,false);assert.equal(denied.reason,'forbidden');
      await db.exec('set role anon');
      try {
        for(const name of ['platform_pair_codes','platform_pair_limits','platform_control_sessions'])
          await assert.rejects(()=>db.query(`select * from public.${name}`),/permission denied/);
        await assert.rejects(()=>db.query('select public.platform_can_control($1)',[device]),/permission denied/);
        await assert.rejects(()=>db.query('select public.platform_pair_device($1,$2,false,$3)',[device,'012345','anon']),/permission denied/);
      }finally{await db.exec('reset role');}
    });

    await t.test('executor lists at most the newest 32 grants without session identifiers',async()=>{
      for(let i=0;i<36;i++) await db.query(`insert into public.platform_control_sessions(device_id,owner_id,auth_session_id,label,trusted,created_at,expires_at)
        values($1,$2,$3,$4,false,clock_timestamp()-make_interval(secs=>$5),clock_timestamp()+interval '12 hours')`,
        [device,owner,randomUUID(),'history-'+i,40-i]);
      const controls=await rpc(owner,win,'platform_list_controls',[device]);
      assert.equal(controls.length,32);
      for(let i=1;i<controls.length;i++)assert.ok(controls[i-1].created>=controls[i].created);
      for(const item of controls)assert.deepEqual(Object.keys(item).sort(),['created','expires','id','label','revoked','trusted']);
    });

    await t.test('device revocation invalidates phone grants only for that target',async()=>{
      assert.equal(await rpc(owner,phones[5],'platform_can_control',[device]),true);
      await rpc(owner,win,'platform_revoke_device',[device]);
      assert.equal(await rpc(owner,phones[5],'platform_can_control',[device]),false);
      const state=await f.state(phones[5]);assert.equal(state.paired,false);assert.equal(state.reason,'revoked');
      assert.equal((await asUser(owner,phones[5],'select * from public.platform_tasks')).rows.length,0);
      await assert.rejects(()=>f.create(phones[5]),/授权|配对/);
      assert.equal(await rpc(owner,win2,'platform_can_control',[device2]),true);
    });
  } finally {await db.close();}
});

test('two registered owners have isolated device grants, task reads and revocation after reconnect',async()=>{
  const f=await setup();const {db,rpc,asUser}=f;
  const foreignDevice='30000000-0000-4000-8000-000000000099', foreignPhone=phones[7];
  try {
    await rpc(other,other,'platform_register_device',[foreignDevice,'account B Windows']);
    await f.issue('123456');const grantA=await f.pair(phones[0],'123456',true);
    await rpc(other,other,'platform_issue_pairing',[foreignDevice,'654321',randomUUID()]);
    const grantB=await rpc(other,foreignPhone,'platform_pair_device',[foreignDevice,'654321',true,'account B phone']);
    assert.equal(grantA.ok,true);assert.equal(grantB.ok,true);
    const taskA=await f.create(phones[0]);
    const taskB=(await asUser(other,foreignPhone,'select * from public.platform_create_task($1,$2,$3,$4,$5)',[randomUUID(),'windows',foreignDevice,f.tomorrow,settings])).rows[0];
    assert.deepEqual((await asUser(owner,phones[0],'select id from public.platform_devices order by id')).rows.map(x=>x.id),[device,device2]);
    assert.deepEqual((await asUser(other,foreignPhone,'select id from public.platform_devices')).rows.map(x=>x.id),[foreignDevice]);
    assert.deepEqual((await asUser(owner,phones[0],'select id from public.platform_tasks')).rows.map(x=>x.id),[taskA.id]);
    assert.deepEqual((await asUser(other,foreignPhone,'select id from public.platform_tasks')).rows.map(x=>x.id),[taskB.id]);
    assert.equal(await rpc(owner,phones[0],'platform_can_control',[foreignDevice]),false);
    assert.equal(await rpc(other,foreignPhone,'platform_can_control',[device]),false);
    await assert.rejects(()=>rpc(owner,phones[0],'platform_request_stop',[taskB.id]),/本人|授权|配对|任务/);
    await assert.rejects(()=>rpc(other,foreignPhone,'platform_revoke_control',[grantA.control_id]),/归属|授权/);
    const before=await f.state(phones[0]);
    await db.query("update public.platform_devices set last_seen=clock_timestamp()-interval '46 seconds' where id=$1",[device]);
    const offline=await f.state(phones[0]);assert.equal(offline.paired,true);assert.equal(offline.reason,'offline');assert.equal(offline.session_expires,before.session_expires);
    await db.query('update public.platform_devices set last_seen=clock_timestamp() where id=$1',[device]);
    assert.equal((await f.state(phones[0])).paired,true);
    await rpc(owner,win,'platform_revoke_control',[grantA.control_id]);
    assert.equal((await f.state(phones[0])).paired,false);
    assert.equal((await asUser(owner,phones[0],'select id from public.platform_tasks')).rows.length,0);
    await assert.rejects(()=>f.create(phones[0]),/授权|配对/);
    assert.equal((await rpc(other,foreignPhone,'platform_pairing_state',[foreignDevice])).paired,true);
    assert.equal((await db.query('select state from public.platform_tasks where id=$1',[taskB.id])).rows[0].state,'queued');
  } finally {await db.close();}
});

test('003 publication adds only missing public control tables, never pairing secrets',async()=>{
  const f=await setup({apply:false,publication:'create publication supabase_realtime for table public.platform_profiles,public.platform_devices'});
  try {
    await f.rpc(owner,win,'platform_save_config',[settings,0]);
    await f.db.exec(await readFile(migration,'utf8').catch(e=>e.code==='ENOENT'?'':Promise.reject(e)));
    const tables=(await f.db.query("select tablename from pg_publication_tables where pubname='supabase_realtime' order by tablename")).rows.map(r=>r.tablename);
    assert.deepEqual(tables,['platform_devices','platform_profiles','platform_tasks']);
    assert.deepEqual((await f.asUser(owner,win,'select settings from public.platform_configs')).rows[0].settings,settings);
    assert.equal(await f.rpc(owner,win,'platform_can_control',[device]),true);
    assert.equal((await f.state()).reason,'no_code');
  } finally {await f.db.close();}
});

test('003 refuses schema-wide realtime publication instead of publishing pairing secrets',async()=>{
  const f=await setup({apply:false,publication:'create publication supabase_realtime for tables in schema public'});
  try {
    const sql=await readFile(migration,'utf8');
    await assert.rejects(()=>f.db.exec(sql),/publication|发布/);
    await f.db.exec('rollback');
    assert.equal((await f.db.query("select to_regclass('public.platform_pair_codes') as name")).rows[0].name,null);
  } finally {await f.db.close();}
});

test('003 refuses an all-tables publication instead of exposing private pairing tables',async()=>{
  const f=await setup({apply:false,publication:'create publication supabase_realtime for all tables'});
  try {
    const sql=await readFile(migration,'utf8').catch(e=>e.code==='ENOENT'?'':Promise.reject(e));
    await assert.rejects(()=>f.db.exec(sql),/publication|发布/);
    await f.db.exec('rollback');
    assert.equal((await f.db.query("select to_regclass('public.platform_pair_codes') as name")).rows[0].name,null);
  } finally {await f.db.close();}
});
