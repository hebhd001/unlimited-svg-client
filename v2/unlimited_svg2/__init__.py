# -*- coding: utf-8 -*-
"""2.0.0：先认内容再决定怎么切，而不是先铺方格。

与 1.0.0 的关系：
    1.0.0 是**冻结基线**（端口 9040），代码在 unlimited_svg/，不再改动。
    2.0.0 复用它的底层（图像、SVG 修复、烘焙、推理、历史），
    只重写"切在哪"与"画什么"两层，跑在 9030。

分层：
    unlimited_svg/        1.0.0 底层与整条推理链路（只读复用）
    unlimited_svg2/seg    内容感知切点（L1）
    unlimited_svg2/symbols 符号实例检测与跨图符号库（L2）
    unlimited_svg2/bridge 把 2.0.0 的切点接进 1.0.0 的链路（运行时替换，不改源码）
    unlimited_svg2/server 9030 的 HTTP 层
"""

__version__ = "2.0.0-dev"

__all__ = ["seg", "symbols", "bridge", "server"]
