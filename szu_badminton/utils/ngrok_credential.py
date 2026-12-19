"""仅在Windows本机弹出凭据输入框；Authtoken保存在Windows凭据管理器。"""
import ctypes
import os
from ctypes import wintypes

TARGET='SZU-Badminton/ngrok-authtoken'


class Credential(ctypes.Structure):
    _fields_=[('Flags',wintypes.DWORD),('Type',wintypes.DWORD),('TargetName',wintypes.LPWSTR),
        ('Comment',wintypes.LPWSTR),('LastWritten',wintypes.FILETIME),('CredentialBlobSize',wintypes.DWORD),
        ('CredentialBlob',ctypes.POINTER(ctypes.c_ubyte)),('Persist',wintypes.DWORD),
        ('AttributeCount',wintypes.DWORD),('Attributes',ctypes.c_void_p),
        ('TargetAlias',wintypes.LPWSTR),('UserName',wintypes.LPWSTR)]


def credential_api():
    if os.name!='nt': raise RuntimeError('本机凭据向导仅支持Windows')
    api=ctypes.WinDLL('advapi32',use_last_error=True)
    api.CredReadW.argtypes=[wintypes.LPCWSTR,wintypes.DWORD,wintypes.DWORD,ctypes.POINTER(ctypes.POINTER(Credential))]
    api.CredReadW.restype=wintypes.BOOL
    api.CredWriteW.argtypes=[ctypes.POINTER(Credential),wintypes.DWORD];api.CredWriteW.restype=wintypes.BOOL
    api.CredFree.argtypes=[ctypes.c_void_p]
    return api


def get_authtoken():
    if os.name!='nt': return None
    api=credential_api();pointer=ctypes.POINTER(Credential)()
    if not api.CredReadW(TARGET,1,0,ctypes.byref(pointer)): return None
    try:
        return ctypes.string_at(pointer.contents.CredentialBlob,pointer.contents.CredentialBlobSize).decode('utf-8')
    finally: api.CredFree(pointer)


def save_authtoken(value):
    if not value or len(value)>512 or any(c.isspace() for c in value): raise ValueError('请输入完整的Authtoken，不带空格')
    api=credential_api();blob=(ctypes.c_ubyte*len(value.encode()))(*value.encode())
    credential=Credential(Type=1,TargetName=TARGET,CredentialBlobSize=len(blob),CredentialBlob=blob,Persist=2,
                          UserName='ngrok')
    try:
        if not api.CredWriteW(ctypes.byref(credential),0): raise OSError('Windows凭据保存失败')
    finally: ctypes.memset(blob,0,len(blob))


def main():
    import tkinter as tk
    from tkinter import messagebox
    root=tk.Tk();root.title('ngrok · 本机安全凭据');root.geometry('500x235');root.resizable(False,False)
    tk.Label(root,text='粘贴你的 ngrok Authtoken',font=('Microsoft YaHei',14)).pack(pady=(20,8))
    tk.Label(root,text='仅保存到当前Windows用户的凭据管理器，不进入项目、浏览器或日志。',wraplength=455).pack()
    field=tk.Entry(root,show='●',width=50);field.pack(pady=15);field.focus_set()
    def save():
        value=field.get().strip();field.delete(0,'end')
        try: save_authtoken(value)
        except Exception: messagebox.showerror('未保存','凭据保存失败，请检查输入及Windows用户权限。');return
        messagebox.showinfo('已保存','Authtoken已保存。返回连接页点击「检测安装与配置」。');root.destroy()
    tk.Button(root,text='保存到Windows凭据管理器',command=save).pack()
    root.mainloop()


if __name__=='__main__':main()
