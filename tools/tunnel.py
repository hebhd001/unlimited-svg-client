#!/usr/bin/env python3
"""SSH 本地端口转发：127.0.0.1:8080 → 服务器 127.0.0.1:8000

服务器只暴露了 SSH 端口 33009，8000 没有对外转发。
用 SSH 隧道就不用改任何防火墙/端口映射，本机浏览器直接访问 127.0.0.1:8080。

用法: python tools/tunnel.py [本地端口] [远程端口]
"""

import os
import select
import socket
import sys
import threading
import time
import webbrowser

import paramiko

HOST = "192.168.1.99"
PORT = 33009
USER = "euler"
PASS = "123456"

LOCAL_PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
REMOTE_PORT = int(sys.argv[2]) if len(sys.argv) > 2 else 8000
DEST = ("127.0.0.1", REMOTE_PORT)


def pipe(a, b):
    """双向搬数据，任一端关闭就收尾。"""
    try:
        while True:
            r, _, _ = select.select([a, b], [], [], 300)
            if not r:
                continue
            if a in r:
                d = a.recv(65536)
                if not d:
                    break
                b.sendall(d)
            if b in r:
                d = b.recv(65536)
                if not d:
                    break
                a.sendall(d)
    except Exception:
        pass
    finally:
        for x in (a, b):
            try:
                x.close()
            except Exception:
                pass


def main():
    while True:
        try:
            t = paramiko.Transport((HOST, PORT))
            t.connect(username=USER, password=PASS)
            t.set_keepalive(30)
            print(f"[tunnel] SSH 已连 {HOST}:{PORT}", flush=True)
            break
        except Exception as e:
            print(f"[tunnel] 连接失败: {e}，5 秒后重试", flush=True)
            time.sleep(5)

    srv = socket.socket()
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(("127.0.0.1", LOCAL_PORT))
    srv.listen(32)
    print(f"[tunnel] http://127.0.0.1:{LOCAL_PORT}  →  远程 127.0.0.1:{REMOTE_PORT}", flush=True)
    print("[tunnel] 保持此窗口不要关，Ctrl+C 结束", flush=True)

    if os.environ.get("OPEN_BROWSER", "1") == "1":
        threading.Timer(1.2, lambda: webbrowser.open(
            f"http://127.0.0.1:{LOCAL_PORT}")).start()

    while True:
        try:
            sock, addr = srv.accept()
        except KeyboardInterrupt:
            break
        try:
            chan = t.open_channel("direct-tcpip", DEST, sock.getpeername())
        except Exception as e:
            print(f"[tunnel] 开通道失败: {e}", flush=True)
            sock.close()
            continue
        threading.Thread(target=pipe, args=(sock, chan), daemon=True).start()


if __name__ == "__main__":
    main()
