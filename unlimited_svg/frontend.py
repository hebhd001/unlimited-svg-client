# -*- coding: utf-8 -*-
"""前端单页：源码在 ``web/`` 下，三件套 ``index.html`` + ``app.css`` + ``app.js``。

这里只负责把三件组装成一份**内联**的整页 HTML 吐给浏览器——局域网工具页
多一个请求不值得，117KB 一次就过来了。好处是 ``web/index.html`` 双击也能
直接看（``<link>`` / ``<script src>`` 是相对路径，指向同目录的 css/js），
调样式不用起服务、不用在 Python 字符串里数第 N 行。

读盘只在 import 时做一次（``HTML`` 是模块常量），改完前端要重启 web 进程。
"""

from pathlib import Path

WEB = Path(__file__).resolve().with_name("web")

_CSS_TAG = '<link rel="stylesheet" href="app.css">'
_JS_TAG = '<script src="app.js"></script>'


def _read(name: str) -> str:
    # text 模式：CRLF 一律折成 LF。以前整页是源码里的一个字符串常量，
    # Python 解析时本来就会折，这里保持一致，免得浏览器收到混着的换行。
    return (WEB / name).read_text(encoding="utf-8")


def build() -> str:
    """把 index.html 里的 ``<link>`` / ``<script src>`` 就地换成内联内容。"""
    if not WEB.is_dir():
        raise RuntimeError(f"前端源码目录缺失：{WEB}")
    out = _read("index.html")
    for tag, open_tag, close_tag, name in (
        (_CSS_TAG, "<style>\n", "</style>", "app.css"),
        (_JS_TAG, "<script>\n", "</script>", "app.js"),
    ):
        if tag not in out:
            raise RuntimeError(f"index.html 里找不到 {tag}，前端组装失败")
        out = out.replace(tag, open_tag + _read(name) + close_tag, 1)
    return out


HTML = build()
