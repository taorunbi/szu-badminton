-- Incremental 003: authenticated device pairing and device-scoped phone control.
-- OFFLINE ONLY until separately approved. Never reapply or edit deployed 001/002.
begin;

alter table public.platform_devices
  add column pair_generation uuid,
  add column pair_expires timestamptz,
  add column pair_completed_generation uuid;

create table public.platform_pair_codes (
  device_id uuid primary key,
  owner_id uuid not null,
  generation uuid not null,
  salt uuid not null,
  code_hash bytea not null check(octet_length(code_hash)=32),
  expires_at timestamptz not null,
  total_attempts integer not null default 0 check(total_attempts between 0 and 10),
  consumed_at timestamptz,
  revoked_at timestamptz,
  foreign key(device_id,owner_id) references public.platform_devices(id,owner_id) on delete cascade
);
create table public.platform_pair_limits (
  device_id uuid not null,
  owner_id uuid not null,
  auth_session_id uuid not null,
  failed_attempts bigint not null default 0 check(failed_attempts>=0),
  cooldown_until timestamptz,
  primary key(device_id,owner_id,auth_session_id),
  foreign key(device_id,owner_id) references public.platform_devices(id,owner_id) on delete cascade
);
create table public.platform_control_sessions (
  id uuid primary key default gen_random_uuid(),
  device_id uuid not null,
  owner_id uuid not null,
  auth_session_id uuid not null,
  label text not null check(length(label) between 1 and 60),
  trusted boolean not null,
  created_at timestamptz not null default clock_timestamp(),
  expires_at timestamptz not null,
  revoked_at timestamptz,
  foreign key(device_id,owner_id) references public.platform_devices(id,owner_id) on delete cascade,
  check(expires_at>created_at)
);
create index platform_control_lookup on public.platform_control_sessions(owner_id,device_id,auth_session_id,expires_at);
alter table public.platform_pair_codes enable row level security;
alter table public.platform_pair_limits enable row level security;
alter table public.platform_control_sessions enable row level security;
revoke all on public.platform_pair_codes,public.platform_pair_limits,public.platform_control_sessions from public,anon,authenticated;

create function public.platform_can_control(p_device uuid) returns boolean
language sql stable security definer set search_path='' as $$
  select exists(select 1 from public.platform_devices d
    where d.id=p_device and d.owner_id=public.platform_identity() and d.revoked_at is null
      and (d.auth_session_id::text=auth.jwt()->>'session_id' or exists(
        select 1 from public.platform_control_sessions c
        where c.device_id=d.id and c.owner_id=d.owner_id
          and c.auth_session_id::text=auth.jwt()->>'session_id'
          and c.revoked_at is null and c.expires_at>clock_timestamp())))
$$;

create function public.platform_pairing_state(p_device uuid) returns jsonb
language plpgsql security definer set search_path='' as $$
declare who uuid:=public.platform_identity(); sid text:=auth.jwt()->>'session_id';
  d public.platform_devices; code public.platform_pair_codes;
  lim public.platform_pair_limits; grant_row public.platform_control_sessions;
  current_time_at timestamptz:=clock_timestamp(); reason text; message text; retry integer:=0;
begin
  select * into d from public.platform_devices where id=p_device and owner_id=who;
  if not found then raise exception '设备不属于本人或登录授权已失效'; end if;
  select * into code from public.platform_pair_codes where device_id=d.id and owner_id=who;
  select * into lim from public.platform_pair_limits
    where device_id=d.id and owner_id=who and auth_session_id::text=sid;
  select * into grant_row from public.platform_control_sessions
    where device_id=d.id and owner_id=who and auth_session_id::text=sid
      and revoked_at is null and expires_at>current_time_at order by created_at desc,id limit 1;
  retry:=coalesce(ceil(greatest(0,extract(epoch from lim.cooldown_until-current_time_at)))::integer,0);
  if d.revoked_at is not null then reason:='revoked';message:='该电脑授权已撤销';
  elsif d.last_seen<=current_time_at-interval '45 seconds' then reason:='offline';message:='目标电脑离线，已有手机授权仍按原期限保留';
  elsif retry>0 then reason:='cooldown';message:='错误次数过多，请等待冷却结束';
  elsif code.device_id is null then reason:='no_code';message:='请在目标电脑生成配对码';
  elsif code.revoked_at is not null then reason:='revoked';message:='配对码已撤销，请在电脑重新生成';
  elsif code.expires_at<=current_time_at then reason:='expired';message:='配对码已过期，请在电脑重新生成';
  elsif code.consumed_at is not null then reason:='used';message:='配对码已使用，不能再次兑换';
  elsif code.total_attempts>=10 then reason:='exhausted';message:='配对码尝试次数已耗尽，请在电脑重新生成';
  else reason:='available';message:='目标电脑在线，可输入六位配对码';end if;
  return jsonb_build_object('available',reason='available',
    'paired',grant_row.id is not null and d.revoked_at is null,
    'trusted',coalesce(grant_row.trusted,false),
    'expires',coalesce(extract(epoch from code.expires_at),0),
    'session_expires',extract(epoch from grant_row.expires_at),
    'retry_after',retry,'server_time',extract(epoch from current_time_at),
    'generation',d.pair_generation,'completed_generation',d.pair_completed_generation,
    'reason',reason,'message',message);
end $$;

create function public.platform_issue_pairing(p_device uuid,p_code text,p_generation uuid) returns jsonb
language plpgsql security definer set search_path='' as $$
declare who uuid:=public.platform_identity(); d public.platform_devices;
  code public.platform_pair_codes; new_salt uuid; expiry timestamptz;
begin
  select * into d from public.platform_devices where id=p_device and owner_id=who and revoked_at is null for update;
  if not found or d.auth_session_id::text is distinct from auth.jwt()->>'session_id' then
    raise exception '仅目标Windows主机会话可管理配对码';end if;
  if p_code is null or length(p_code)<>6 or p_code!~'^[0-9]{6}$' or p_generation is null then
    raise exception '请生成六位ASCII数字配对码和有效请求编号';end if;
  select * into code from public.platform_pair_codes where device_id=d.id for update;
  if found and code.generation=p_generation then
    if code.code_hash<>sha256(convert_to(code.salt::text||':'||d.id::text||':'||p_generation::text||':'||p_code,'UTF8')) then
      raise exception '同一配对请求编号不能更换配对码';end if;
    return public.platform_pairing_state(d.id);
  end if;
  new_salt:=gen_random_uuid();expiry:=clock_timestamp()+interval '5 minutes';
  insert into public.platform_pair_codes(device_id,owner_id,generation,salt,code_hash,expires_at)
    values(d.id,who,p_generation,new_salt,
      sha256(convert_to(new_salt::text||':'||d.id::text||':'||p_generation::text||':'||p_code,'UTF8')),expiry)
    on conflict(device_id) do update set generation=excluded.generation,salt=excluded.salt,
      code_hash=excluded.code_hash,expires_at=excluded.expires_at,total_attempts=0,consumed_at=null,revoked_at=null;
  update public.platform_devices set pair_generation=p_generation,pair_expires=expiry,pair_completed_generation=null where id=d.id;
  -- Deliberately do not touch session cooldowns or existing control grants.
  return public.platform_pairing_state(d.id);
end $$;

create function public.platform_pair_device(p_device uuid,p_code text,p_trust boolean,p_label text) returns jsonb
language plpgsql security definer set search_path='' as $$
declare who uuid:=public.platform_identity(); sid text:=auth.jwt()->>'session_id';
  d public.platform_devices; code public.platform_pair_codes; lim public.platform_pair_limits;
  grant_row public.platform_control_sessions; current_time_at timestamptz; retry integer:=0;
begin
  if who is null then return jsonb_build_object('ok',false,'reason','unauthenticated','message','请重新登录平台','retry_after',0);end if;
  select * into d from public.platform_devices where id=p_device and owner_id=who for update;
  if not found or d.revoked_at is not null then
    return jsonb_build_object('ok',false,'reason','forbidden','message','目标设备不属于本人或授权已撤销','retry_after',0);end if;
  if p_trust is null or p_label is null or length(p_label) not between 1 and 60 then
    return jsonb_build_object('ok',false,'reason','invalid_request','message','手机标签或信任设置不合法','retry_after',0);end if;
  current_time_at:=clock_timestamp();
  select * into grant_row from public.platform_control_sessions
    where device_id=d.id and owner_id=who and auth_session_id::text=sid
      and revoked_at is null and expires_at>current_time_at order by created_at desc,id limit 1;
  if found then return jsonb_build_object('ok',true,'expires',extract(epoch from grant_row.expires_at),
    'trusted',grant_row.trusted,'control_id',grant_row.id);end if;
  if d.last_seen<=current_time_at-interval '45 seconds' then
    return jsonb_build_object('ok',false,'reason','offline','message','目标电脑离线，请先在电脑打开控制台','retry_after',0);end if;
  insert into public.platform_pair_limits(device_id,owner_id,auth_session_id)
    values(d.id,who,sid::uuid) on conflict do nothing;
  select * into lim from public.platform_pair_limits where device_id=d.id and owner_id=who and auth_session_id=sid::uuid for update;
  retry:=coalesce(ceil(greatest(0,extract(epoch from lim.cooldown_until-current_time_at)))::integer,0);
  if retry>0 then return jsonb_build_object('ok',false,'reason','cooldown','message','错误次数过多，请等待冷却结束','retry_after',retry);end if;
  select * into code from public.platform_pair_codes where device_id=d.id and owner_id=who for update;
  if not found then return jsonb_build_object('ok',false,'reason','no_code','message','请在目标电脑生成配对码','retry_after',0);end if;
  if code.revoked_at is not null then return jsonb_build_object('ok',false,'reason','revoked','message','配对码已撤销，请重新生成','retry_after',0);end if;
  if code.expires_at<=current_time_at then return jsonb_build_object('ok',false,'reason','expired','message','配对码已过期，请重新生成','retry_after',0);end if;
  if code.consumed_at is not null then return jsonb_build_object('ok',false,'reason','used','message','配对码已使用','retry_after',0);end if;
  if code.total_attempts>=10 then return jsonb_build_object('ok',false,'reason','exhausted','message','配对码尝试次数已耗尽，请重新生成','retry_after',0);end if;
  if p_code is null or length(p_code)<>6 or p_code!~'^[0-9]{6}$' or
    code.code_hash<>sha256(convert_to(code.salt::text||':'||d.id::text||':'||code.generation::text||':'||p_code,'UTF8')) then
    update public.platform_pair_codes set total_attempts=total_attempts+1 where device_id=d.id;
    update public.platform_pair_limits set failed_attempts=failed_attempts+1,
      cooldown_until=case when (failed_attempts+1)%5=0 then current_time_at+interval '30 seconds' else cooldown_until end
      where device_id=d.id and owner_id=who and auth_session_id=sid::uuid returning * into lim;
    retry:=coalesce(ceil(greatest(0,extract(epoch from lim.cooldown_until-current_time_at)))::integer,0);
    return jsonb_build_object('ok',false,'reason','invalid_code','message','配对码不正确','retry_after',retry);
  end if;
  update public.platform_pair_codes set consumed_at=current_time_at where device_id=d.id;
  insert into public.platform_control_sessions(device_id,owner_id,auth_session_id,label,trusted,created_at,expires_at)
    values(d.id,who,sid::uuid,p_label,p_trust,current_time_at,
      current_time_at+case when p_trust then interval '3 days' else interval '12 hours' end) returning * into grant_row;
  update public.platform_devices set pair_completed_generation=code.generation where id=d.id and pair_generation=code.generation;
  return jsonb_build_object('ok',true,'expires',extract(epoch from grant_row.expires_at),
    'trusted',grant_row.trusted,'control_id',grant_row.id);
end $$;

create function public.platform_revoke_pairing_code(p_device uuid,p_generation uuid) returns jsonb
language plpgsql security definer set search_path='' as $$
declare who uuid:=public.platform_identity(); d public.platform_devices;
begin
  select * into d from public.platform_devices where id=p_device and owner_id=who and revoked_at is null for update;
  if not found or d.auth_session_id::text is distinct from auth.jwt()->>'session_id' then
    raise exception '仅目标Windows主机会话可撤销配对码';end if;
  update public.platform_pair_codes set revoked_at=clock_timestamp(),expires_at=least(expires_at,clock_timestamp())
    where device_id=d.id and generation=p_generation;
  if found then update public.platform_devices set pair_expires=least(pair_expires,clock_timestamp())
    where id=d.id and pair_generation=p_generation;end if;
  return public.platform_pairing_state(d.id);
end $$;

create function public.platform_list_controls(p_device uuid) returns jsonb
language plpgsql security definer set search_path='' as $$
declare who uuid:=public.platform_identity(); d public.platform_devices; result jsonb;
begin
  select * into d from public.platform_devices where id=p_device and owner_id=who and revoked_at is null;
  if not found or d.auth_session_id::text is distinct from auth.jwt()->>'session_id' then
    raise exception '仅目标Windows主机会话可查看手机授权';end if;
  select coalesce(jsonb_agg(jsonb_build_object('id',c.id,'label',c.label,'trusted',c.trusted,
    'expires',extract(epoch from c.expires_at),'created',extract(epoch from c.created_at),
    'revoked',extract(epoch from c.revoked_at)) order by c.created_at desc,c.id),'[]'::jsonb) into result
    from (select * from public.platform_control_sessions where device_id=d.id and owner_id=who
      order by created_at desc,id limit 32) c;
  return result;
end $$;

create function public.platform_revoke_control(p_control uuid) returns void
language plpgsql security definer set search_path='' as $$
declare who uuid:=public.platform_identity(); c public.platform_control_sessions; executor_sid uuid;
begin
  select * into c from public.platform_control_sessions where id=p_control and owner_id=who for update;
  if not found then raise exception '手机授权不属于当前会话或设备';end if;
  select auth_session_id into executor_sid from public.platform_devices where id=c.device_id and owner_id=who;
  if c.auth_session_id::text is distinct from auth.jwt()->>'session_id'
    and executor_sid::text is distinct from auth.jwt()->>'session_id' then raise exception '无权撤销其他会话的手机授权';end if;
  update public.platform_control_sessions set revoked_at=coalesce(revoked_at,clock_timestamp()) where id=c.id;
  -- A phone grant controls future commands only; never stop autonomous tasks here.
end $$;

-- Extend the immutable settings contract in-place without rewriting stored JSON.
create or replace function public.platform_validate_settings(value jsonb) returns void
language plpgsql set search_path='' as $$
declare k text; slot text; grp text; court text; seen text[]:='{}';
begin
  if jsonb_typeof(value) is distinct from 'object' or octet_length(value::text)>8192 then raise exception '预约设置格式错误'; end if;
  for k in select jsonb_object_keys(value) loop
    if k not in ('operation_mode','time_slots','monitor_duration_seconds','allow_different_courts','allow_single_fallback','display_name','court_groups','date_choice')
      then raise exception '不允许同步此设置字段'; end if;
  end loop;
  if value->>'operation_mode' is null or value->>'operation_mode' not in ('release','scavenge') or
     jsonb_typeof(value->'time_slots') is distinct from 'array' then raise exception '预约模式或时间段错误'; end if;
  if value ? 'date_choice' then
    if jsonb_typeof(value->'date_choice') is distinct from 'string' or value->>'date_choice' not in ('今天','明天')
      or (value->>'operation_mode'='release' and value->>'date_choice'<>'明天') then raise exception '预约日期选择不合法';end if;
  end if;
  if jsonb_array_length(value->'time_slots') not between 1 and 2 then raise exception '请选择一或两个时段'; end if;
  for slot in select jsonb_array_elements_text(value->'time_slots') loop
    if slot !~ '^(08:00-09:00|09:00-10:00|1[0-9]:00-(1[1-9]|20):00|20:00-21:00|21:00-22:00)$' or
       substring(slot,1,2)::int+1<>substring(slot,7,2)::int then raise exception '时间段不合法'; end if;
  end loop;
  if (select count(distinct x) from jsonb_array_elements_text(value->'time_slots') x)<>jsonb_array_length(value->'time_slots') then raise exception '两个时段不能重复'; end if;
  if jsonb_typeof(value->'monitor_duration_seconds') is distinct from 'number' or
     value->>'monitor_duration_seconds' not in ('900','1800','2700','3600','5400','7200','10800','14400') then raise exception '监测时长不合法'; end if;
  if jsonb_typeof(value->'allow_different_courts') is distinct from 'boolean' or
     jsonb_typeof(value->'allow_single_fallback') is distinct from 'boolean' then raise exception '预约策略格式错误'; end if;
  if jsonb_typeof(value->'display_name') is distinct from 'string' or length(trim(value->>'display_name')) not between 1 and 50 then raise exception '请填写预约人姓名'; end if;
  if jsonb_typeof(value->'court_groups') is distinct from 'object' then raise exception '场地分组格式错误'; end if;
  for k in select jsonb_object_keys(value->'court_groups') loop
    if k not in ('high','normal','low','excluded') then raise exception '场地分组不合法'; end if;
  end loop;
  foreach grp in array array['high','normal','low','excluded'] loop
    if jsonb_typeof(value->'court_groups'->grp) is distinct from 'array' then raise exception '场地分组缺失'; end if;
    for court in select jsonb_array_elements_text(value->'court_groups'->grp) loop
      if court is null or court !~ '^[ABCD][1-8]$' or court=any(seen) then raise exception '场地重复或不合法'; end if;
      seen:=array_append(seen,court);
    end loop;
  end loop;
  if cardinality(seen)<>32 then raise exception '场地分组必须完整包含32个场地'; end if;
end $$;

create or replace function public.platform_create_task(p_request uuid,p_mode text,p_device uuid,p_date date,p_settings jsonb)
returns public.platform_tasks language plpgsql security definer set search_path='' as $$
declare who uuid:=public.platform_identity(); result public.platform_tasks; today date;
begin
  if who is null or not exists(select 1 from public.platform_profiles where owner_id=who) then raise exception '请先加入平台'; end if;
  perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(who::text,120));
  perform public.platform_reconcile();
  if p_mode='windows' and not public.platform_can_control(p_device) then raise exception '请先配对此设备，当前会话未获控制授权';end if;
  today:=(clock_timestamp() at time zone 'Asia/Shanghai')::date;
  select * into result from public.platform_tasks where owner_id=who and request_id=p_request;
  if found then
    if result.mode is distinct from p_mode or result.device_id is distinct from p_device or result.target_date is distinct from p_date or result.settings is distinct from p_settings
      then raise exception '请求编号已使用，不能更换任务参数'; end if;
    return result;
  end if;
  perform public.platform_validate_settings(p_settings);
  if p_mode='cloud' then raise exception '云端执行尚未部署或资源未验证，当前不可启动'; end if;
  if p_mode is distinct from 'windows' then raise exception '执行模式不合法'; end if;
  if p_date is null or p_date not between today and today+1 or (p_settings->>'operation_mode'='release' and p_date<>today+1)
    then raise exception '目标日期不合法；集中抢场只能预约明天'; end if;
  if p_settings ? 'date_choice' and p_date<>today+(case when p_settings->>'date_choice'='今天' then 0 else 1 end)
    then raise exception '预约日期选择与目标日期不一致';end if;
  if not exists(select 1 from public.platform_devices where id=p_device and owner_id=who and revoked_at is null and last_seen>clock_timestamp()-interval '45 seconds')
    then raise exception '绑定电脑不在线或未授权，任务未启动'; end if;
  if exists(select 1 from public.platform_tasks where owner_id=who and target_date=p_date and state in
    ('queued','claimed','running','waiting_login','stop_requested','needs_review')) then raise exception '已有同日期的任务或在途订单待核验'; end if;
  insert into public.platform_tasks(owner_id,request_id,mode,device_id,target_date,settings,deadline)
  values(who,p_request,p_mode,p_device,p_date,p_settings,clock_timestamp()+make_interval(secs=>(p_settings->>'monitor_duration_seconds')::int)) returning * into result;
  return result;
end $$;

create or replace function public.platform_request_stop(p_task uuid) returns public.platform_tasks
language plpgsql security definer set search_path='' as $$
declare result public.platform_tasks;
begin
  select * into result from public.platform_tasks where id=p_task and owner_id=public.platform_identity() for update;
  if not found then raise exception '没有需要停止的任务，或任务状态需先核验';end if;
  if not public.platform_can_control(result.device_id) then raise exception '当前会话未获此设备控制授权，请重新配对';end if;
  if result.state not in ('queued','claimed','running','waiting_login') then raise exception '没有需要停止的任务，或任务状态需先核验';end if;
  update public.platform_tasks set state=case when state='queued' then 'stopped' else 'stop_requested' end,updated_at=now()
    where id=p_task returning * into result;
  return result;
end $$;

drop policy own_task on public.platform_tasks;
create policy own_task on public.platform_tasks for select to authenticated
  using(owner_id=(select public.platform_identity()) and public.platform_can_control(device_id));

revoke all on function public.platform_validate_settings(jsonb) from public,anon,authenticated;
revoke all on function public.platform_can_control(uuid),public.platform_pairing_state(uuid),
  public.platform_issue_pairing(uuid,text,uuid),public.platform_pair_device(uuid,text,boolean,text),
  public.platform_revoke_pairing_code(uuid,uuid),public.platform_list_controls(uuid),public.platform_revoke_control(uuid) from public,anon;
grant execute on function public.platform_can_control(uuid),public.platform_pairing_state(uuid),
  public.platform_issue_pairing(uuid,text,uuid),public.platform_pair_device(uuid,text,boolean,text),
  public.platform_revoke_pairing_code(uuid,uuid),public.platform_list_controls(uuid),public.platform_revoke_control(uuid) to authenticated;
revoke all on function public.platform_create_task(uuid,text,uuid,date,jsonb),public.platform_request_stop(uuid) from public,anon;
grant execute on function public.platform_create_task(uuid,text,uuid,date,jsonb),public.platform_request_stop(uuid) to authenticated;

do $$
begin
  if exists(select 1 from pg_publication where pubname='supabase_realtime' and puballtables)
    or exists(select 1 from pg_publication_namespace pn join pg_publication p on p.oid=pn.pnpubid
      join pg_namespace n on n.oid=pn.pnnspid where p.pubname='supabase_realtime' and n.nspname='public') then
    raise exception 'supabase_realtime publication 为ALL TABLES或整个public schema；请先单独审计，不能发布私有配对表';
  end if;
  if exists(select 1 from pg_publication where pubname='supabase_realtime') then
    if not exists(select 1 from pg_publication_tables where pubname='supabase_realtime' and schemaname='public' and tablename='platform_devices') then
      execute 'alter publication supabase_realtime add table public.platform_devices';end if;
    if not exists(select 1 from pg_publication_tables where pubname='supabase_realtime' and schemaname='public' and tablename='platform_tasks') then
      execute 'alter publication supabase_realtime add table public.platform_tasks';end if;
  end if;
end $$;
commit;
