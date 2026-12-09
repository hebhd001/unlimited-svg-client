# -*- coding: utf-8 -*-
"""配置：全部环境变量与运行期常量。

这是唯一的参数来源。其它模块一律从这里 import，不要各自去读 os.environ——
否则线上调参会出现"改了一处、另一处没变"的情况。
"""
import os

from PIL import Image

# 甲方会传 50000×30000 这种巨图（约 15 亿像素）。PIL 默认超过 1.79 亿像素就抛
# DecompressionBombError，这里解除限制；真正的内存控制放在 to_data_url 里
# （JPEG 用 draft 让解码器直接降采样，PNG 解码后立刻 reduce）。
Image.MAX_IMAGE_PIXELS = None

VLLM = os.environ.get("VLLM_URL", "http://127.0.0.1:10000")

MODEL = os.environ.get("VLLM_MODEL", "Unlimited-SVG")

PORT = int(os.environ.get("PORT", "9040"))

# 送模型前的画布边长。0 = 自适应（见 pick_size）：
#   内容长边 ≤1024 的图用 1024（本就没那么多信息，扩到 2048 只是徒增 token）；
#   超过 1024 的用 2048（2048 那一次重采样相当于降噪，能把模型的"话痨"压住）。
#   实测：0.png / plane.png 在 1024 下都烧满 30700 token 被截断，2048 下 4~7 千就画完。
SIZE = int(os.environ.get("IMG_SIZE", "0"))

# 切块时每块的原生像素边长。模型视口固定 1024，这里取 1024 即 1:1。
# 「放大一倍」不靠改这里实现，而是走 UP 默认 2（先放大 2× 再切，见 run_tiled）。
TILE_NATIVE = int(os.environ.get("TILE_NATIVE", "1024"))

# 默认放大倍率。2 = 整图先插值放大 2×，切块时每块正好吃原图 512px、模型视口 1:1
# 看到放大后的清晰内容，合并画布也是 2 倍（SVG 是矢量，坐标精度跟着涨）。
# 实测 2358×2250（=1179×1125 放大 2 倍后的等价路径）：20 块 17.8s / 12699 token，
# 对比 1024 档 4 块 11.4s / 7882 token —— 慢 56% 换 2× 放大，质量优先。
# 超大图（>UPSCALE_MAX_PX）自动回退成「逐块放大」，不会 OOM；设 1 回到原始行为。
DEFAULT_UP = int(os.environ.get("DEFAULT_UP", "2"))

# 块尺寸档位（每块吃多少原生像素）。界面下拉就是这四档，坏块降档也按这个阶梯走：
# 1024 → 768 → 512 → 256。小于 256 对模型没有增益（块变小、缝变多，字也不会更清）。
CELL_TIERS = (1024, 768, 512, 256)

# 模型"乱喷"（退化复读 / 坐标画飞 / 空转 / 卡死 / 撞输出预算）时的重试温度。
#
# 处置顺序（用户定的，也是实测出来的）：① 先把温度压到 0.1，同一块原样重跑一遍；
# ② 仍不行才降块档（1024→768→512→256）。
#
# 为什么不升温：旧代码撞上限后 `max(0.3, temp)` 升温重试，实测平均要多烧 30~60 秒
# 才认输，产出的还是同一类残稿——升温带来的自由度对这种"结构性走偏"没用，反而
# 让几何更飘。也不保持 temp=0 重试：0 是全确定性的，同一个输入必然得到同一串垃圾，
# 重跑等于白烧一分钟。0.1 是唯一有意义的取值：采样已经不同（能跳出那条退化轨迹），
# 但随机性小到几何几乎不偏——导数/坐标类任务对 0.1 的容忍度和 0 基本一样。
# 用户设的 temp 本来就在 0~0.8 之间且只在失败时用到这里，所以不影响正常出图的手感。
RETRY_TEMP = float(os.environ.get("RETRY_TEMP", "0.1"))

# 大图细节多，模型容易陷进"无限吐坐标"的循环；换小分辨率再试一次往往能收住。
RETRY_SIZE = int(os.environ.get("RETRY_SIZE", "1024"))

# 切块时每块四周多带的上下文比例（占块边长的百分比）
TILE_OV = float(os.environ.get("TILE_OVERLAP", "0.02"))

# 单张图并行推理的块数。默认 1：并发是拿显存换速度，每多一路就多一份 KV 和
# 一条 cudagraph，24G 的卡能扛 4 路，小卡直接 OOM。要并发就和 vLLM 的
# --max-num-seqs 一起抬（两边必须相等，发多了只会排队、还会撞上首字超时）。
TILE_WORKERS = max(1, int(os.environ.get("TILE_WORKERS", "1")))

# 合并后是否做接缝缝合（把缝两侧断开的线接上）：1 开，0 关
STITCH = os.environ.get("STITCH", "1") != "0"

# 先放大再切块时，放大的整图不超过这个像素数（60MP≈180MB RGB），超了退回逐块放大
UPSCALE_MAX_PX = int(os.environ.get("UPSCALE_MAX_PX", "60000000"))

MAX_UPLOAD = int(os.environ.get("MAX_UPLOAD_MB", "600")) * 1024 * 1024

# 保边去噪（bilateral）只对小图做：
#   实测对小图有明显收益（test2.jpg 的标签识别 4/6 → 5/6），
#   但对大图既慢又没意义——重采样到 2048 时像素级噪声本来就被平均掉了。
try:
    import cv2
    import numpy as np
    _HAS_CV = True
except Exception:                                  # 没装 opencv 就静默跳过
    _HAS_CV = False

DN_MAX_PX = int(os.environ.get("DENOISE_MAX_PX", "16000000"))

# NL-Means 是 O(像素 × 搜索窗) 的算法，1MP 大约 1 秒，16MP 要十几秒，
# 送进模型前反正要压到 2048，所以超限就退回 bilateral。
DN_NLM_MAX_PX = int(os.environ.get("DENOISE_NLM_MAX_PX", "8000000"))

# 单张图最多切多少块（再多就是几千次推理，显存/时间都不划算）
MAX_TILES = int(os.environ.get("MAX_TILES", "600"))

BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # 包内 → 项目根

# 上下文长度：**必须与 vLLM 的 --max-model-len 逐字一致**（run_vllm.sh 的 MAX_LEN）。
# 单块用不到模型 32768 的天花板：图像约 1.3k token + 输出实测 2~6k，16384 已有 2 倍余量。
# 上下文砍半后 KV 需求也砍半，配合 --kv-cache-memory-bytes 钉死池子，显存从 20G 降到 9G。
CTX_LEN = int(os.environ.get("CTX_LEN", "16384"))

# 输出上限 = 上下文 − 图片 token（SIZE=2048 → 2048 个视觉 token）− 提示词余量。
# 以前写死 30700（32768 减去 2068），一旦把 --max-model-len 调小，vLLM 会直接
# 400 报 "max_tokens cannot be greater than max_model_len"，整张图全块失败 ——
# 所以改成跟着 CTX_LEN 走，两边永远不会再对不上。
MAXTOK = int(os.environ.get("MAX_TOKENS", str(max(4096, CTX_LEN - 2068))))

RP = float(os.environ.get("REP_PENALTY", "1"))     # repetition_penalty，1=不惩罚

# 看门狗的判据：不看"跑了多久"，看"还有没有在吐字"。
# 以前按总时长掐（1x1 40 秒 / 分块 60 秒），可密集图正常也要 100~260 秒：
# 每次都被误杀、降级成 1/4 像素的小块，模型只能靠臆造细节补，看着越来越差。
TILE_PRE = float(os.environ.get("TILE_PRE", "90"))       # 首字前宽限，0=不限

# ↑ 必须留足：分块模式下 4 路并发，3x3 的第 5~9 块要在 vLLM 队列里排队，
#   排到之前一个字都不会吐。按单块 15 秒算，排队最坏要等 45 秒左右。
TILE_STALL = float(os.environ.get("TILE_STALL", "20"))   # 出字后多久没有新 token 算卡死，0=不限

TILE_HARD = float(os.environ.get("TILE_HARD", "900"))    # 单块总时长硬上限（防无限占卡），0=不限

# ---- 流中"立刻看出有病"的判据 ----
# 原则：既是流式，坏输出在头一两秒就有形状了。等到吐满预算或超时才认输，
# 白烧的就是几十秒到几分钟（历史上 1x1 跑到 45000 字符才降级，20 次）。
#
# 退化复读：' 0 0 0 0...' 这种一命中就掐断，别等它把 30700 token 喷完。
# 从 1200 字符开始查、每 400 字符查一次——80 次重复只需要 160 个字符，
# 3000/1200 那组阈值要等到第 3000 字符才第一次筛查，白等两三秒。
LOOP_CHECK_FROM = int(os.environ.get("LOOP_CHECK_FROM", "1200"))   # 累计多少字符后开始查

LOOP_CHECK_EVERY = int(os.environ.get("LOOP_CHECK_EVERY", "400"))  # 每多这么多字符查一次

LOOP_WINDOW = 6000                                                 # 只看末尾这么多字符

# 坐标越界：末尾窗口里的最大坐标超过画布 WILD_K 倍，说明它已经在画布外面画了
# （image210 那类"零件被 translate 到画布外"就是这个形状）。只扫坐标类属性，
# 正文里的图号/尺寸标注（"12000"）不参与判断，否则带尺寸的图会全被误杀。
WILD_K = float(os.environ.get("WILD_K", "3.0"))

WILD_WINDOW = 4000

# 空转判定：末尾窗口里翻来覆去就那几个元素（"画了等于没画"）。
#
# 这是比"短 token 重复 80 次"更宽、也更贴近事实的判据：退化时模型喷的往往是
# 一个完整的 <path d="..."/> 或 <use> 元素，元素之间夹着别的属性，短 token 的
# 循环正则抓不到。翻了 24 份原始流（12-07 那批，其中 5 份是跑到 8~9 万字符才
# 认输的），短 token 判据一次没响，这条在 2~12 秒就全部命中。
#
# 阈值取 uniq<=3 是保守的：同一位置上"完全相同的元素"画多少遍，对图纸都没有
# 增量信息，除非模型就是错的。正常图一个 4000 字符窗口有 25~60 个不同元素。
DUP_WINDOW = int(os.environ.get("DUP_WINDOW", "4000"))   # 看末尾多少字符
DUP_EVERY = int(os.environ.get("DUP_EVERY", "2000"))     # 每多这么多字符查一次
DUP_TOTAL_MIN = int(os.environ.get("DUP_TOTAL_MIN", "16"))  # 窗口内至少这么多个元素才判
DUP_UNIQ_MAX = int(os.environ.get("DUP_UNIQ_MAX", "3"))     # 唯一元素不超过这么多 = 空转

# 重复多少次就截止：末尾窗口里**同一个元素**画到这么多次，直接掐，不用再等连击。
#
# 实测（4000 字符窗口，`_stage/raw` 里 24 份原始流）：
#   正常图里最"粘"的元素 1~21 次 —— 齿轮齿、螺栓阵列靠 translate 区分，算不同元素；
#   跑到 8~9 万字符才认输的坏输出 99~121 次。
# 40 落在两者之间的空档里，两边都留了 2 倍余量。0 = 关掉这条（只靠 DUP_RUN 连击）。
DUP_MAX_REPEAT = int(os.environ.get("DUP_MAX_REPEAT", "40"))

# 连续几个窗口都空转才掐。有人会抽风两个窗口后自己爬回来（实测 OK_141640
# 在 20000~22000 字符处连喷 122 个相同 path，之后又正常画了 4 万字符），
# 一命中就杀就误伤了；4 个窗口对应约 8000 字符、9 秒的观察期。
DUP_RUN = int(os.environ.get("DUP_RUN", "4"))

# ---- 屏上有没有东西：字符在涨，可"落在画布内的图元"一个不增 ----
# 这是 wild 的补位。wild 只看坐标属性的**字面数值**是否超过画布 3 倍，三种常见发病
# 它一次都不会响：
#   1) transform 把整组内容推出画布（数值全合法）；
#   2) 分块时这一格把内容画到隔壁格（0..1024 全合法，但被 clip 裁光）；
#   3) 相对坐标一路累加漂移（每一步都是小数字）。
# 这三种在屏幕上的样子就是「一直在吐字，那一格始终空白」——用户报的正是这个现象。
#
# 阈值依据：回放 20 份正常成品（每 1000 字符取一版，"字符涨 3000 而可见顶点不增"）
# 命中 2 次 —— 1 次是真复读（dup 也能抓）、1 次是长 path 的 d 没写完导致解析不到顶点
# （_busy_writing 豁免掉）。所以取**连续 2 窗**才掐，实测误报为 0，
# 代价只是多观察约 6000 字符（≈7 秒）。0 = 关掉这条。
VIS_FROM = int(os.environ.get("VIS_FROM", "4000"))     # 累计多少字符后才开始判
VIS_EVERY = int(os.environ.get("VIS_EVERY", "2000"))   # 每多这么多字符判一次
VIS_RUN = int(os.environ.get("VIS_RUN", "2"))          # 连续几窗零增量才掐

# 单块（1x1 整图）的输出预算：整图不切是最容易退化的，一张细节多的线稿必然
# 一路喷到 MAX_TOKENS 才被 finish=length 收尾——实测 636x903 喷了 75168 字符、
# 烧掉 410 秒，产出的还是半截。既然撞上限之后反正要改切 2x2，那就在喷到
# 预算时立刻掐断，省掉这段纯浪费的时间。
#
# 45000 定得太宽：1024 视口实测出字约 880 字符/秒，喷到 45000 就是 51 秒白烧
# （图更密、或和别的任务抢卡时只有 530 字符/秒，要 85 秒 —— image11 就是这么
# 卡掉的：85 秒白跑 1x1，再花 227 秒做 2x2）。
#
# 30000 还是宽了。查了线上全部 1x1 成功案例（history 里 37 条，带原图与字符数）：
# 最大 20096 字符、中位约一万，也就是说 20000 以上的余量没有一张正常整图用得上。
# 定 21000：白跑从 34 秒压到 24 秒，而 p95 的成功整图仍在这条线内。
# 想退回旧行为设 SINGLE_CAP=30000。
SINGLE_CAP = int(os.environ.get("SINGLE_CAP", "21000"))

# 分块时单块的预算：以前是 0（不限）——一块发病就只能等 finish=length，也就是
# 把 30700 token（约 8 万字符、90 秒以上）全喷完才肯认输，然后再对半重切一遍。
# 这是分块阶段最大的一笔白烧。27600 字符 ≈ 31 秒，到了还没收尾就按"这块装不下"
# 处理，交给现有的对半重切逻辑——和 length 的处置完全一样，只是早 60 秒。
TILE_CAP = int(os.environ.get("TILE_CAP", "27600"))

# 调试用：把模型未经修复的原始输出落盘到 logs/raw/，用来区分"模型画歪"和"修复改坏"
DUMP_RAW = os.environ.get("DUMP_RAW", "0").strip().lower() in ("1", "true", "yes", "on")

# 流式 / 非流式开关。非流式只为对比和回滚保留：它拿不到 token 级活动，
# 看门狗只能按总时长盲掐，所以 VLLM_STREAM=0 时 stall/pre 自动失效，只剩 TILE_HARD 兜底。
STREAM = os.environ.get("VLLM_STREAM", "1").strip().lower() not in ("0", "false", "no", "off")

# "边画边看"的推送节奏。模型实测约 680 字符/秒（每 token 3~4ms），
# 所以观感的上限不在模型，而在这两个数字和前端的轮询间隔：
#   0.15 秒一版 + 前端 170ms 取一次 ≈ 6.7fps，一帧大约就是一两个元素；
#   再快就是白烧 CPU——_partial_svg 每版都要把整稿重解析一遍（40KB 约 6ms）。
LIVE_SNAP_EVERY = float(os.environ.get("LIVE_SNAP_EVERY", "0.15"))
LIVE_SNAP_MIN = int(os.environ.get("LIVE_SNAP_MIN", "80"))

