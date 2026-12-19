"""当前用户可选开机启动；不需管理员权限、不绕过Windows安全策略。"""
from pathlib import Path
import subprocess
import sys

RUN_NAME='SZU Badminton Console'


def startup_command(root):
    if getattr(sys,'frozen',False):return subprocess.list2cmdline([sys.executable])
    root=Path(root).resolve()
    return subprocess.list2cmdline([str(root/'.venv/Scripts/pythonw.exe'),str(root/'windows_start.py')])


def main():
    import tkinter as tk
    from tkinter import messagebox
    import winreg
    root=tk.Tk();root.withdraw();base=Path(__file__).resolve().parents[1]
    if not getattr(sys,'frozen',False) and not (base/'.venv/Scripts/pythonw.exe').is_file():
        messagebox.showerror('未安装','请先完成首次安装');return
    choice=messagebox.askyesnocancel('开机启动设置','是否启用当前Windows用户登录后自动启动预约控制台？\n\n“是”：启用；“否”：移除；“取消”：不修改。\n只启动控制台及已配置的安全隧道，不会自动抢场。\n移动项目文件夹后需重新设置。')
    if choice is None:return
    try:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER,r'Software\Microsoft\Windows\CurrentVersion\Run') as key:
            if choice:winreg.SetValueEx(key,RUN_NAME,0,winreg.REG_SZ,startup_command(base))
            else:
                try:winreg.DeleteValue(key,RUN_NAME)
                except FileNotFoundError:pass
        messagebox.showinfo('设置完成','已启用开机启动' if choice else '已关闭开机启动')
    except OSError:messagebox.showerror('未完成','Windows未允许保存开机启动设置；未改变安全策略，请继续使用普通启动器。')
    root.destroy()


if __name__=='__main__':main()
