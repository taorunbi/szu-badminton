"""从官网安装到本项目私有工具目录；不改变PATH或Windows安全防护。"""
import io
import os
from pathlib import Path
import subprocess
import tempfile
from urllib.request import urlopen
import zipfile

DOWNLOAD='https://bin.ngrok.com/c/bNyj1mQVY4c/ngrok-v3-stable-windows-amd64.zip'


def extract_agent(content,folder):
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            entry=archive.getinfo('ngrok.exe')
            if entry.file_size>150*1024*1024:raise ValueError()
            target=Path(folder)/'ngrok.exe';target.write_bytes(archive.read(entry));return target
    except (zipfile.BadZipFile,KeyError,ValueError):raise ValueError('官方安装包格式未确认，已停止') from None


def main():
    if os.name!='nt':raise ValueError('此安装器仅用于64位Windows')
    from utils.ngrok_setup import MANAGED_NGROK,NgrokService
    if NgrokService.executable():
        print('ngrok is already installed. Use the connection page to check its version.');return
    folder=MANAGED_NGROK.parent;folder.mkdir(parents=True,exist_ok=True)
    print('Downloading ngrok from the official website. Windows signature must be valid.')
    with urlopen(DOWNLOAD,timeout=90) as response:content=response.read(64*1024*1024+1)
    if len(content)>64*1024*1024:raise ValueError('安装包超出预期大小，已停止')
    with tempfile.TemporaryDirectory(prefix='ngrok-install-',dir=folder) as temp:
        candidate=extract_agent(content,Path(temp));literal=str(candidate).replace("'","''")
        command=f"$s=Get-AuthenticodeSignature -LiteralPath '{literal}'; if($s.Status -ne 'Valid' -or $s.SignerCertificate.GetNameInfo([System.Security.Cryptography.X509Certificates.X509NameType]::SimpleName,$false) -ne 'ngrok, Inc.') {{exit 2}}"
        check=subprocess.run(['powershell.exe','-NoProfile','-NonInteractive','-Command',command],capture_output=True,creationflags=subprocess.CREATE_NO_WINDOW,timeout=40)
        if check.returncode:raise ValueError('Windows未确认官方签名，已停止；不会关闭安全防护')
        os.replace(candidate,MANAGED_NGROK)
    print('Official ngrok installed and signature verified. Configure the token in the local secure window, never in chat.')


if __name__=='__main__':
    try:main()
    except Exception:print('Installation not completed. Check your network and official Windows security prompt. Do not disable protection.');raise SystemExit(1)
