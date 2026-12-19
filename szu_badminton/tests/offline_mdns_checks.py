"""实测本机多播发现；不能替代真实 iOS/Android 同网验收。"""
import asyncio
import socket
import sys
import uuid
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from utils.connections import ConnectionConfig,ConnectionService,lan_ipv4


async def main():
    from zeroconf import Zeroconf,IPVersion
    ips = lan_ipv4()
    if not ips: raise RuntimeError('没有私网接口，无法测试mDNS')
    config = ConnectionConfig.from_env({'SZU_LAN_ACCESS':'true','SZU_DEVICE_NAME':'szu-test-'+uuid.uuid4().hex[:8]})
    service = ConnectionService(config,8102)
    listener = None
    try:
        await service.start()
        if not service.mdns_ready: raise RuntimeError(service.mdns_status)
        listener = await asyncio.to_thread(Zeroconf,interfaces=ips,ip_version=IPVersion.V4Only)
        result = await asyncio.to_thread(listener.get_service_info,'_http._tcp.local.',config.hostname[:-6]+'._http._tcp.local.',5000)
        assert result and result.port==8102 and result.server==config.hostname+'.'
        assert set(result.parsed_addresses())==set(ips)
        try:
            addresses = await asyncio.to_thread(socket.getaddrinfo,config.hostname,8102,socket.AF_INET)
            system = bool({r[4][0] for r in addresses}&set(ips))
        except OSError: system = False
        print(f'offline_mdns_checks: multicast discovery passed; Windows resolver={system}; real phones not tested')
    finally:
        if listener: await asyncio.to_thread(listener.close)
        await service.shutdown()


if __name__=='__main__': asyncio.run(main())
