"""主机私密记录：Windows DPAPI绑定当前用户，普通配置中不保存会话或签名私钥。"""
import ctypes
import os
from pathlib import Path
from ctypes import wintypes


class Blob(ctypes.Structure):
    _fields_=[('size',wintypes.DWORD),('data',ctypes.POINTER(ctypes.c_ubyte))]


def _protect(value,decode=False):
    if os.name!='nt':
        raise OSError('持久设备授权需要Windows DPAPI；当前平台不保存长期授权')
    source=(ctypes.c_ubyte*len(value))(*value);incoming=Blob(len(value),source);out=Blob()
    api=ctypes.WinDLL('crypt32',use_last_error=True)
    name='CryptUnprotectData' if decode else 'CryptProtectData'
    operation=getattr(api,name)
    operation.argtypes=[ctypes.POINTER(Blob),ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p,ctypes.c_void_p,wintypes.DWORD,ctypes.POINTER(Blob)]
    operation.restype=wintypes.BOOL
    if not operation(ctypes.byref(incoming),None,None,None,None,1,ctypes.byref(out)):
        raise OSError('无法读取或保护当前Windows用户的私密记录')
    try:return ctypes.string_at(out.data,out.size)
    finally:ctypes.windll.kernel32.LocalFree(out.data)


def read_secret(path):
    path=Path(path)
    return _protect(path.read_bytes(),True) if path.is_file() else None


def write_secret(path,value):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    protected=_protect(value);temp=path.with_suffix('.private-tmp')
    temp.write_bytes(protected);os.replace(temp,path)
