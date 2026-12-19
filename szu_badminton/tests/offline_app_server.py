"""仅用于入口冒烟：运行隔离副本的真实app.py，但不打开Windows可见窗口。"""
import runpy
import sys
from pathlib import Path
from nicegui import app, ui

root = Path(sys.argv[1])
sys.path.insert(0,str(root))
run = ui.run

@app.get('/_entry_shutdown')
def shutdown_entry():
    app.shutdown()
    return {'ok':True}
def hidden_run(**kwargs):
    kwargs['show'] = False
    run(**kwargs)
ui.run = hidden_run
runpy.run_path(str(root/'app.py'),run_name='__main__')
