#!/usr/bin/env python3
"""远程操作辅助脚本（paramiko）：执行命令 / 上传 / 下载。

用法:
  python tools/rssh.py run "nvidia-smi"
  python tools/rssh.py sudo "dnf install -y git"
  python tools/rssh.py put local.bin /root/x/local.bin
  python tools/rssh.py putdir ./local_dir /root/x/
  python tools/rssh.py get /root/x/a.svg ./a.svg
凭据来自环境变量 RS_HOST / RS_PORT / RS_USER / RS_PASS，默认见下。
"""
import os
import sys
import stat
import time

import paramiko

HOST = os.environ.get("RS_HOST", "192.168.1.99")
PORT = int(os.environ.get("RS_PORT", "33009"))
USER = os.environ.get("RS_USER", "euler")
PASS = os.environ.get("RS_PASS", "123456")

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
sys.stderr.reconfigure(encoding="utf-8", errors="replace")


def connect():
    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, port=PORT, username=USER, password=PASS,
              timeout=20, banner_timeout=40, auth_timeout=40,
              look_for_keys=False, allow_agent=False)
    return c


def run(client, cmd, sudo=False, timeout=1800, quiet=False):
    if sudo:
        cmd = "sudo -S -p '' bash -lc " + shq(cmd)
    chan = client.get_transport().open_session()
    chan.settimeout(timeout)
    chan.exec_command(cmd)
    if sudo:
        chan.send(PASS + "\n")
    out, err = [], []
    while True:
        if chan.recv_ready():
            data = chan.recv(65536).decode("utf-8", "replace")
            out.append(data)
            if not quiet:
                sys.stdout.write(data); sys.stdout.flush()
        if chan.recv_stderr_ready():
            data = chan.recv_stderr(65536).decode("utf-8", "replace")
            err.append(data)
            if not quiet:
                sys.stderr.write(data); sys.stderr.flush()
        if chan.exit_status_ready() and not chan.recv_ready() and not chan.recv_stderr_ready():
            break
        time.sleep(0.02)
    code = chan.recv_exit_status()
    chan.close()
    return code, "".join(out), "".join(err)


def shq(s):
    return "'" + s.replace("'", "'\\''") + "'"


def put(client, local, remote, mkdir=True):
    """分块上传，带进度。不用 sftp.put，避免服务端对 putfo 的兼容问题。"""
    sftp = client.open_sftp()
    if mkdir:
        d = os.path.dirname(remote)
        try:
            sftp.stat(d)
        except IOError:
            sftp.close()
            run(client, f"mkdir -p {shq(d)}", quiet=True)
            sftp = client.open_sftp()
    size = os.path.getsize(local)
    t0 = time.time()
    last = [0.0]
    done = 0
    with open(local, "rb") as src, sftp.open(remote, "wb") as dst:
        dst.set_pipelined(True)
        while True:
            chunk = src.read(4 * 1024 * 1024)
            if not chunk:
                break
            dst.write(chunk)
            done += len(chunk)
            now = time.time()
            if now - last[0] > 1.0 or done == size:
                last[0] = now
                sp = done / max(now - t0, 1e-6) / 1024 / 1024
                pct = done / size * 100 if size else 100
                sys.stdout.write(f"\r    {os.path.basename(local)}: {done/1024/1024:.0f}/{size/1024/1024:.0f} MB "
                                 f"({pct:.0f}%) {sp:.1f} MB/s   ")
                sys.stdout.flush()
    sftp.close()
    print()
    return size


def putdir(client, local_dir, remote_dir):
    total = 0
    for root, _dirs, files in os.walk(local_dir):
        rel = os.path.relpath(root, local_dir)
        target = remote_dir if rel == "." else f"{remote_dir}/{rel}".replace("\\", "/")
        run(client, f"mkdir -p {shq(target)}", quiet=True)
        for f in files:
            lf = os.path.join(root, f)
            total += put(client, lf, f"{target}/{f}", mkdir=False)
    return total


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    mode = sys.argv[1]
    c = connect()
    try:
        if mode == "run":
            code, _, _ = run(c, sys.argv[2])
        elif mode == "sudo":
            code, _, _ = run(c, sys.argv[2], sudo=True)
        elif mode == "put":
            put(c, sys.argv[2], sys.argv[3]); code = 0
        elif mode == "putdir":
            putdir(c, sys.argv[2], sys.argv[3]); code = 0
        elif mode == "get":
            sftp = c.open_sftp(); sftp.get(sys.argv[2], sys.argv[3]); sftp.close(); code = 0
        else:
            print(__doc__); return 1
    finally:
        c.close()
    return code


if __name__ == "__main__":
    sys.exit(main())
