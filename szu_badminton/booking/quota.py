"""Windows/云执行器共用的本人预约额度，未知证据不推断为有额度或满额。"""
from dataclasses import dataclass
from booking.models import BookingRecord
from booking.payment import EXPIRED_MARKERS,is_pending_status,is_paid_status

class QuotaUnverifiedError(RuntimeError):
    pass

def classify_order_role(fields:dict,current_user_id:str)->tuple[str,str,str]:
    # YYRGH来自已观察过的学校提交协议；表头按明确字段语义读取，不按姓名猜测。
    ids={str(fields[k]).strip() for k in ('YYRGH','预约人学工号','预约人工号','预约人学号') if fields.get(k)}
    owner=next(iter(ids)) if len(ids)==1 else ''
    declared=str(fields.get('类型',fields.get('角色',fields.get('预约角色','')))).strip()
    if not current_user_id or len(ids)>1:return '待核验',owner,'本人身份缺失或学校身份字段冲突'
    if owner==current_user_id and declared not in ('同行人','我作为同行人'):
        return '预约人',owner,'学校预约人学工号与当前登录人一致'
    if declared in ('同行人','我作为同行人') and owner!=current_user_id:
        return '同行人',owner,'学校明确标注同行人'
    return '待核验',owner,'学校订单缺少可核实的本人角色字段'

@dataclass(frozen=True)
class QuotaSnapshot:
    owned:tuple[BookingRecord,...]
    companions:tuple[BookingRecord,...]
    used:int
    remaining:int|None
    reason:str=''
    def require_verified(self):
        if self.remaining is None:raise QuotaUnverifiedError(self.reason)
        return self.remaining

def evaluate_quota(records,current_user_id,target_date,*,cancellation_refunds=None):
    owned=[];companions=[];issues=[];seen={}
    for r in records:
        if r.reservation_date and r.reservation_date!=target_date:continue
        if not r.order_id:
            issues.append('订单号缺失，无法核验和去重');continue
        previous=seen.get(r.order_id)
        signature=(r.role,r.owner_id,r.status,r.time_slot)
        if previous:
            if previous!=signature:issues.append('同一订单的角色或状态返回冲突')
            continue
        seen[r.order_id]=signature
        if r.role=='同行人':
            if r.owner_id==current_user_id:issues.append('同行角色与预约人身份冲突')
            else:companions.append(r)
            continue
        if r.role!='预约人' or not current_user_id or r.owner_id!=current_user_id:
            issues.append('订单角色待核验，已暂停新预约');continue
        if any(m in r.status for m in EXPIRED_MARKERS):
            if cancellation_refunds is not True:issues.append('学校取消或释放订单后的额度返还规则待核验')
            continue
        if not (is_pending_status(r.status) or is_paid_status(r.status) or r.status in ('预约成功','已完成')):
            issues.append('学校订单状态待核验，已暂停新预约');continue
        owned.append(r)
    return QuotaSnapshot(tuple(owned),tuple(companions),len(owned),None if issues else max(0,2-len(owned)),
                         '；'.join(dict.fromkeys(issues)))
