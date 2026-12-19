-- Incremental 004: fix remote release-mode deadline calculation and add manual needs_review acknowledgement.
-- OFFLINE ONLY until separately approved and deployed by platform admin. Never reapply or edit 001/002/003.
begin;

create or replace function public.platform_create_task(p_request uuid,p_mode text,p_device uuid,p_date date,p_settings jsonb)
returns public.platform_tasks language plpgsql security definer set search_path='' as $$
declare who uuid:=public.platform_identity(); result public.platform_tasks; today date;
  release_at timestamptz; task_deadline timestamptz;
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
  -- 集中抢场在目标日期前一天 12:30 开放；提前启动时从预计开放时间起算，避免未放场先超时。
  if p_settings->>'operation_mode'='release' then
    release_at:=(((p_date-1)::timestamp+time '12:30') at time zone 'Asia/Shanghai');
    task_deadline:=greatest(clock_timestamp(),release_at)+make_interval(secs=>(p_settings->>'monitor_duration_seconds')::int);
  else
    task_deadline:=clock_timestamp()+make_interval(secs=>(p_settings->>'monitor_duration_seconds')::int);
  end if;
  insert into public.platform_tasks(owner_id,request_id,mode,device_id,target_date,settings,deadline)
  values(who,p_request,p_mode,p_device,p_date,p_settings,task_deadline) returning * into result;
  return result;
end $$;

create function public.platform_acknowledge_review(p_task uuid) returns public.platform_tasks
language plpgsql security definer set search_path='' as $$
declare who uuid:=public.platform_identity(); result public.platform_tasks;
begin
  if who is null then raise exception '登录会话已撤销或失效，请重新登录'; end if;
  select * into result from public.platform_tasks where id=p_task and owner_id=who for update;
  if not found then raise exception '没有待核验的任务，或任务不属于当前账号'; end if;
  if not public.platform_can_control(result.device_id) then raise exception '当前会话未获此设备控制授权，请重新配对'; end if;
  if result.state<>'needs_review' then raise exception '仅待核验状态的任务可手动确认解除'; end if;
  -- 仅在用户人工核对学校订单后解除同日互斥；不修改原租约、期限或订单快照。
  update public.platform_tasks set state='stopped',updated_at=clock_timestamp()
    where id=p_task returning * into result;
  return result;
end $$;

revoke all on function public.platform_create_task(uuid,text,uuid,date,jsonb),
  public.platform_acknowledge_review(uuid) from public,anon;
grant execute on function public.platform_create_task(uuid,text,uuid,date,jsonb),
  public.platform_acknowledge_review(uuid) to authenticated;
commit;
