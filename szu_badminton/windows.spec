# 构建目录式EXE；白名单资源，绝不收集data/.env/Session/学校Cookie。
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files
base=Path(SPECPATH)
datas=collect_data_files('nicegui')+collect_data_files('playwright')
datas += [(str(base/'config/selectors.json'),'config'),(str(base/'config/platform_public.json'),'config'),(str(base/'static/pwa'),'static/pwa')]
a=Analysis([str(base/'app.py')],pathex=[str(base)],binaries=[],datas=datas,
    hiddenimports=['utils.ngrok_credential','utils.startup','utils.desktop_diagnostics','engineio.async_drivers.asgi'],
    excludes=['pytest','matplotlib','pandas','scipy','torch'],noarchive=False)
pyz=PYZ(a.pure)
exe=EXE(pyz,a.scripts,[],exclude_binaries=True,name='SZU-Badminton',debug=False,
    bootloader_ignore_signals=False,strip=False,upx=False,console=False,disable_windowed_traceback=False,
    icon=str(base/'static/pwa/icon.ico'),version=str(base.parent/'branding/windows_version_info.txt'))
coll=COLLECT(exe,a.binaries,a.datas,strip=False,upx=False,name='SZU-Badminton')
