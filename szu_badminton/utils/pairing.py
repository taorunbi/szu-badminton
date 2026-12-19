"""短期配对码与独立设备会话；不会写入学校账号或普通预约配置。"""
import hashlib
import hmac
import secrets
import time
import json
from pathlib import Path


class PairingError(ValueError):
    def __init__(self, message, status=403, retry_after=0, reason='rejected'):
        super().__init__(message)
        self.status, self.retry_after = status, retry_after
        self.reason = reason


class PairingManager:
    CODE_TTL = 300
    COOLDOWN = 30
    SESSION_TTL = 12*3600
    TRUST_TTL = 3*24*3600

    def __init__(self, path=None, *, digits=6, clock=time.time):
        if digits not in (4, 6):
            raise ValueError('配对码仅支持 6 位，或受额外身份控制保护的 4 位')
        self.path = Path(path) if path else None
        self.digits, self.clock = digits, clock
        self._code = None
        self._expires = 0
        self._attempts = 0
        self._failures = {}
        self._sessions = {}
        self._generation = secrets.randbits(52)
        self._completed_generation = 0
        # 升级时只删除明确指定的旧授权文件，既不读取旧凭证，也不恢复30天会话。
        if self.path:
            for legacy in (self.path, self.path.with_suffix('.tmp')):
                if legacy.is_file(): legacy.unlink()
        self._trust_path=self.path.with_name('trusted_devices.bin') if self.path else None
        if self._trust_path:
            from utils.secret_store import read_secret
            try:
                saved=json.loads(read_secret(self._trust_path) or b'{}')
                if saved.get('version')==3:
                    for digest,device in list(saved.get('devices',{}).items())[:32]:
                        if (len(digest)==64 and device.get('trusted') is True and
                            self.clock()<device['expires']<=device['created']+self.TRUST_TTL):
                            self._sessions[digest]=device
            except (OSError,ValueError,TypeError,KeyError):pass

    def _save_trust(self):
        if self._trust_path:
            from utils.secret_store import write_secret
            values={k:v for k,v in self._sessions.items() if v.get('trusted') and v['expires']>self.clock()}
            write_secret(self._trust_path,json.dumps({'version':3,'devices':values}).encode())

    def public_status(self):
        state=self.code_status()
        return {'available':bool(state['code']),'expires':state['expires'],'digits':self.digits,'generation':self._generation,'server_time':self.clock()}

    def revoke_code(self):
        self._code=None;self._expires=0;self._generation+=1

    def issue_code(self):
        self._generation += 1
        self._code = f'{secrets.randbelow(10**self.digits):0{self.digits}d}'
        self._expires = self.clock()+self.CODE_TTL
        self._attempts = 0
        return self.code_status()

    def code_status(self):
        valid = bool(self._code and self._expires>self.clock() and self._attempts<10)
        return {'code':self._code if valid else None, 'expires':self._expires,
                'remaining':max(0,int(self._expires-self.clock())) if valid else 0,
                'digits':self.digits,'generation':self._generation,
                'completed_generation':self._completed_generation}

    @staticmethod
    def _digest(token):
        return hashlib.sha256(token.encode('utf-8')).hexdigest()

    def pair(self, code, principal, name, *, trust=False):
        now = self.clock()
        # 失败记录有界，防止不断更换对端制造内存累积。
        self._failures = {k:v for k,v in self._failures.items() if v[2]>now}
        count, blocked, _ = self._failures.get(principal,(0,0,0))
        if blocked>now:
            raise PairingError('尝试过多，请稍后再试',429,int(blocked-now)+1)
        if count>=5:
            count = 0
        if self._attempts>=10:
            raise PairingError('本配对码尝试次数已用尽，请在电脑重新生成',429)
        if not self._code:
            raise PairingError('请在电脑的「手机连接」页面生成新的配对码',410)
        if now>=self._expires:
            self._code = None
            raise PairingError('配对码已过期，请在电脑重新生成',410)
        correct = (isinstance(code,str) and code.isascii() and code.isdigit()
                   and len(code)==self.digits and hmac.compare_digest(code,self._code))
        if not correct:
            self._attempts += 1
            count += 1
            if principal not in self._failures and len(self._failures)>=256:
                raise PairingError('暂时无法配对，请稍后再试',429,self.COOLDOWN)
            self._failures[principal] = (count,now+self.COOLDOWN if count>=5 else 0,now+600)
            raise PairingError('配对码错误，请重新输入',429 if count>=5 else 403,
                               self.COOLDOWN if count>=5 else 0,reason='invalid_code')
        token = secrets.token_urlsafe(32)
        digest = self._digest(token)
        clean_name = ''.join(c for c in str(name or '手机') if c.isprintable())[:40].strip() or '手机'
        device = {'id':secrets.token_hex(12),'name':clean_name,'created':now,
                  'expires':now+(self.TRUST_TTL if trust else self.SESSION_TTL),'principal':principal,'trusted':bool(trust)}
        self._sessions = {k:v for k,v in self._sessions.items() if v['expires']>now}
        if len(self._sessions)>=32:
            raise PairingError('已配对设备过多，请先在电脑撤销旧设备',409)
        self._sessions[digest] = device
        if trust:
            try:self._save_trust()
            except OSError:
                self._sessions.pop(digest,None)
                raise PairingError('无法安全保存设备信任，请关闭3天信任选项后重试',503)
        self._completed_generation = self._generation
        self._code = None  # 一次性：配对成功后立即作废，其他设备需要新码。
        self._failures.pop(principal,None)
        return token, dict(device)

    def valid_session(self, token, principal=None):
        if not isinstance(token,str) or not 30<=len(token)<=128:
            return False
        device = self._sessions.get(self._digest(token))
        return bool(device and self.clock()<device['expires']
                    and (principal is None or device['principal']==principal))

    def devices(self):
        return [dict(v) for v in self._sessions.values() if v['expires']>self.clock()]

    def revoke(self, device_id):
        removed = {k:v for k,v in self._sessions.items() if v['id']==device_id}
        if not removed:
            return False
        self._sessions = {k:v for k,v in self._sessions.items() if v['id']!=device_id}
        if any(v.get('trusted') for v in removed.values()):
            try:self._save_trust()
            except OSError:
                self._sessions.update(removed)
                raise PairingError('设备撤销未保存，请重试；未报告虚假成功',503)
        return True

    def logout(self, token):
        device = self._sessions.get(self._digest(token)) if token else None
        return self.revoke(device['id']) if device else False

