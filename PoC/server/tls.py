"""
HTTPS para o PWA: mic, service worker e push só funcionam em contexto seguro (HTTPS ou localhost).

- ensure_certs: uma CA local (CERTS_DIR/ca.crt, instalada uma vez no celular) e o certificado do
  servidor, assinado por ela, com o IP da LAN no SAN. O do servidor é refeito quando os nomes/IPs
  mudam (DHCP) ou perto de vencer; a CA é mantida.
- start_proxy: um proxy TLS em HTTPS_PORT que repassa os bytes para o uvicorn (http://127.0.0.1:PORT).
  Fica tudo num processo só (mesmas sessões, alarmes e STT), e o Pi continua em ws://:PORT.
"""
import asyncio
import datetime as dt
import ipaddress
import logging
import os
import socket
import ssl

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

log = logging.getLogger("tls")

CA_DAYS = 3650
SERVER_DAYS = 397  # limite do iOS/Chrome para certificados de servidor
RENEW_BEFORE = dt.timedelta(days=30)
PIPE_CHUNK = 64 * 1024


def lan_ip() -> str | None:
    """IP da interface com rota padrão (não manda nenhum pacote)."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
        except OSError:
            return None


def _names(extra: list[str]) -> list[str]:
    names = ["localhost", "127.0.0.1", socket.gethostname()]
    if ip := lan_ip():
        names.append(ip)
    for n in extra:
        if n not in names:
            names.append(n)
    return names


def _san(names: list[str]) -> list[x509.GeneralName]:
    out: list[x509.GeneralName] = []
    for n in names:
        try:
            out.append(x509.IPAddress(ipaddress.ip_address(n)))
        except ValueError:
            out.append(x509.DNSName(n))
    return out


def _write(path: str, data: bytes, private: bool = False):
    tmp = f"{path}.tmp"
    with open(tmp, "wb") as f:
        f.write(data)
    if private:
        os.chmod(tmp, 0o600)
    os.replace(tmp, path)


def _key_pem(key) -> bytes:
    return key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                             serialization.NoEncryption())


def _ensure_ca(d: str):
    key_path, crt_path = os.path.join(d, "ca.key"), os.path.join(d, "ca.crt")
    if os.path.exists(key_path) and os.path.exists(crt_path):
        with open(key_path, "rb") as f:
            key = serialization.load_pem_private_key(f.read(), None)
        with open(crt_path, "rb") as f:
            return key, x509.load_pem_x509_certificate(f.read())
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"Minnie Local CA ({socket.gethostname()})")])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name).issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=CA_DAYS))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(x509.KeyUsage(
            digital_signature=True, key_cert_sign=True, crl_sign=True, content_commitment=False,
            key_encipherment=False, data_encipherment=False, key_agreement=False, encipher_only=False,
            decipher_only=False), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .sign(key, hashes.SHA256())
    )
    _write(key_path, _key_pem(key), private=True)
    _write(crt_path, cert.public_bytes(serialization.Encoding.PEM))
    log.info("CA local criada: %s (instale no celular)", crt_path)
    return key, cert


def _server_ok(crt_path: str, ca_cert, names: list[str]) -> bool:
    try:
        with open(crt_path, "rb") as f:
            cert = x509.load_pem_x509_certificate(f.read())
    except (OSError, ValueError):
        return False
    if cert.issuer != ca_cert.subject:
        return False
    if cert.not_valid_after_utc - dt.datetime.now(dt.timezone.utc) < RENEW_BEFORE:
        return False
    san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    return set(san) == set(_san(names))


def ensure_certs(d: str, extra_hosts: list[str]) -> tuple[str, str, list[str]]:
    """Devolve (server.crt, server.key, nomes no certificado), criando o que faltar."""
    os.makedirs(d, exist_ok=True)
    ca_key, ca_cert = _ensure_ca(d)
    names = _names(extra_hosts)
    crt_path, key_path = os.path.join(d, "server.crt"), os.path.join(d, "server.key")
    if _server_ok(crt_path, ca_cert, names) and os.path.exists(key_path):
        return crt_path, key_path, names
    key = ec.generate_private_key(ec.SECP256R1())
    now = dt.datetime.now(dt.timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, names[-1])]))
        .issuer_name(ca_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - dt.timedelta(minutes=5))
        .not_valid_after(now + dt.timedelta(days=SERVER_DAYS))
        .add_extension(x509.SubjectAlternativeName(_san(names)), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.KeyUsage(
            digital_signature=True, key_encipherment=False, content_commitment=False, data_encipherment=False,
            key_agreement=False, key_cert_sign=False, crl_sign=False, encipher_only=False,
            decipher_only=False), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    _write(key_path, _key_pem(key), private=True)
    # a cadeia inclui a CA (alguns clientes não a montam sozinhos)
    _write(crt_path, cert.public_bytes(serialization.Encoding.PEM) + ca_cert.public_bytes(serialization.Encoding.PEM))
    log.info("certificado do servidor gerado para: %s", ", ".join(names))
    return crt_path, key_path, names


async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter):
    try:
        while data := await reader.read(PIPE_CHUNK):
            writer.write(data)
            await writer.drain()
    except (ConnectionError, OSError, ssl.SSLError):
        pass
    finally:
        try:
            writer.close()
        except (ConnectionError, OSError, RuntimeError):
            pass


async def start_proxy(host: str, port: int, target_port: int, certfile: str, keyfile: str) -> asyncio.Server:
    ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    ctx.load_cert_chain(certfile, keyfile)

    async def handle(c_reader: asyncio.StreamReader, c_writer: asyncio.StreamWriter):
        try:
            u_reader, u_writer = await asyncio.open_connection("127.0.0.1", target_port)
        except OSError as exc:
            log.error("proxy TLS: servidor em :%d inacessível (%s)", target_port, exc)
            c_writer.close()
            return
        await asyncio.gather(_pipe(c_reader, u_writer), _pipe(u_reader, c_writer))

    return await asyncio.start_server(handle, host, port, ssl=ctx)
