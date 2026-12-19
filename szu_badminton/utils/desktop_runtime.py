"""源码与EXE共用路径；用户数据不写入打包器内部资源目录。"""
import os
import sys
from pathlib import Path

def state_root(source, *, frozen=None, environ=None):
    env=os.environ if environ is None else environ
    frozen=getattr(sys,'frozen',False) if frozen is None else frozen
    if env.get('SZU_STATE_ROOT'):
        return Path(env['SZU_STATE_ROOT']).expanduser().resolve()
    if not frozen:return Path(source)
    return Path(env.get('LOCALAPPDATA',str(Path.home()/'.local/share')))/'SZU-Badminton'

def helper_command(module,*,executable=None,frozen=None):
    executable=executable or sys.executable
    frozen=getattr(sys,'frozen',False) if frozen is None else frozen
    if frozen:
        flags={'utils.ngrok_credential':'--ngrok-credential','utils.startup':'--startup-settings'}
        return [executable,flags[module]]
    return [executable,'-m',module]

def host_exit_allowed(scope,service):
    from utils.access import access_context
    try:return bool(access_context(scope,service)['admin'])
    except Exception:return False
