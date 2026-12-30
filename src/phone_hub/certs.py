"""Local CA and short-lived LAN TLS leaf. Never serve the key directory."""
from datetime import datetime, timedelta, timezone
import ipaddress
from pathlib import Path

CERTS = Path(__file__).resolve().parents[2]/"certs"
GUIDE = """1. iPhone 用 Safari 打开 HTTP 面板，点下载 CA，允许下载描述文件。
2. 设置 → 通用 → VPN 与设备管理，安装 Phone Hub Local CA。
3. 设置 → 通用 → 关于本机 → 证书信任设置，开启完全信任，再打开 HTTPS 移动页。"""


def ensure(ip):
    """Reuse a current leaf. Keep the certificate builder out of the serving process."""
    import ssl
    import time
    import subprocess
    import sys
    if all((CERTS/name).is_file() for name in ("server.pem","server.key","ca.cer")):
        try:
            info = ssl._ssl._test_decode_cert(str(CERTS/"server.pem"))
            if (("IP Address",ip) in info["subjectAltName"] and
                    ssl.cert_time_to_seconds(info["notAfter"]) > time.time()+86400):
                return
        except (AttributeError, KeyError, OSError, ValueError):
            pass
    subprocess.run([sys.executable,str(CERTS.parent/"run_hub.py"),
                    "--gen-cert","--ip",ip],check=True,stdout=subprocess.DEVNULL)


def generate(ip, directory=CERTS):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization as ser
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID
    directory.mkdir(exist_ok=True,parents=True)
    now = datetime.now(timezone.utc)

    def write_key(name):
        key = ec.generate_private_key(ec.SECP256R1())
        (directory/name).write_bytes(key.private_bytes(ser.Encoding.PEM,
                                   ser.PrivateFormat.PKCS8,ser.NoEncryption()))
        return key

    def builder(name,key,issuer,days,ca):
        subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME,name)])
        return (x509.CertificateBuilder().subject_name(subject).issuer_name(issuer or subject)
                .public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now-timedelta(minutes=5)).not_valid_after(now+timedelta(days=days))
                .add_extension(x509.BasicConstraints(ca=ca,path_length=0 if ca else None),True)
                .add_extension(x509.KeyUsage(True,False,False,False,False,ca,ca,False,False),True)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()),False))

    root = directory/"ca.cer"
    if root.exists():
        ca = x509.load_der_x509_certificate(root.read_bytes())
        signer = ser.load_pem_private_key((directory/"ca.key").read_bytes(),None)
    else:
        signer = write_key("ca.key")
        ca = builder("Phone Hub Local CA",signer,None,3650,True).sign(signer,hashes.SHA256())
        root.write_bytes(ca.public_bytes(ser.Encoding.DER))
    key = write_key("server.key")
    names = [x509.IPAddress(ipaddress.ip_address(addr)) for addr in {ip,"127.0.0.1"}]
    leaf = (builder(ip,key,ca.subject,180,False)
            .add_extension(x509.SubjectAlternativeName(names+[x509.DNSName("localhost")]),False)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(signer.public_key()),False)
            .sign(signer,hashes.SHA256()))
    (directory/"server.pem").write_bytes(leaf.public_bytes(ser.Encoding.PEM))
