"""优先复用已安装的正式浏览器，减少首次安装耗时和重复下载。"""
from pathlib import Path
from booking.browser import BrowserManager


def has_system_browser():
    return any(Path(options['executable_path']).is_file() for _,options in BrowserManager._system_browser_candidates() if options.get('executable_path'))


if __name__=='__main__':
    import subprocess,sys
    if has_system_browser():print('Installed Edge/Chrome detected; no additional browser download is needed.')
    else:raise SystemExit(subprocess.call([sys.executable,'-m','playwright','install','chromium']))
