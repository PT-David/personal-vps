"""在可信端以内存生成配置。调用方只通过 SSH 将结果交给 HOME。"""
from base64 import urlsafe_b64encode
from datetime import datetime, timedelta, timezone
from ipaddress import IPv4Address
from secrets import token_hex, token_urlsafe
from uuid import uuid4

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization as ser
from cryptography.hazmat.primitives.asymmetric import ec, x25519
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


def issue(sni):
    """临时专用 CA，仅返回根证书和服务证书、服务私钥。"""
    now = datetime.now(timezone.utc)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    leaf_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "HOME " + token_hex(8))])

    def cert(key, name, is_ca):
        builder = (x509.CertificateBuilder().subject_name(name).issuer_name(ca_name)
                   .public_key(key.public_key()).serial_number(x509.random_serial_number())
                   .not_valid_before(now - timedelta(minutes=10))
                   .not_valid_after(now + timedelta(days=365 if is_ca else 180))
                   .add_extension(x509.BasicConstraints(ca=is_ca, path_length=0 if is_ca else None), True))
        if not is_ca:
            builder = (builder.add_extension(x509.SubjectAlternativeName([x509.DNSName(sni)]), False)
                       .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False))
        return builder.sign(ca_key, hashes.SHA256()).public_bytes(ser.Encoding.PEM).decode()

    ca = cert(ca_key, ca_name, True)
    leaf = cert(leaf_key, x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, sni)]), False)
    pem = leaf_key.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8, ser.NoEncryption())
    return ca, leaf, pem.decode()


def render(home_v4, lc_v4, provider_fqdn, tcp_inside, tcp_outside, reality_sni, hy_sni,
           reality_target, udp_inside=None, udp_outside=None):
    """UDP 对必须已实测。不提供时仅生成 VLESS，避免保留未使用的凭证。"""
    home, source = str(IPv4Address(home_v4)), str(IPv4Address(lc_v4))
    if not IPv4Address(source).is_global or not IPv4Address(home).is_private:
        raise ValueError("check HOME and LC addresses")
    if (udp_inside is None) != (udp_outside is None):
        raise ValueError("incomplete UDP pair")
    for port in (tcp_inside, tcp_outside, udp_inside, udp_outside):
        if port is not None and (type(port) is not int or not 1024 <= port <= 65535):
            raise ValueError("invalid mapping")
    key = x25519.X25519PrivateKey.generate()
    private = urlsafe_b64encode(key.private_bytes_raw()).decode().rstrip("=")
    public = urlsafe_b64encode(key.public_key().public_bytes_raw()).decode().rstrip("=")
    uid, short = str(uuid4()), token_hex(8)
    flow = "xtls-rprx-vision"
    vr = {"target": reality_target, "serverNames": [reality_sni],
          "privateKey": private, "shortIds": [short]}
    vless = {"tag": "vl", "listen": home, "port": tcp_inside, "protocol": "vless",
             "settings": {"decryption": "none", "users": [{"id": uid, "flow": flow}]},
             "streamSettings": {"network": "raw", "security": "reality", "realitySettings": vr}}
    hy = None
    if udp_inside is not None:
        auth = token_urlsafe(32)
        ca, crt, pem = issue(hy_sni)
        hy = {"tag": "hy", "listen": home, "port": udp_inside, "protocol": "hysteria",
              "settings": {"version": 2, "users": [{"auth": auth}]},
              "streamSettings": {"network": "hysteria", "security": "tls",
                                 "hysteriaSettings": {"version": 2},
                                 "tlsSettings": {"alpn": ["h3"], "minVersion": "1.3",
                                                 "certificates": [{"certificate": crt.splitlines(),
                                                                   "key": pem.splitlines()}]}}}
    deny = ["0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16",
            "172.16.0.0/12", "192.0.0.0/24", "192.168.0.0/16", "198.18.0.0/15",
            "224.0.0.0/3", "::/0", source + "/32", "192.0.2.0/24"]
    server = {
        "log": {"loglevel": "none", "access": "none"},
        "inbounds": [vless] + ([hy] if udp_inside is not None else []),
        "outbounds": [{"tag": "deny", "protocol": "blackhole"},
                      {"tag": "egress", "protocol": "freedom",
                       "settings": {"targetStrategy": "ForceIPv4",
                                    "finalRules": [{"action": "block", "ip": deny}]}}],
        "routing": {"rules": [{"inboundTag": ["vl", "hy"], "sourceIP": [source + "/32"],
                               "outboundTag": "egress"}]},
    }
    client = {"vless": {"protocol": "vless", "settings": {
        "address": provider_fqdn, "port": tcp_outside, "id": uid, "encryption": "none", "flow": flow},
        "streamSettings": {"network": "raw", "security": "reality",
                           "realitySettings": {"fingerprint": "chrome", "serverName": reality_sni,
                                               "password": public, "shortId": short}}}}
    if hy is not None:
        client["hy2"] = {"host": provider_fqdn, "port": udp_outside, "auth": auth, "sni": hy_sni, "ca": ca}
    return server, client, hy
