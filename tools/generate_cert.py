from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from phone_hub.certs import generate, GUIDE
from phone_hub.network_diag import lan_ip

if __name__ == "__main__":
    ip = lan_ip()
    generate(ip)
    print("已生成证书", ip, GUIDE, sep="\n")
