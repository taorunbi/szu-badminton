from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from time import perf_counter

from playwright.async_api import Page

from booking.models import BookingRecord
from booking.availability import is_login_response
from booking.notifications import notify_payment_expired
from booking.payment import EXPIRED_MARKERS, PAID_MARKERS, PENDING_MARKERS, is_pending_status
from config.settings import CHINA_TZ
from booking.quota import classify_order_role,QuotaUnverifiedError


ACTIVE_STATUS_WORDS = ("未支付", "待支付", "已支付", "预约成功", "已完成")
ALL_STATUS_WORDS = ACTIVE_STATUS_WORDS + EXPIRED_MARKERS


def normalize_booking_status(status_text: str, payment_flag: str | None = None) -> str | None:
    """把学校页面可能出现的同义状态归一为界面使用的稳定文案。"""
    text = (status_text or "").strip()
    if any(marker in text for marker in EXPIRED_MARKERS):
        return next(marker for marker in EXPIRED_MARKERS if marker in text)
    # 2026-11-14 实校核验：状态均为“已预约”，“是否支付”由 0 变为 1；缺失或未知保留待核验。
    if text == "已预约":
        flag = "" if payment_flag is None else str(payment_flag).strip()
        if flag == "0":
            return "未支付"
        if flag == "1":
            return "已支付"
        return None
    if any(marker in text for marker in PAID_MARKERS):
        return "已支付"
    if any(marker in text for marker in PENDING_MARKERS):
        return next(marker for marker in PENDING_MARKERS if marker in text)
    if "预约成功" in text:
        return "订单已创建，支付状态同步中"
    if text=='已完成':return text
    return None


def pick_status_text(cells: list[tuple[str, bool]]) -> str:
    """表头结构变化时从单元格中选择状态，并排除操作按钮文案。"""
    for text, has_action in cells:
        if has_action:
            continue
        if normalize_booking_status(text):
            return text.strip()
    return ""


def parse_existing_row(
    text: str,
    target_date: str,
    time_slots: tuple[str, ...],
    status_text: str = "",
    created_text: str | None = None,
    include_unverified: bool = False,
    payment_flag: str | None = None,
):
    """从“我的预约”表格行识别目标日期的有效订单，避免重启后重复提交。"""
    compact_date = target_date.replace("-", "")
    date_patterns = (
        re.escape(target_date),
        re.escape(target_date.replace("-", "/")),
        rf"(?<!\d){re.escape(compact_date)}(?!\d)",
    )
    status_source = status_text.strip() or text
    if not include_unverified and any(word in status_source for word in EXPIRED_MARKERS):
        return None
    status = normalize_booking_status(status_source, payment_flag)
    if include_unverified and not status and status_text.strip():status=status_text.strip()
    if not status:
        return None
    time_slot = None
    for slot in time_slots:
        start, end = map(re.escape, slot.split("-", 1))
        if any(
            re.search(rf"{date_pattern}[\s\S]{{0,80}}?{start}[\s\S]{{0,40}}?{end}", text)
            for date_pattern in date_patterns
        ):
            time_slot = slot
            break
    if not time_slot:
        return None
    court_match = re.search(r"羽毛球场\s*([A-D]\s*[1-8])", text, re.I) or re.search(
        r"(?<![A-Z0-9])([A-D]\s*[1-8])(?!\d)", text, re.I
    )
    court = court_match.group(1).replace(" ", "").upper() if court_match else "已预约场地"
    order_match = re.search(r"(?<!\d)(\d{16,24})(?!\d)", text)
    if not order_match or court == "已预约场地":
        return None
    # 有订票时间列时只读该列，不能把场次开场时间误用为订票时间。
    created_matches = re.findall(r"20\d{2}[-/]\d{2}[-/]\d{2}\s+\d{2}:\d{2}:\d{2}", text if created_text is None else created_text)
    created_at = None
    parsed_times = []
    for value in created_matches:
        try:
            parsed_times.append(
                datetime.strptime(value.replace("/", "-"), "%Y-%m-%d %H:%M:%S").replace(tzinfo=CHINA_TZ)
            )
        except ValueError:
            continue
    # 订票时间一定不晚于当前时刻；排除预约场次本身的未来时间。
    now = datetime.now(CHINA_TZ)
    plausible = parsed_times if created_text is not None else [value for value in parsed_times if value <= now + timedelta(minutes=1)]
    if plausible:
        created_at = max(plausible)
    return time_slot, court, status, order_match.group(1), created_at


class Verifier:
    """以订单号和页面真实状态双重核验；不把“点击提交”当作成功。"""

    def __init__(
        self, page: Page, base_url: str, selectors_path: Path, logger,
        page_lock: asyncio.Lock | None = None,
    ) -> None:
        self.page = page
        self.my_booking_url = f"{base_url.rstrip('/')}/qljfwapp/sys/lwSzuCgyy/index.do#/myBooking"
        self.selectors = json.loads(selectors_path.read_text(encoding="utf-8"))
        self.logger = logger
        # 订单状态查询共用同一个浏览器页面，必须串行导航。
        self._page_lock = page_lock or asyncio.Lock()
        self.metrics = None
        self.wait_authenticated = None
        self.check_authenticated = None
        self.on_session_expired = None
        self.current_user_id = ''

    async def _open_my_booking(self) -> None:
        if "#/myBooking" in self.page.url:
            response = await self.page.reload(wait_until="domcontentloaded")
        else:
            response = await self.page.goto(self.my_booking_url, wait_until="domcontentloaded")
        await self.page.wait_for_timeout(300)
        if "authserver" in self.page.url or getattr(response,'status',None) in (401,403):
            raise PermissionError("订单查询登录状态已失效，请重新登录")
        body = await self.page.locator('body').inner_text(timeout=5000)
        if is_login_response({'url':self.page.url,'text':body}):
            raise PermissionError("订单查询登录状态已失效，请重新登录")

    async def _status_cell_text(self, row) -> str:
        """只读取“预约状态”列，避免把操作列的“取消预约”按钮误判为状态。"""
        table = row.locator("xpath=ancestor::table[1]")
        headers = self.page.locator(self.selectors.get('orders',{}).get('headers',"[role='columnheader'], thead th"))
        status_index = None
        for index in range(await headers.count()):
            try:
                if "预约状态" in (await headers.nth(index).inner_text()).strip():
                    status_index = index
                    break
            except Exception:
                continue
        cells = row.locator("td")
        try:
            if status_index is not None and await cells.count() > status_index:
                return (await cells.nth(status_index).inner_text()).strip()
        except Exception:
            pass

        # 某些页面主题不渲染标准 thead；此时逐格识别，但绝不采信带按钮/链接的操作格。
        candidates: list[tuple[str, bool]] = []
        for index in range(await cells.count()):
            cell = cells.nth(index)
            try:
                text = (await cell.inner_text()).strip()
                has_action = await cell.locator("button, a, [role=button]").count() > 0
                candidates.append((text, has_action))
            except Exception:
                continue
        return pick_status_text(candidates)

    async def _payment_flag_text(self, row) -> str | None:
        """读取“是否支付”列（存在时返回文本），配合“已预约”区分未支付/已支付。"""
        headers = self.page.locator(self.selectors.get('orders', {}).get('headers', "[role='columnheader'], thead th"))
        flag_index = None
        for index in range(await headers.count()):
            try:
                if "是否支付" in (await headers.nth(index).inner_text()).strip():
                    flag_index = index
                    break
            except Exception:
                continue
        if flag_index is None:
            return None
        cells = row.locator("td")
        try:
            if await cells.count() > flag_index:
                return (await cells.nth(flag_index).inner_text()).strip()
        except Exception:
            pass
        return None

    async def refresh_one(self, record: BookingRecord) -> BookingRecord:
        """只刷新一个订单；调用者可为每个订单维持独立 5 秒节拍。"""
        if self.wait_authenticated:
            await self.wait_authenticated()
        try:
            return await self._refresh_one_locked(record)
        except PermissionError:
            if self.on_session_expired: self.on_session_expired()
            raise

    async def _refresh_one_locked(self,record):
        async with self._page_lock:
            if self.check_authenticated: self.check_authenticated()
            started = perf_counter()
            try:
                return await self._refresh_one_unlocked(record)
            finally:
                if self.metrics:
                    self.metrics.verification_query_ms.append(round((perf_counter() - started) * 1000, 3))

    async def _refresh_one_unlocked(self, record: BookingRecord) -> BookingRecord:
        await self._open_my_booking()
        if not record.order_id:
            raise ValueError("订单号为空，无法核验真实状态")
        fields = await self._find_order_fields(record.order_id)
        status_text = fields.get('预约状态','')
        status = normalize_booking_status(status_text, fields.get('是否支付'))
        if status:
            record.status = status
            record.status_checked_at = datetime.now(CHINA_TZ)
            record.confirmed_at = record.confirmed_at or record.status_checked_at
            if not is_pending_status(status):
                record.payment_deadline = None
            return record
        raise LookupError("学校页面暂未返回可识别的订单状态，保留原状态并继续核验")

    async def find_existing(self, target_date: str, time_slots: tuple[str, ...]) -> list[BookingRecord]:
        if self.wait_authenticated:
            await self.wait_authenticated()
        try:
            async with self._page_lock:
                if self.check_authenticated: self.check_authenticated()
                return await self._find_existing_unlocked(target_date, time_slots)
        except PermissionError:
            if self.on_session_expired: self.on_session_expired()
            raise

    async def _advance_order_page(self, snapshot, cfg) -> None:
        # JQX可能先更新页码、后更新数据；且实校存在隐藏克隆分页栏，只点击可见且范围一致的唯一分页栏。
        await self.page.wait_for_timeout(800)
        pager_selector = cfg.get('pager', '.bh-pager-num')
        expected_pager = str(snapshot.get('pager', '')).strip()
        clicked = await self.page.evaluate(
            '''s => {
                const isVisible = el => {
                    const style = window.getComputedStyle(el);
                    return style.visibility === 'visible' && style.display !== 'none';
                };
                const pagers = Array.from(document.querySelectorAll('.bh-pager')).filter(
                    el => isVisible(el) && ((el.querySelector(s.pager)?.textContent || '').trim() === s.expected)
                );
                if (pagers.length !== 1) return false;
                const next = pagers[0].querySelector('[pager-flag="next"]');
                if (!next || next.getAttribute('aria-disabled') === 'true' || next.classList.contains('disabled')) return false;
                next.click();
                return true;
            }''',
            {'pager': pager_selector, 'expected': expected_pager},
        )
        if clicked is False:
            raise QuotaUnverifiedError('学校订单下一页不可用，额度仍待核验')
        if not isinstance(clicked, bool):
            await self.page.locator(cfg.get('next', ".bh-pager [pager-flag='next']")).first.click()
        try:
            await self.page.wait_for_function('''s=>{
                const visiblePager = Array.from(document.querySelectorAll(s.pager)).find(el => {
                    const style = window.getComputedStyle(el);
                    return style.visibility === 'visible' && style.display !== 'none';
                })?.textContent || '';
                return visiblePager !== s.previous &&
                    JSON.stringify(Array.from(document.querySelectorAll(s.selector)).map(r=>
                        Array.from(r.querySelectorAll('td')).map(c=>c.textContent.trim())))!==JSON.stringify(s.rows);
                }''',arg={'pager':pager_selector,'previous':snapshot['pager'],
                    'selector':cfg.get('rows','table tbody tr'),'rows':snapshot['rows']},timeout=5000)
        except Exception as exc:
            raise QuotaUnverifiedError('学校订单翻页数据未确认，暂不推断剩余额度') from exc

    async def _read_order_snapshot(self, cfg):
        snapshot=None
        for _ in range(12):
            snapshot=await self.page.evaluate('''s=>({
                headers:Array.from(document.querySelectorAll(s.headers)).map(x=>x.textContent.trim()),
                rows:Array.from(document.querySelectorAll(s.rows)).map(r=>Array.from(r.querySelectorAll('td')).map(c=>c.textContent.trim())),
                pager:Array.from(document.querySelectorAll(s.pager)).find(el=>{
                    const style=window.getComputedStyle(el);
                    return style.visibility==='visible'&&style.display!=='none';
                })?.textContent||'',
                grid:!!document.querySelector('[role=columnheader]'),
                empty:document.body.innerText.includes('暂无数据')||document.body.innerText.includes('暂无预约'),
                login:!!document.querySelector('input[type=password]')
            })''',{'headers':cfg.get('headers',"[role='columnheader'], thead th"),
                'rows':cfg.get('rows','table tbody tr'),'pager':cfg.get('pager','.bh-pager-num')})
            if snapshot['login'] or 'authserver' in self.page.url:
                raise PermissionError('学校订单查询需要重新登录')
            if ('预约状态' in snapshot['headers'] and (snapshot['rows'] or snapshot['empty'])
                and (not snapshot.get('grid') or snapshot['pager'])):
                return snapshot
            await self.page.wait_for_timeout(250)
        raise QuotaUnverifiedError('学校订单列表尚未完整加载，暂不推断剩余额度')

    async def _find_order_fields(self, order_id):
        cfg=self.selectors.get('orders',{});seen=set()
        for _ in range(cfg.get('max_pages',200)):
            snapshot=await self._read_order_snapshot(cfg)
            for cells in snapshot['rows']:
                if len(cells)!=len(snapshot['headers']):continue
                fields=dict(zip(snapshot['headers'],cells))
                if fields.get('单号')==order_id:
                    return fields
            pager=re.search(r'(\d+)\s*[-–]\s*(\d+)\s*总记录数\s*(\d+)',snapshot['pager'])
            if not pager:break
            start,end,total=map(int,pager.groups())
            if end>=total or (start,end) in seen:break
            seen.add((start,end))
            await self._advance_order_page(snapshot,cfg)
        raise LookupError('学校订单列表暂未找到该订单，保留上次状态并继续核验')

    async def _find_existing_unlocked(self, target_date: str, time_slots: tuple[str, ...]) -> list[BookingRecord]:
        """按真实JQX列头/分页读完整记录；未知或未完整加载绝不视作零订单。"""
        await self._open_my_booking()
        cfg=self.selectors.get('orders',{})
        records={};seen_ranges=set();previous_end=0;expected_total=None
        for page_number in range(cfg.get('max_pages',200)):
            snapshot=await self._read_order_snapshot(cfg)
            headers=snapshot['headers']
            if not {'单号','预约时间段','场地名称','预约状态'}.issubset(headers):
                raise QuotaUnverifiedError('学校订单缺少必要业务列，暂不推断剩余额度')
            pager=re.search(r'(\d+)\s*[-–]\s*(\d+)\s*总记录数\s*(\d+)',snapshot['pager'])
            if snapshot['pager'] and not pager:
                raise QuotaUnverifiedError('学校订单分页格式变化，暂不推断剩余额度')
            if pager:
                start,end,total=map(int,pager.groups())
                if total == 0 and snapshot['empty']:
                    break
                if (start != previous_end+1 or not start<=end<=total or
                    (expected_total is not None and total!=expected_total) or
                    len(snapshot['rows'])!=end-start+1):
                    raise QuotaUnverifiedError('学校订单分页不完整或记录数发生变化，请重新核验额度')
                previous_end=end;expected_total=total
            for cells in snapshot['rows']:
                if not cells:continue
                if len(cells)!=len(headers):raise QuotaUnverifiedError('学校订单列数变化，暂不推断剩余额度')
                fields=dict(zip(headers,cells))
                if fields.get('体育项目') and fields['体育项目']!='羽毛球':continue
                date_match=re.search(r'(?<!\d)(20\d{2})[-/]?(\d{2})[-/]?(\d{2})(?!\d)',fields['预约时间段'])
                try:
                    row_date=datetime(*map(int,date_match.groups())).date().isoformat() if date_match else ''
                except ValueError:row_date=''
                if not row_date:
                    raise QuotaUnverifiedError('学校订单日期无法核验，暂不推断剩余额度')
                if row_date!=target_date:continue
                # 只拼接已核验的业务列，隐藏WID/操作文案不得替代单号和预约时间。
                text=' '.join(fields.get(k,'') for k in ('单号','预约时间段','场地名称'))
                parsed=parse_existing_row(text,target_date,time_slots,fields.get('预约状态',''),fields.get('订票时间',''),True,fields.get('是否支付'))
                if not parsed:
                    raise QuotaUnverifiedError('目标日期订单字段无法核验，暂不推断剩余额度')
                slot,court,status,order_id,created=parsed
                role,owner,evidence=classify_order_role(fields,self.current_user_id)
                now=datetime.now(CHINA_TZ)
                records[(order_id,role,owner,status)]=BookingRecord(slot,court,order_id,status,created or now,
                    confirmed_at=now,payment_deadline=created+timedelta(minutes=45) if created and is_pending_status(status) else None,
                    origin='existing',status_checked_at=now,reservation_date=target_date,
                    role=role,owner_id=owner,role_evidence=evidence)
            if not pager:break  # 普通HTML表格无分页器。
            start,end,total=map(int,pager.groups())
            if (start,end) in seen_ranges:raise QuotaUnverifiedError('学校订单分页未推进，已暂停额度判断')
            seen_ranges.add((start,end))
            if end>=total:break
            await self._advance_order_page(snapshot,cfg)
        else:raise QuotaUnverifiedError('学校订单超过安全核验页数上限，需人工核验目标日期额度')
        self.logger.info('学校订单核验完成：目标日期 %d 条，已按实际角色区分',len(records))
        return list(records.values())

    async def refresh_payment_status(self, records: list[BookingRecord]) -> list[BookingRecord]:
        """刷新待支付订单状态，并严格处理支付截止时间边界。"""
        pending = [record for record in records if is_pending_status(record.status)]
        if not pending:
            return records
        confirmed_expired = []
        for record in pending:
            await self.refresh_one(record)
            if any(marker in record.status for marker in EXPIRED_MARKERS):
                confirmed_expired.append(record)
        notify_payment_expired(confirmed_expired, self.logger)
        for record in confirmed_expired:
            self.logger.warning("订单 %s 已由学校系统确认超时/释放", record.order_id)
        return records

    async def verify(self, records: list[BookingRecord]) -> list[BookingRecord]:
        if self.wait_authenticated: await self.wait_authenticated()
        try:
            async with self._page_lock:
                if self.check_authenticated: self.check_authenticated()
                return await self._verify_unlocked(records)
        except PermissionError:
            if self.on_session_expired: self.on_session_expired()
            raise

    async def _verify_unlocked(self, records: list[BookingRecord]) -> list[BookingRecord]:
        if not records:
            return records

        # 实测“我的预约”为表格页，列含单号、预约时间段、场地名称、预约状态。
        await self._open_my_booking()
        for _ in range(12):
            for record in records:
                if record.confirmed_at or not record.order_id:
                    continue
                row = self.page.locator("tr").filter(has_text=record.order_id).first
                try:
                    if await row.is_visible(timeout=250):
                        status_text = await self._status_cell_text(row)
                        payment_flag = await self._payment_flag_text(row)
                        normalized = normalize_booking_status(status_text, payment_flag)
                        status = normalized if normalized is not None else "订单已创建，支付状态同步中"
                        record.status = status
                        record.confirmed_at = datetime.now(CHINA_TZ)
                        record.status_checked_at = record.confirmed_at if normalized else None
                        if not is_pending_status(record.status):
                            record.payment_deadline = None
                except Exception:
                    continue
            if all(record.confirmed_at for record in records):
                self.logger.info("已在“我的预约”中核验全部订单及状态")
                return records
            await self.page.wait_for_timeout(250)

        # 接口 code=0 + DHID 仍是订单创建证据，但与页面核验严格区分。
        for record in records:
            if record.order_id and not record.confirmed_at:
                record.status = "订单已创建，支付状态同步中"
                self.logger.warning(
                    "订单 %s 已由接口确认创建，正在继续同步真实支付状态",
                    record.order_id,
                )
        return records
