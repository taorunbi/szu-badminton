-- 增量迁移：任务停止后的订单同步。不会重建表或更改现有任务期限/租约。
-- 此文件尚未应用到真实项目；经离线测试及具体部署审批后才执行一次。
begin;

create function public.platform_update_order_snapshot(p_task uuid,p_lease uuid,p_snapshot jsonb)
returns public.platform_tasks language plpgsql security definer set search_path='' as $$
declare result public.platform_tasks;
begin
  perform public.platform_validate_snapshot(p_snapshot);
  if p_snapshot->'result'->'monitoring'='true'::jsonb then
    raise exception '任务结束后只能同步订单，不能重新启动监测';
  end if;
  select * into result from public.platform_tasks
    where id=p_task and owner_id=public.platform_identity() and lease_token=p_lease for update;
  if not found then raise exception '订单同步授权不属于当前账号'; end if;
  if not exists(select 1 from public.platform_devices where id=result.device_id and owner_id=result.owner_id
    and auth_session_id=(auth.jwt()->>'session_id')::uuid and revoked_at is null)
    then raise exception '设备会话不符或授权已撤销'; end if;
  if result.state not in ('stopped','completed','failed','needs_review') then
    raise exception '任务尚未结束，请使用任务状态同步';
  end if;
  -- 严格不改state、deadline、lease_token、lease_until；也不释放needs_review互斥。
  update public.platform_tasks set snapshot=p_snapshot,updated_at=clock_timestamp()
    where id=p_task returning * into result;
  return result;
end $$;

revoke all on function public.platform_update_order_snapshot(uuid,uuid,jsonb) from public,anon;
grant execute on function public.platform_update_order_snapshot(uuid,uuid,jsonb) to authenticated;
commit;
