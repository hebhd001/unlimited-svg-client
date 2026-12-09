# -*- coding: utf-8 -*-
"""Unlimited-SVG 服务端。

分层自下而上，依赖单向，不存在循环引用：

    config    配置常量（唯一参数来源）
    state     进程内共享状态（只允许原地修改）
    svgutil   SVG 通用工具（画布、path、闭合、去复读）
    tiling    切块与缝合
    baking    坐标烘焙
    xmlfix    XML 清洗与修复
    imaging   图像预处理
    jobs      任务生命周期（取消、看门狗）
    llm       模型调用（流式、退化截断）
    pipeline  推理编排（单块 / 切块）
    history   历史任务存储
    frontend  前端组装（源码在 web/ 下的 html+css+js）
    server    HTTP 路由与进程入口

入口：
    python -m unlimited_svg.server
    或兼容入口 web_vllm.py（等价，保留旧启动方式）
"""

# 产品版本（**与 docs/CHANGELOG.md 的"文档版本"是两套编号，互不影响**）。
# 规则见 docs/VERSION.md：主版本=架构/制品形态变更，次版本=能力新增且旧行为不变，
# 修订号=修 bug。1.0.0 是"按格子切 + 逐块推理"这一代的冻结基线；
# 内容感知切分（L1 沟槽 / L2 符号库 / L3 分流）整体落在 2.0.0。
__version__ = "1.0.0"

__all__ = ["server"]
