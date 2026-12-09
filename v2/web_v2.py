#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Unlimited-SVG 2.0.0 启动入口（端口 9030）。

目录布局有两种，脚本都要认：
    生产:  /opt/unlimited-svg-v2/{unlimited_svg/, unlimited_svg2/, web_v2.py}
    本地:  <项目根>/v2/{../../unlimited_svg, unlimited_svg2/, web_v2.py}

所以把"自己所在目录"和"它的上一级 / 上两级"都放进 sys.path，
哪个目录下有 unlimited_svg 就用哪个。
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
for p in (HERE, os.path.dirname(HERE), os.path.dirname(os.path.dirname(HERE))):
    if p and p not in sys.path:
        sys.path.insert(0, p)

from unlimited_svg2.server import main

if __name__ == "__main__":
    main()
