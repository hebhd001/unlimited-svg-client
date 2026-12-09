#!/usr/bin/env python3
"""通过 exec_command + base64 分块上传文件。

SFTP 在本环境会静默写进另一个根（写成功但目标路径看不到），
所以改成把 base64 切片塞进 shell 命令，落盘后再自检 md5。

用法: python tools/push.py 本地文件 远端绝对路径
"""
import base64
import hashlib
import os
import sys

import paramiko

HOST = os.environ.get("RS_HOST", "192.168.1.99")
PORT = int(os.environ.get("RS_PORT", "33010"))
USER = os.environ.get("RS_USER", "euler")
PASS = os.environ.get("RS_PASS", "123456")

sys.stdout.reconfigure(encoding="utf-8", errors="replace")


def main():
    local, remote = sys.argv[1], sys.argv[2]
    raw = open(local, "rb").read()
    b64 = base64.b64encode(raw).decode()
    md5 = hashlib.md5(raw).hexdigest()
    size = len(raw)

    c = paramiko.SSHClient()
    c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
    c.connect(HOST, port=PORT, username=USER, password=PASS,
              timeout=20, banner_timeout=40, auth_timeout=40,
              look_for_keys=False, allow_agent=False)

    def sh(cmd):
        _in, out, err = c.exec_command(cmd, timeout=120)
        rc = out.channel.recv_exit_status()
        return rc, out.read().decode("utf-8", "replace"), err.read().decode("utf-8", "replace")

    tmp = "/tmp/_push_%d.b64" % os.getpid()
    sh("rm -f " + tmp)
    step = 16000
    n = (len(b64) + step - 1) // step
    for i in range(n):
        part = b64[i * step:(i + 1) * step]
        rc, _o, e = sh("printf %%s '%s' >> '%s'" % (part, tmp))
        if rc:
            print("chunk %d failed: %s" % (i, e))
            return 1
        sys.stdout.write("\r  上传 %d/%d" % (i + 1, n))
        sys.stdout.flush()
    print()

    rc, o, e = sh("base64 -d %s > %s && md5sum %s && stat -c %%s %s"
                  % (tmp, remote, remote, remote))
    print(o.strip() or e.strip())
    sh("rm -f " + tmp)
    c.close()
    ok = md5 in o
    print("MD5 校验:", "一致" if ok else "不一致（本地 %s）" % md5)
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
