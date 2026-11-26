import os
import sys
import time

BASE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE)
os.environ.setdefault('NAMASTE_BUDDHA_DATA_DIR', BASE)
import server
from lan_discovery import DiscoveryResponder


def discovery_urls():
    urls = ["http://%s:8789" % ip for ip in server._lan_addresses()]
    try:
        from receipts import receipt_base_url
        public = receipt_base_url().rstrip("/")
        if public:
            urls.insert(0, public)
    except Exception:
        pass
    return urls


# Bind all interfaces so phones on the same Wi-Fi can reach the ERP directly
# (Method A). The Cloudflare tunnel still targets 127.0.0.1:8789 for Method B.
server.start_receipt_server(host='0.0.0.0', port=8789)
discovery = DiscoveryResponder(discovery_urls)
try:
    discovery.start()
except OSError as exc:
    print("LAN discovery unavailable: %s" % exc, flush=True)
print('namaste-buddha mobile server running on 0.0.0.0:8789', flush=True)
try:
    while True:
        time.sleep(60)
finally:
    discovery.stop()
