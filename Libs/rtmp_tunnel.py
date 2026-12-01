"""Local RTMP tunnel: ffmpeg pushes plain RTMP to 127.0.0.1, we CONNECT through the account's HTTP proxy.

Fail-closed: there is deliberately no code path that connects to the target host directly.
Never log or raise anything containing the proxy URL or password (BUG-001).
"""
import base64
import socket
import ssl
import threading
from urllib.parse import unquote, urlsplit


def push_target(output_url):
    """-> (local_path_and_query, tcurl, host, port, tls); app split mirrors ffmpeg rtmpproto.c."""
    parts = urlsplit(output_url)
    tls = parts.scheme == 'rtmps'
    host = parts.hostname
    port = parts.port or (443 if tls else 1935)
    path = parts.path + ('?' + parts.query if parts.query else '')
    # ffmpeg splits on the path including the query string; do the same.
    rest = path[1:]
    slash = rest.find('/')
    if slash < 0:
        app = ''
    else:
        after = rest[slash + 1:]
        next_slash = after.find('/')
        colon = after.find(':')
        if next_slash < 0 or (0 <= colon < next_slash):
            app = rest[:slash]
        else:
            app = rest[:slash + 1 + next_slash]
    # ffmpeg always puts the port in tcUrl (ff_url_join), so the server sees the same string.
    shown = f'[{host}]' if ':' in host else host
    return path, f'{parts.scheme}://{shown}:{port}/{app}', host, port, tls


def open_upstream(proxy_url, host, port, tls, timeout=15):
    proxy = urlsplit(proxy_url)
    sock = socket.create_connection((proxy.hostname, proxy.port), timeout=timeout)
    try:
        lines = [f'CONNECT {host}:{port} HTTP/1.1', f'Host: {host}:{port}']
        if proxy.username:
            cred = f'{unquote(proxy.username)}:{unquote(proxy.password or "")}'
            lines.append('Proxy-Authorization: Basic ' + base64.b64encode(cred.encode()).decode())
        sock.sendall(('\r\n'.join(lines) + '\r\n\r\n').encode())
        buf = b''
        while b'\r\n\r\n' not in buf:
            if len(buf) > 8192:
                raise OSError('proxy response too large')
            chunk = sock.recv(1024)
            if not chunk:
                raise OSError('proxy closed connection')
            buf += chunk
        status = buf.split(b'\r\n', 1)[0].split()
        code = status[1].decode('ascii', 'replace') if len(status) > 1 else '?'
        if code != '200':
            raise OSError(f'proxy CONNECT status {code}')
        # A silently dead NAS/proxy must end the push instead of hanging forever.
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        if hasattr(socket, 'SIO_KEEPALIVE_VALS'):
            sock.ioctl(socket.SIO_KEEPALIVE_VALS, (1, 10000, 3000))
        if tls:
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
        sock.settimeout(None)
        return sock
    except BaseException:
        sock.close()
        raise


def _close(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass
    try:
        sock.close()
    except OSError:
        pass


def _pump(src, dst):
    # shortcut: for rtmps the two pump threads use one SSLSocket concurrently (recv/sendall);
    # fine while TikTok push URLs are rtmp, switch to a single-thread selector loop if rtmps is used.
    # shortcut: no half-close, EOF on either side closes both; fine for one-way RTMP push.
    try:
        while True:
            data = src.recv(65536)
            if not data:
                break
            dst.sendall(data)
    except (OSError, ValueError):
        pass
    finally:
        _close(src)
        _close(dst)


class Tunnel:
    def __init__(self, proxy_url, output_url, log):
        self._proxy_url = proxy_url
        self._log = log
        path, self.tcurl, self._host, self._port, self._tls = push_target(output_url)
        self._lock = threading.Lock()
        self._conns = []
        self._closed = False
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._listener.bind(('127.0.0.1', 0))
        self._listener.listen(1)
        self.local_url = f'rtmp://127.0.0.1:{self._listener.getsockname()[1]}{path}'
        threading.Thread(target=self._accept_once, daemon=True).start()

    def _accept_once(self):
        # One ffmpeg push = one TCP connection: serve exactly one client, then stop listening so
        # no other local process can ride the account's proxy credentials.
        try:
            client, _ = self._listener.accept()
        except OSError:
            return
        _close(self._listener)
        self._serve(client)

    def _serve(self, client):
        with self._lock:
            if self._closed:
                _close(client)
                return
            self._conns.append(client)
        try:
            upstream = open_upstream(self._proxy_url, self._host, self._port, self._tls)
        except Exception as exc:
            self._log.write(f'[tunnel] upstream failed: {type(exc).__name__}\n')
            self._log.flush()
            _close(client)
            return
        with self._lock:
            if self._closed:
                _close(upstream)
                _close(client)
                return
            self._conns.append(upstream)
        threading.Thread(target=_pump, args=(upstream, client), daemon=True).start()
        _pump(client, upstream)

    def close(self):
        with self._lock:
            self._closed = True
            conns, self._conns = self._conns, []
        _close(self._listener)
        for sock in conns:
            _close(sock)
