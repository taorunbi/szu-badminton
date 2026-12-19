"""原生APK通过系统浏览器OAuth获取一次性PKCE授权；不搬运浏览器Cookie。"""
import base64
import hashlib
import hmac
import json
import re
import secrets
import time
from pathlib import Path
from cryptography.hazmat.primitives import serialization,hashes
from cryptography.hazmat.primitives.asymmetric import rsa,padding


def b64(value):return base64.urlsafe_b64encode(value).decode().rstrip('=')
def unb64(value):return base64.urlsafe_b64decode(value+'='*((-len(value))%4))


class NativeAuth:
    def __init__(self,url,users,path=None,clock=time.time):
        self.url,self.users,self.clock=url,users,clock;self.pending={}
        value=None
        if path:
            from utils.secret_store import read_secret
            value=read_secret(path)
        self.key=serialization.load_pem_private_key(value,password=None) if value else rsa.generate_private_key(public_exponent=65537,key_size=2048)
        if path and not value:
            from utils.secret_store import write_secret
            write_secret(path,self.key.private_bytes(serialization.Encoding.PEM,serialization.PrivateFormat.PKCS8,serialization.NoEncryption()))
        self.kid=b64(hashlib.sha256(self.key.public_key().public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo)).digest())[:24]

    def grant(self,challenge,state,principal):
        if not re.fullmatch(r'[A-Za-z0-9_-]{43}',challenge or '') or not re.fullmatch(r'[A-Za-z0-9_-]{24,128}',state or ''):
            raise ValueError('原生认证参数无效，请从APK重新发起')
        email=principal.removeprefix('ngrok:')
        if principal!='ngrok:'+email or email not in self.users():raise ValueError('仅允许已通过本人OAuth的账号授权')
        now=self.clock();self.pending={k:v for k,v in self.pending.items() if v['until']>now}
        if len(self.pending)>=32:raise ValueError('待授权设备过多，请稍后重试')
        code=secrets.token_urlsafe(32)
        self.pending[code]={'challenge':challenge,'email':email,'until':now+90,'attempts':0}
        return code

    def exchange(self,code,verifier):
        pending=self.pending.get(code)
        if not pending or self.clock()>=pending['until'] or pending['attempts']>=5:raise ValueError('授权已失效，请重新进行浏览器认证')
        pending['attempts']+=1
        if not re.fullmatch(r'[A-Za-z0-9._~-]{43,128}',verifier or '') or not hmac.compare_digest(b64(hashlib.sha256(verifier.encode()).digest()),pending['challenge']):
            raise ValueError('设备认证校验失败，请重试')
        self.pending.pop(code,None)
        return self.issue(pending['email'])

    def issue(self,email):
        if email not in self.users() or not self.url():raise ValueError('公网本人身份尚未配置')
        now=int(self.clock());header=b64(json.dumps({'alg':'RS256','typ':'JWT','kid':self.kid}).encode())
        payload=b64(json.dumps({'iss':self.url(),'aud':'szu-android','email':email,'iat':now,'exp':now+259200,'jti':secrets.token_urlsafe(16)}).encode())
        data=(header+'.'+payload).encode();signature=self.key.sign(data,padding.PKCS1v15(),hashes.SHA256())
        return data.decode()+'.'+b64(signature)

    def verify(self,token):
        try:
            if not isinstance(token,str) or len(token)>4096:raise ValueError()
            head,body,signature=token.split('.');header=json.loads(unb64(head));claims=json.loads(unb64(body))
            if header.get('alg')!='RS256' or header.get('kid')!=self.kid:raise ValueError()
            self.key.public_key().verify(unb64(signature),(head+'.'+body).encode(),padding.PKCS1v15(),hashes.SHA256())
            now=self.clock()
            if (claims.get('iss')!=self.url() or claims.get('aud')!='szu-android' or claims.get('email') not in self.users()
                or not now<claims['exp']<=claims['iat']+259200 or claims['iat']>now+30):raise ValueError()
            return claims
        except Exception:raise ValueError('设备身份凭据无效或已过期，请重新进行浏览器认证') from None

    def jwks(self):
        numbers=self.key.public_key().public_numbers()
        encode=lambda v:b64(v.to_bytes((v.bit_length()+7)//8,'big'))
        return {'keys':[{'kty':'RSA','use':'sig','alg':'RS256','kid':self.kid,'n':encode(numbers.n),'e':encode(numbers.e)}]}
