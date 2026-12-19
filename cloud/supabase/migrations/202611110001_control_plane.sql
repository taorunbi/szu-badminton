-- v1.20 控制平面第一阶段。只存预约偏好/必要状态，不存学校密码、Cookie或Session。
-- 本文件不启用云执行器，也不自动授权任何真实学校预约。
begin;

create table public.platform_profiles (
  owner_id uuid primary key references auth.users(id) on delete cascade,
  joined_at timestamptz not null default now()
);
create table public.platform_configs (
  owner_id uuid primary key references public.platform_profiles(owner_id) on delete cascade,
  revision bigint not null default 1,
  settings jsonb not null,
  updated_at timestamptz not null default now()
);
create table public.platform_devices (
  id uuid primary key,
  owner_id uuid not null references public.platform_profiles(owner_id) on delete cascade,
  auth_session_id uuid not null,
  label text not null check(length(label) between 1 and 60),
  last_seen timestamptz not null default now(),
  revoked_at timestamptz,
  unique(id,owner_id),
  unique(owner_id,auth_session_id)
);
create table public.platform_tasks (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null references public.platform_profiles(owner_id) on delete cascade,
  request_id uuid not null,
  mode text not null check(mode in ('windows','cloud')),
  device_id uuid,
  target_date date not null,
  settings jsonb not null,
  state text not null default 'queued' check(state in
    ('queued','claimed','running','waiting_login','stop_requested','needs_review','stopped','completed','failed')),
  created_at timestamptz not null default now(),
  deadline timestamptz not null,
  updated_at timestamptz not null default now(),
  lease_token uuid,
  lease_until timestamptz,
  snapshot jsonb not null default '{}',
  unique(owner_id,request_id),
  foreign key(device_id,owner_id) references public.platform_devices(id,owner_id),
  check((mode='windows' and device_id is not null) or (mode='cloud' and device_id is null))
);
-- 租约失联仍持有互斥：不可自动换执行器，避免旧执行器在途订单与新任务重复。
create unique index platform_one_active_date on public.platform_tasks(owner_id,target_date)
where state in ('queued','claimed','running','waiting_login','stop_requested','needs_review');
create index platform_task_device on public.platform_tasks(device_id,state);

create function public.platform_identity() returns uuid
language sql stable security definer set search_path='' as $$
  select auth.uid() where auth.uid() is not null and nullif(auth.jwt()->>'session_id','') is not null
    and not exists(select 1 from public.platform_devices d where d.owner_id=auth.uid()
      and d.auth_session_id::text=auth.jwt()->>'session_id' and d.revoked_at is not null)
$$;

alter table public.platform_profiles enable row level security;
alter table public.platform_configs enable row level security;
alter table public.platform_devices enable row level security;
alter table public.platform_tasks enable row level security;
create policy own_profile on public.platform_profiles for select to authenticated using(owner_id=(select public.platform_identity()));
create policy own_config on public.platform_configs for select to authenticated using(owner_id=(select public.platform_identity()));
create policy own_device on public.platform_devices for select to authenticated using(owner_id=(select public.platform_identity()));
create policy own_task on public.platform_tasks for select to authenticated using(owner_id=(select public.platform_identity()));
revoke all on public.platform_profiles,public.platform_configs,public.platform_devices,public.platform_tasks from public,anon,authenticated;
grant select on public.platform_profiles,public.platform_configs,public.platform_devices,public.platform_tasks to authenticated;

create function public.platform_join() returns public.platform_profiles
language plpgsql security definer set search_path='' as $$
declare who uuid:=public.platform_identity(); result public.platform_profiles;
begin
  if who is null then raise exception '登录会话已撤销或失效，请重新登录'; end if;
  perform pg_catalog.pg_advisory_xact_lock(1200050);
  select * into result from public.platform_profiles where owner_id=who;
  if found then return result; end if;
  if (select count(*) from public.platform_profiles)>=50 then raise exception '平台当前最多接纳50名用户'; end if;
  insert into public.platform_profiles(owner_id) values(who) returning * into result;
  return result;
end $$;

create function public.platform_validate_settings(value jsonb) returns void
language plpgsql set search_path='' as $$
declare k text; slot text; grp text; court text; seen text[]:='{}';
begin
  if jsonb_typeof(value) is distinct from 'object' or octet_length(value::text)>8192 then raise exception '预约设置格式错误'; end if;
  for k in select jsonb_object_keys(value) loop
    if k not in ('operation_mode','time_slots','monitor_duration_seconds','allow_different_courts','allow_single_fallback','display_name','court_groups')
      then raise exception '不允许同步此设置字段'; end if;
  end loop;
  if value->>'operation_mode' is null or value->>'operation_mode' not in ('release','scavenge') or
     jsonb_typeof(value->'time_slots') is distinct from 'array' then raise exception '预约模式或时间段错误'; end if;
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

create function public.platform_forbid_secrets(value jsonb) returns void
language plpgsql set search_path='' as $$
declare k text; item jsonb;
begin
  if jsonb_typeof(value)='object' then
    for k,item in select * from jsonb_each(value) loop
      if lower(k)~'(password|passwd|cookie|session|token|storage_state|authtoken|secret|username|school_id|owner_id|authorization|authentication)'
        then raise exception '禁止同步学校凭据或敏感字段'; end if;
      perform public.platform_forbid_secrets(item);
    end loop;
  elsif jsonb_typeof(value)='array' then
    for item in select * from jsonb_array_elements(value) loop
      perform public.platform_forbid_secrets(item);
    end loop;
  end if;
end $$;

create function public.platform_validate_snapshot(value jsonb) returns void
language plpgsql set search_path='' as $$
declare k text; item jsonb; field text; v jsonb; r jsonb; prop text; attr jsonb;
begin
  if jsonb_typeof(value) is distinct from 'object' or octet_length(value::text)>65536 then raise exception '任务快照格式错误或过大'; end if;
  perform public.platform_forbid_secrets(value);
  for k,item in select * from jsonb_each(value) loop
    if k in ('status','login_status') then
      if jsonb_typeof(item) is distinct from 'string' or length(item#>>'{}')>600 then raise exception '任务快照状态格式错误'; end if;
    elsif k='logs' then
      if jsonb_typeof(item) is distinct from 'array' then raise exception '任务快照日志格式错误'; end if;
      if jsonb_array_length(item)>30 then raise exception '任务快照仅同步最近30条关键日志'; end if;
      for v in select * from jsonb_array_elements(item) loop
        if jsonb_typeof(v) is distinct from 'string' or length(v#>>'{}')>1000 then raise exception '任务快照日志格式错误'; end if;
      end loop;
    elsif k='result' then
      if jsonb_typeof(item) is distinct from 'object' then raise exception '任务快照结果必须为公开状态对象'; end if;
      for field,v in select * from jsonb_each(item) loop
        if field in ('records','participation_records') then
          if jsonb_typeof(v) is distinct from 'array' then raise exception '任务快照订单格式错误'; end if;
          if jsonb_array_length(v)>32 then raise exception '任务快照订单数量超过上限'; end if;
          for r in select * from jsonb_array_elements(v) loop
            if jsonb_typeof(r) is distinct from 'object' then raise exception '任务快照订单格式错误'; end if;
            for prop,attr in select * from jsonb_each(r) loop
              if prop not in ('time_slot','court_name','order_id','status','submitted_at','confirmed_at','payment_deadline',
                'origin','status_checked_at','server_time_at_submit','reservation_date','payment_deadline_source','role','role_evidence')
                then raise exception '任务快照包含不允许的订单字段'; end if;
              if jsonb_typeof(attr) not in ('string','null') or length(attr#>>'{}')>600 then raise exception '任务快照订单值格式错误'; end if;
            end loop;
            if jsonb_typeof(r->'order_id') is distinct from 'string' or coalesce(length(r->>'order_id'),0)=0 or
               jsonb_typeof(r->'time_slot') is distinct from 'string' or jsonb_typeof(r->'status') is distinct from 'string'
              then raise exception '任务快照缺少订单核验字段'; end if;
          end loop;
        elsif field='missing' then
          if jsonb_typeof(v) is distinct from 'array' then raise exception '任务快照时段格式错误'; end if;
          if jsonb_array_length(v)>2 then raise exception '任务快照目标时段数量错误'; end if;
          for r in select * from jsonb_array_elements(v) loop
            if jsonb_typeof(r) is distinct from 'string' or (r#>>'{}')!~'^\d\d:\d\d-\d\d:\d\d$' then raise exception '任务快照时段格式错误'; end if;
          end loop;
        elsif field='missing_reasons' then
          if jsonb_typeof(v) is distinct from 'object' then raise exception '任务快照原因格式错误'; end if;
          for prop,attr in select * from jsonb_each(v) loop
            if prop!~'^\d\d:\d\d-\d\d:\d\d$' or jsonb_typeof(attr) is distinct from 'string' or length(attr#>>'{}')>600
              then raise exception '任务快照原因格式错误'; end if;
          end loop;
        elsif field in ('ok','partial','monitoring','payment_monitoring','waiting_login','quota_unverified','quota_reached','submission_uncertain','submission_rejected','error') then
          if jsonb_typeof(v) is distinct from 'boolean' then raise exception '任务快照标志格式错误'; end if;
        elsif field in ('date','message','monitor_started_at','monitor_deadline_at') then
          if jsonb_typeof(v) not in ('string','null') or length(v#>>'{}')>600 then raise exception '任务快照文本格式错误'; end if;
        else raise exception '任务快照包含不允许的结果字段';
        end if;
      end loop;
    else raise exception '任务快照包含不允许的字段';
    end if;
  end loop;
end $$;

create function public.platform_save_config(p_settings jsonb,p_revision bigint) returns public.platform_configs
language plpgsql security definer set search_path='' as $$
declare who uuid:=public.platform_identity(); result public.platform_configs;
begin
  if who is null or not exists(select 1 from public.platform_profiles where owner_id=who) then raise exception '请先加入平台'; end if;
  perform public.platform_validate_settings(p_settings);
  if p_revision is null or p_revision<0 then raise exception '配置版本不合法，请刷新'; end if;
  perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(who::text,120));
  select * into result from public.platform_configs where owner_id=who;
  if coalesce(result.revision,0)<>p_revision then raise exception '配置版本冲突，请刷新后重试'; end if;
  insert into public.platform_configs(owner_id,settings) values(who,p_settings)
  on conflict(owner_id) do update set settings=excluded.settings,revision=public.platform_configs.revision+1,updated_at=now()
  returning * into result;
  return result;
end $$;

create function public.platform_register_device(p_device uuid,p_label text) returns public.platform_devices
language plpgsql security definer set search_path='' as $$
declare who uuid:=public.platform_identity(); result public.platform_devices;
begin
  if who is null then raise exception '登录会话已撤销或失效，请重新登录'; end if;
  insert into public.platform_devices(id,owner_id,auth_session_id,label) values(p_device,who,(auth.jwt()->>'session_id')::uuid,p_label)
  on conflict(id) do update set last_seen=now(),label=excluded.label
    where public.platform_devices.owner_id=who and public.platform_devices.revoked_at is null
      and public.platform_devices.auth_session_id=(auth.jwt()->>'session_id')::uuid returning * into result;
  if result.id is null then raise exception '设备归属不符或已撤销'; end if;
  return result;
end $$;

create function public.platform_create_task(p_request uuid,p_mode text,p_device uuid,p_date date,p_settings jsonb)
returns public.platform_tasks language plpgsql security definer set search_path='' as $$
declare who uuid:=public.platform_identity(); result public.platform_tasks; today date;
begin
  if who is null or not exists(select 1 from public.platform_profiles where owner_id=who) then raise exception '请先加入平台'; end if;
  perform pg_catalog.pg_advisory_xact_lock(pg_catalog.hashtextextended(who::text,120));
  perform public.platform_reconcile();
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
  if not exists(select 1 from public.platform_devices where id=p_device and owner_id=who and revoked_at is null and last_seen>clock_timestamp()-interval '45 seconds')
    then raise exception '绑定电脑不在线或未授权，任务未启动'; end if;
  if exists(select 1 from public.platform_tasks where owner_id=who and target_date=p_date and state in
    ('queued','claimed','running','waiting_login','stop_requested','needs_review')) then raise exception '已有同日期的任务或在途订单待核验'; end if;
  insert into public.platform_tasks(owner_id,request_id,mode,device_id,target_date,settings,deadline)
  values(who,p_request,p_mode,p_device,p_date,p_settings,clock_timestamp()+make_interval(secs=>(p_settings->>'monitor_duration_seconds')::int)) returning * into result;
  return result;
end $$;

create function public.platform_reconcile() returns void
language plpgsql security definer set search_path='' as $$
begin
  if public.platform_identity() is null then raise exception '登录会话已撤销或失效，请重新登录'; end if;
  update public.platform_tasks set state='stopped',updated_at=now()
    where owner_id=public.platform_identity() and state='queued' and deadline<=clock_timestamp();
  update public.platform_tasks set state='needs_review',updated_at=now()
    where owner_id=public.platform_identity() and state in ('claimed','running','waiting_login','stop_requested') and lease_until<=clock_timestamp();
  update public.platform_tasks set state='stop_requested',updated_at=now()
    where owner_id=public.platform_identity() and state in ('claimed','running','waiting_login') and deadline<=clock_timestamp();
end $$;

create function public.platform_claim_windows(p_task uuid,p_device uuid) returns public.platform_tasks
language plpgsql security definer set search_path='' as $$
declare result public.platform_tasks;
begin
  select * into result from public.platform_tasks where id=p_task and owner_id=public.platform_identity() and device_id=p_device and mode='windows' for update;
  if not found then raise exception '任务不属于此账号或设备'; end if;
  if result.state<>'queued' then raise exception '任务不可重复领取'; end if;
  if result.deadline<=clock_timestamp() then
    update public.platform_tasks set state='stopped',updated_at=now() where id=p_task returning * into result;
    return result;
  end if;
  if not exists(select 1 from public.platform_devices where id=p_device and owner_id=public.platform_identity()
      and auth_session_id=(auth.jwt()->>'session_id')::uuid and revoked_at is null)
    then raise exception '设备会话不符或授权已撤销'; end if;
  update public.platform_tasks set state='claimed',lease_token=gen_random_uuid(),lease_until=clock_timestamp()+interval '30 seconds',updated_at=clock_timestamp()
    where id=p_task returning * into result;
  return result;
end $$;

create function public.platform_revoke_device(p_device uuid) returns void
language plpgsql security definer set search_path='' as $$
declare who uuid:=public.platform_identity();
begin
  update public.platform_devices set revoked_at=now() where id=p_device and owner_id=who;
  if not found then raise exception '设备不属于当前账号'; end if;
  update public.platform_tasks set state=case when state='queued' then 'stopped' else 'stop_requested' end,updated_at=now()
    where device_id=p_device and owner_id=who and state in ('queued','claimed','running','waiting_login');
end $$;

create function public.platform_request_stop(p_task uuid) returns public.platform_tasks
language plpgsql security definer set search_path='' as $$
declare result public.platform_tasks;
begin
  update public.platform_tasks set state=case when state='queued' then 'stopped' else 'stop_requested' end,updated_at=now()
  where id=p_task and owner_id=public.platform_identity() and state in ('queued','claimed','running','waiting_login') returning * into result;
  if result.id is null then raise exception '没有需要停止的任务，或任务状态需先核验'; end if;
  return result;
end $$;

create function public.platform_update_task(p_task uuid,p_lease uuid,p_state text,p_snapshot jsonb) returns public.platform_tasks
language plpgsql security definer set search_path='' as $$
declare result public.platform_tasks;
begin
  if p_state is null or p_state not in ('running','waiting_login','stopped','completed','failed') then raise exception '任务状态不合法'; end if;
  if jsonb_typeof(p_snapshot) is distinct from 'object' or octet_length(p_snapshot::text)>65536 then raise exception '任务快照过大或格式错误'; end if;
  perform public.platform_validate_snapshot(p_snapshot);
  select * into result from public.platform_tasks where id=p_task and owner_id=public.platform_identity() and lease_token=p_lease for update;
  if not found then raise exception '任务租约不属于当前账号'; end if;
  if not exists(select 1 from public.platform_devices where id=result.device_id and owner_id=result.owner_id
    and auth_session_id=(auth.jwt()->>'session_id')::uuid and revoked_at is null) then raise exception '设备会话不符或授权已撤销'; end if;
  if result.state not in ('claimed','running','waiting_login','stop_requested') then raise exception '任务已终止或等待核验'; end if;
  if result.lease_until<=clock_timestamp() then
    update public.platform_tasks set state='needs_review',updated_at=now() where id=p_task returning * into result;
    return result;
  end if;
  update public.platform_tasks set
    state=case when (result.state='stop_requested' or result.deadline<=clock_timestamp()) and p_state not in ('stopped','failed') then 'stop_requested' else p_state end,
    snapshot=p_snapshot,updated_at=clock_timestamp(),lease_until=clock_timestamp()+interval '30 seconds'
    where id=p_task returning * into result;
  return result;
end $$;

-- 所有写入走校验RPC；authenticated仅能读自己的行，anon无控制权限。
revoke all on function public.platform_validate_settings(jsonb),public.platform_forbid_secrets(jsonb),public.platform_validate_snapshot(jsonb) from public,anon,authenticated;
revoke all on function public.platform_identity() from public,anon;
grant execute on function public.platform_identity() to authenticated;
revoke all on function public.platform_join(),public.platform_save_config(jsonb,bigint),public.platform_register_device(uuid,text),
 public.platform_create_task(uuid,text,uuid,date,jsonb),public.platform_claim_windows(uuid,uuid),
 public.platform_request_stop(uuid),public.platform_revoke_device(uuid),public.platform_reconcile(),public.platform_update_task(uuid,uuid,text,jsonb) from public,anon;
grant execute on function public.platform_join(),public.platform_save_config(jsonb,bigint),public.platform_register_device(uuid,text),
 public.platform_create_task(uuid,text,uuid,date,jsonb),public.platform_claim_windows(uuid,uuid),
 public.platform_request_stop(uuid),public.platform_revoke_device(uuid),public.platform_reconcile(),public.platform_update_task(uuid,uuid,text,jsonb) to authenticated;
commit;
