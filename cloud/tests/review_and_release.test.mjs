// Incremental 004 offline PostgreSQL WASM tests: release-mode deadline & needs_review acknowledgement.
import {PGlite} from '@electric-sql/pglite';
import {readFile} from 'node:fs/promises';
import {randomUUID} from 'node:crypto';
import {test} from 'node:test';
import assert from 'node:assert/strict';

const owner='00000000-0000-4000-8000-000000000001', other='00000000-0000-4000-8000-000000000002';
const win='10000000-0000-4000-8000-000000000001', phone='20000000-0000-4000-8000-000000000001', unpaired='20000000-0000-4000-8000-000000000002';
const device='30000000-0000-4000-8000-000000000001';
const baseGroups={high:['B6'],normal:'ABCD'.split('').flatMap(a=>Array.from({length:8},(_,i)=>a+(i+1))).filter(x=>x!=='B6'),low:[],excluded:[]};

async function setup() {
  const db=new PGlite();
  await db.exec(`create role anon;create role authenticated;create role service_role bypassrls;
    create schema auth;create table auth.users(id uuid primary key);
    create function auth.uid() returns uuid language sql stable as
      $$ select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid $$;
    create function auth.jwt() returns jsonb language sql stable as
      $$ select jsonb_build_object('session_id',current_setting('request.jwt.claim.session_id',true)) $$;
    grant usage on schema auth to authenticated,anon;
    grant execute on function auth.uid(),auth.jwt() to authenticated,anon;`);
  for(const name of [
    '202611110001_control_plane.sql',
    '202611110002_order_snapshot.sql',
    '202611110003_device_pairing.sql',
    '202611110004_release_deadline_and_review.sql',
  ]) {
    await db.exec(await readFile(new URL('../supabase/migrations/'+name,import.meta.url),'utf8'));
  }
  async function asUser(uid,sid,sql,args=[]) {
    await db.exec('set role authenticated');
    await db.query("select set_config('request.jwt.claim.sub',$1,false),set_config('request.jwt.claim.session_id',$2,false)",[uid,sid]);
    try{return await db.query(sql,args);}finally{await db.exec('reset role');}
  }
  const rpc=async(uid,sid,name,args=[])=>(await asUser(uid,sid,`select public.${name}(${args.map((_,i)=>'$'+(i+1)).join(',')}) as value`,args)).rows[0].value;
  await db.query('insert into auth.users values($1),($2)',[owner,other]);
  await rpc(owner,win,'platform_join');await rpc(other,other,'platform_join');
  await rpc(owner,win,'platform_register_device',[device,'offline Windows']);
  await rpc(owner,win,'platform_issue_pairing',[device,'123456',randomUUID()]);
  await rpc(owner,phone,'platform_pair_device',[device,'123456',false,'paired phone']);
  const dates=(await db.query("select (clock_timestamp() at time zone 'Asia/Shanghai')::date::text as today,((clock_timestamp() at time zone 'Asia/Shanghai')::date+1)::text as tomorrow")).rows[0];
  return {db,asUser,rpc,...dates};
}

test('004 release mode anchors deadline at expected 12:30 release when started early, and stays >= now+duration',async()=>{
  const {db,asUser,tomorrow}=await setup();
  try {
    const releaseSettings={operation_mode:'release',date_choice:'明天',time_slots:['19:00-20:00'],monitor_duration_seconds:1800,
      allow_different_courts:true,allow_single_fallback:true,display_name:'测试',court_groups:baseGroups};
    const task=(await asUser(owner,phone,'select * from public.platform_create_task($1,$2,$3,$4,$5)',
      [randomUUID(),'windows',device,tomorrow,releaseSettings])).rows[0];
    const expected=(await db.query(
      "select greatest($1::timestamptz, ((($2::date - 1)::timestamp + time '12:30') at time zone 'Asia/Shanghai')) + interval '1800 seconds' as deadline",
      [task.created_at,tomorrow])).rows[0].deadline;
    assert.ok(Math.abs(new Date(task.deadline).getTime()-new Date(expected).getTime())<2000,
      `expected release deadline near ${expected}, got ${task.deadline}`);
  } finally {await db.close();}
});

test('004 platform_acknowledge_review unlocks needs_review only for authorized device controllers without mutating orders',async()=>{
  const {db,asUser,rpc,tomorrow}=await setup();
  try {
    const scavengeSettings={operation_mode:'scavenge',date_choice:'明天',time_slots:['19:00-20:00'],monitor_duration_seconds:900,
      allow_different_courts:true,allow_single_fallback:true,display_name:'测试',court_groups:baseGroups};
    const task=(await asUser(owner,phone,'select * from public.platform_create_task($1,$2,$3,$4,$5)',
      [randomUUID(),'windows',device,tomorrow,scavengeSettings])).rows[0];
    const claimed=(await asUser(owner,win,'select * from public.platform_claim_windows($1,$2)',[task.id,device])).rows[0];
    // 非 needs_review 状态不可解除
    await assert.rejects(()=>asUser(owner,phone,'select * from public.platform_acknowledge_review($1)',[task.id]),/仅待核验/);
    // 模拟租约失联进入 needs_review
    await db.query("update public.platform_tasks set lease_until=clock_timestamp()-interval '1 second' where id=$1",[task.id]);
    await rpc(owner,win,'platform_reconcile');
    const before=(await asUser(owner,phone,'select * from public.platform_tasks where id=$1',[task.id])).rows[0];
    assert.equal(before.state,'needs_review');
    // 跨账号、未配对手机与匿名角色均被拒绝
    await assert.rejects(()=>asUser(other,other,'select * from public.platform_acknowledge_review($1)',[task.id]),/不属于/);
    await assert.rejects(()=>asUser(owner,unpaired,'select * from public.platform_acknowledge_review($1)',[task.id]),/授权|配对/);
    await db.exec('set role anon');
    try { await assert.rejects(()=>db.query('select public.platform_acknowledge_review($1)',[task.id]),/permission denied/); }
    finally { await db.exec('reset role'); }
    // 已配对手机确认解除
    const cleared=(await asUser(owner,phone,'select * from public.platform_acknowledge_review($1)',[task.id])).rows[0];
    assert.equal(cleared.state,'stopped');
    for(const field of ['deadline','lease_token','lease_until']) {
      assert.equal(String(cleared[field]),String(before[field]),`${field} 不得修改`);
    }
    // 解除后同日期可再次创建新任务
    const next=(await asUser(owner,phone,'select * from public.platform_create_task($1,$2,$3,$4,$5)',
      [randomUUID(),'windows',device,tomorrow,scavengeSettings])).rows[0];
    assert.equal(next.state,'queued');
  } finally {await db.close();}
});
