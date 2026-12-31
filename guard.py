"""A tiny local proxy that refuses private and internal addresses.

yt-dlp, gallery-dl and FFmpeg all go through it, so redirects and media
links are checked too, not only the link the visitor pasted.
"""
import ipaddress, select, socket, threading
from socketserver import BaseRequestHandler, ThreadingTCPServer
from urllib.parse import urlsplit


def public_address(host, port):
    """Return one public address for the host. Every address it resolves to must be public.
    IPv4 is preferred, because the server may have no IPv6 route."""
    found = []
    for info in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM):
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if ip.version == 6 and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if not ip.is_global or ip.is_multicast:
            raise PermissionError("private address")
        found.append(ip)
    if not found:
        raise OSError("no address")
    ipv4 = [ip for ip in found if ip.version == 4]
    return str((ipv4 or found)[0])


def check_url(url):
    p = urlsplit(url)
    if p.scheme not in ("http", "https") or not p.hostname or p.username:
        return False
    try:
        public_address(p.hostname, p.port or 443)
        return True
    except (OSError, ValueError):
        return False


class Handler(BaseRequestHandler):
    def handle(self):
        client = self.request
        client.settimeout(60)
        try:
            data = b""
            while b"\r\n\r\n" not in data:
                chunk = client.recv(4096)
                if not chunk or len(data) > 65536:
                    return
                data += chunk
            head, rest = data.split(b"\r\n\r\n", 1)
            lines = head.split(b"\r\n")
            method, target, version = lines[0].decode("latin1").split(" ", 2)
            if method == "CONNECT":
                p = urlsplit("//" + target)
                port = p.port or 443
            else:
                p = urlsplit(target)
                port = p.port or 80
            if port not in (80, 443, 8080, 8443):
                raise PermissionError("port")
            upstream = socket.create_connection((public_address(p.hostname, port), port), 30)
        except Exception:
            try:
                client.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
            except OSError:
                pass
            return
        with upstream:
            if method == "CONNECT":
                client.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
                if rest:
                    upstream.sendall(rest)
            else:
                path = (p.path or "/") + ("?" + p.query if p.query else "")
                keep = [l for l in lines[1:] if not l.lower().startswith((b"connection:", b"proxy-"))]
                upstream.sendall(b"\r\n".join(
                    [f"{method} {path} {version}".encode("latin1")] + keep +
                    [b"Connection: close"]) + b"\r\n\r\n" + rest)
            self.pipe(client, upstream)

    @staticmethod
    def pipe(a, b):
        other = {a: b, b: a}
        try:
            while True:
                ready = select.select([a, b], [], [], 120)[0]
                if not ready:
                    return
                for s in ready:
                    chunk = s.recv(65536)
                    if not chunk:
                        return
                    other[s].sendall(chunk)
        except OSError:
            return


class Server(ThreadingTCPServer):
    daemon_threads = True


def start():
    server = Server(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{server.server_address[1]}"
