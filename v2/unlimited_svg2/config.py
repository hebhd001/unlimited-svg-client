# -*- coding: utf-8 -*-
"""2.0.0 的配置：只放"与 1.0.0 不同"的项，其余一律沿用 unlimited_svg.config。

两条硬规矩：
  1. 端口默认 9030 —— 1.0.0 的 9040 保持在线，两个版本可以同一张图对着跑。
  2. 所有开关都能用环境变量关掉，关掉即退回 1.0.0 行为（灰度与回滚都靠这个）。
"""
import os

# 端口。1.0.0 = 9040，2.0.0 = 9030，可以同时起。
PORT = int(os.environ.get("PORT", "9030"))

# 内容感知切点（L1）。0 = 完全走 1.0.0 的 quiet_cuts。
SEG_ON = os.environ.get("SEG", "1").strip().lower() not in ("0", "false", "no", "off")

# 切点搜索窗口（相对格宽）。1.0.0 固定 ±3%，2.0.0 默认 ±18%：
# 窗口小了绕不开符号，窗口大了块宽会花；±18% + 位移惩罚是实测的平衡点。
SEG_WIN = float(os.environ.get("SEG_WIN", "0.18"))

# 符号实例检测（L2 第一步）：只检测 + 记日志，不改输出。
SYM_ON = os.environ.get("SYM", "1").strip().lower() not in ("0", "false", "no", "off")

# 符号检测的相似度阈值。>=HI 视为同款；HI~LO 只作为"参考提示"记日志。
SYM_HI = float(os.environ.get("SYM_HI", "0.90"))
SYM_LO = float(os.environ.get("SYM_LO", "0.70"))

# 单张图最多采样多少个候选 patch 做自匹配（越小越快）
SYM_MAX_SAMPLES = int(os.environ.get("SYM_MAX_SAMPLES", "24"))

# 生成分流（L3）。1 = 已识别符号贴库 SVG、残图送模型。
# 2.0.0 第一步先只做"识别 + 日志"，真正贴库等符号库有内容了再打开。
SHUNT_ON = os.environ.get("SHUNT", "0").strip().lower() in ("1", "true", "yes", "on")

# 符号库（跨图）目录。留空 = 只做图内复用，不落盘。
LIB_DIR = os.environ.get("SYM_LIB", "")
