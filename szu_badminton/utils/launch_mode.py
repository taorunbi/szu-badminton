"""手机启动器遵循已保存的公网模式，LAN只作为未配置公网时的备用。"""
from utils.connections import load_connection_config


def phone_environment(path,env):
    values=dict(env)
    config=load_connection_config(path,values)
    if config.remote_mode=='ngrok':
        values.update(SZU_LAN_ACCESS='false',SZU_REMOTE_MODE='ngrok',SZU_REMOTE_URL=config.remote_url,SZU_NGROK_USERS=','.join(config.users))
    elif config.remote_mode=='off':values['SZU_LAN_ACCESS']='true'
    return values


def main():
    import os,subprocess,sys
    from pathlib import Path
    from dotenv import load_dotenv
    root=Path(__file__).resolve().parents[1];load_dotenv(root/'.env')
    values=phone_environment(root/'data/connection_config.json',os.environ)
    raise SystemExit(subprocess.call([sys.executable,str(root/'app.py')],cwd=root,env=values))


if __name__=='__main__':main()
