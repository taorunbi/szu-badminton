"""开机/无控制台入口，只启动现有app，不另建预约引擎。"""
import os
from pathlib import Path
import subprocess
import sys

if __name__=='__main__':
    root=Path(__file__).resolve().parent
    subprocess.Popen([sys.executable,str(root/'app.py')],cwd=root,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name=='nt' else 0)
