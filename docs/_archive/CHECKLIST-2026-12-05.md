# baidu/Unlimited-SVG 部署准备清单

> **已归档（2026-12-05 定稿，被 v1.0.0 手册取代）**
> 本文件是原始部署清单。部署部分见手册第 4 章，处理链路定版见第 6 章。
> 原文保留，作为早期实测数据与崩溃证据的出处（部分参数后续有调整，以
> [`../Unlimited-SVG-部署与运行管理手册-v1.0.0.md`](../Unlimited-SVG-部署与运行管理手册-v1.0.0.md) 为准）。

> 目标机：RTX 5090 **Laptop**（24GB GDDR7 / sm_120 Blackwell）
> 依据：GitHub `baidu/Unlimited-SVG` README（2026-12-01 版）+ HuggingFace/ModelScope 权重元信息
> 结论先说：**这张卡完全跑得动，但官方给的 `torch==2.6.0` 装法在 5090 上一定失败**，这是唯一必须改的地方。

---

## 0. 一句话结论

| 问题 | 结论 |
| --- | --- |
| 24GB 显存够吗 | 够。BF16 权重 6.2GB，32k 上下文 KV 只约 2GB |
| 能本地部署吗 | 能，官方定位就是"紧凑可本地部署模型" |
| 最大风险 | **PyTorch 版本**（sm_120 需要 CUDA 12.8+ 的轮子），不是显存 |
| 推荐路线 | vLLM（生成快）为主，Transformers 为对照/兜底 |
| 系统 | x86-64 **Linux**，Windows 只能走 WSL2 或双系统 |

---

## 1. 硬件核对（先跑一遍再动手）

| 项目 | 要求 | 说明 |
| --- | --- | --- |
| GPU | RTX 5090 Laptop，24GB | `nvidia-smi` 确认显存是 24463MiB 左右 |
| 计算能力 | sm_120 | 决定 CUDA/PyTorch 最低版本，**这是全流程的卡点** |
| 系统内存 | **≥32GB**（16GB 会很难受） | 官方脚本在权重没有 safetensors metadata 时，会把 6.7GB 权重整体读进 CPU 内存再加载 |
| 磁盘 | **≥60GB 空闲 NVMe** | 权重 6.2GB + 两套 venv 各 4~5GB + HF 缓存 |
| 电源/散热 | 必须插电 + 性能模式 | 175W 满血才不掉频；30k token 连续生成会长时间满载 |
| 网络 | 能访问 HuggingFace 或 ModelScope | 国内直连 HF 基本不通，见第 5 节 |

---

## 2. 系统与驱动

- **x86-64 Linux**（Ubuntu 22.04 / 24.04 最稳）。官方明确只支持 Linux，**没有 Windows 原生路径**。
- 如果这台笔记本只能用 Windows：装 WSL2 + Ubuntu 24.04，Windows 侧装 NVIDIA 驱动即可透传 CUDA；但 vLLM 在 WSL2 下多一层坑（cudnn 路径、共享内存），不建议作为首选。
- NVIDIA 驱动 **≥ 570**（建议 580+），`nvidia-smi` 右上角显示的 CUDA Version 必须 **≥12.8**。

```bash
nvidia-smi   # 看 Driver Version 和 CUDA Version
nvidia-smi --query-gpu=name,memory.total,power.limit --format=csv
```

---

## 3. 需要装的软件（就这几样）

| 软件 | 用途 | 备注 |
| --- | --- | --- |
| `uv` | 建 venv、装依赖 | 官方推荐，比 pip 快很多 |
| Python **3.12** | 官方指定版本 | 别用 3.13，transformers 4.46.3 不兼容 |
| `git` / `curl` | 拉代码、装 uv | |
| `build-essential`（可选） | 万一要源码编译 | |
| `modelscope`（可选） | 国内下权重 | 见第 5 节 |

---

## 4. 两套环境，必须分开建

官方给的是两条独立路线，**不要装进同一个 venv**（vLLM 会强升 torch，把 Transformers 那套搞坏）。

### 路线 A：Transformers（简单、慢、出问题时好排查）

官方依赖清单里 `torch==2.6.0` 只有 cu124/cu126 轮子，5090 会直接报
`CUDA error: no kernel image is available for execution on the device` 或 `sm_120 is not compatible`。

**改法**：先把 torch 从 cu128 源装好，再装其余依赖（其余版本原样照抄）。

```bash
bash setup_hf.sh     # 已按 5090 修好，见脚本内注释
```

关键差异只有一行：

```bash
uv pip install --index-url https://download.pytorch.org/whl/cu128 torch==2.7.0 torchvision==0.22.0
```

`torch 2.7.0` 是**第一个官方带 sm_120 稳定轮子**的版本；想更新可以上 2.8/2.9，但同时要留意 transformers 4.46.3 的兼容性，稳妥起见先按 2.7.0 跑通。

> 另外：官方代码里写死了 `attn_implementation="eager"`。**不要改成 flash_attention_2**——sm_120 的 flash-attn 轮子难装，而且这里没必要。

### 路线 B：vLLM（推荐主力，快 5~10 倍）

```bash
bash setup_vllm.sh   # 装 vllm + 打 2048 尺寸补丁
```

两个必须注意的点：

1. **必须打补丁**：vLLM 内置的 `deepseek_ocr.py` 处理器默认按 1024 切图，官方要求改成 `BASE_SIZE=2048 / IMAGE_SIZE=2048 / CROP_MODE=False`，否则画质和坐标精度都会退化。`setup_vllm.sh` 已包含这段补丁。
2. **重装 vLLM 后补丁会丢**，升级/重装后必须重跑补丁那一段。
3. 启动时那个 `LD_LIBRARY_PATH` 指向 venv 里的 cudnn 目录，**漏了会报 cudnn 加载失败**。

---

## 5. 模型权重（6.2GB）

- 单文件 `model-00001-of-000001.safetensors`，**6,672,547,088 字节 ≈ 6.2GB**，BF16，约 3.3B 总参数（每 token 激活约 0.5B）。
- 权重**不随仓库走**，必须单独下。

国内网络两条路（任选，`download_model.sh` 已封装）：

```bash
# 1) ModelScope（国内推荐，百度官方同步，最快）
modelscope download --model baidu/Unlimited-SVG --local_dir ./models/Unlimited-SVG

# 2) HuggingFace 镜像
export HF_ENDPOINT=https://hf-mirror.com
export HF_HUB_ENABLE_HF_TRANSFER=1
```

下完记得把 `infer_hf.py` 里的模型路径指到本地（脚本已支持 `MODEL_PATH` 环境变量），避免运行时再去联网拉 6.2GB。

---

## 6. 显存预算（24GB 够不够，算给你看）

| 项 | 占用 |
| --- | --- |
| BF16 权重 | ≈ 6.2GB |
| 视觉编码器（CLIP-L + SAM-B，DeepEncoder）激活 | 1024 图 → 1024 vision token；2048 全局推理约 1~2GB |
| KV Cache | 12 层 × 10 KV heads × 128 dim × 2B ≈ 60KB/token，32k 上下文 ≈ **1.9GB** |
| 生成激活 / workspace | 2~4GB |
| **合计** | **约 12~14GB**，24GB 有充足余量 |

所以：`--max-model-len 32768`、`--gpu-memory-utilization 0.8` 这两个官方参数在 5090 Laptop 上安全，不用降。

---

## 7. 速度预期（笔记本 5090 的真实体感）

- 纯解码带宽上限约 900GB/s，但每 token 只激活 0.5B，瓶颈更多在 MoE 路由和 eager attention 上。
- 简单图标/表情包（几百 token）：**几秒**
- 普通照片（3k~5k token）：**30秒~2分钟**
- 复杂 CAD/论文配图（10k~30k token）：**3~8分钟**，且笔记本会持续降频
- Transformers 路线比 vLLM 慢一个档次，只用来做正确性对照。

---

## 8. 需要准备的测试素材

准备 4~5 张，覆盖模型的真实用途，也覆盖代码里的边界情况：

1. 一张普通照片（自然场景）→ 温度调 0.5~0.8
2. 一张图表/示意图（文字多）→ 温度 0~0.2
3. 一张 CAD 或户型图（细线多）→ 温度 0
4. 一张**带透明通道的 PNG**（官方脚本专门做了 alpha 合成白底，验证这块没坏）
5. 一张竖图/超宽图（验证 2048 长边 pad 不变形）

温度策略记住一句话：**要精确（图表/文字/CAD）就低温，要好看（照片）就高温**，否则照片容易陷入重复笔画的死循环。

---

## 9. 十个必踩的坑（提前避）

| # | 坑 | 症状 | 解法 |
| --- | --- | --- | --- |
| 1 | torch 是 cu124 版 | `sm_120 is not compatible` / 退回 CPU | 按第 4 节换 cu128 |
| 2 | Python 3.13 | transformers 装不上/import 报错 | 固定 3.12 |
| 3 | vLLM 没打 2048 补丁 | 输出模糊、坐标偏移 | 跑 `setup_vllm.sh` 补丁段 |
| 4 | 漏 `LD_LIBRARY_PATH` | `libcudnn*.so` 找不到 | 用官方那条带 lib 前缀的启动命令 |
| 5 | 两个环境混装 | vLLM 把 torch 升了，Transformers 崩 | 两个 venv 严格分开 |
| 6 | 首次运行联网下 6.2GB | 卡住/超时 | 先 ModelScope 下好，指本地路径 |
| 7 | 内存 16GB | 加载时被 OOM kill | 加内存或用 vLLM 路线（分片加载更省） |
| 8 | Windows 原生跑 | 各种 CUDA/DLL 报错 | WSL2 或双系统 |
| 9 | 输出不完整 | `Incomplete SVG` | 看 `output.txt` 原始输出，多半是 max_tokens 撞上限 |
| 10 | 远端访问不到 10000 端口 | 连接被拒 | README 绑的是 `127.0.0.1`；改 `--host 0.0.0.0` 或用 SSH 隧道，别裸奔公网 |

---

## 10. 落地顺序（照这个顺序做，少走弯路）

```bash
# 1. 体检：驱动 / 显存 / 磁盘 / 内存 / sm_120
bash check_env.sh

# 2. 下权重（6.2GB，先下着，别等）
bash download_model.sh models/Unlimited-SVG

# 3. 建 vLLM 环境并打补丁（主力路线）
bash setup_vllm.sh

# 4. 起服务（新终端）
VLLM_CUDNN_LIB="$PWD/.venv-svg-vllm/lib/python3.12/site-packages/nvidia/cudnn/lib" \
LD_LIBRARY_PATH="$VLLM_CUDNN_LIB${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}" \
CUDA_VISIBLE_DEVICES=0 VLLM_USE_V2_MODEL_RUNNER=0 TRITON_ALLOW_NON_CONSTEXPR_GLOBALS=1 \
  .venv-svg-vllm/bin/vllm serve ./models/Unlimited-SVG \
  --served-model-name Unlimited-SVG --trust-remote-code \
  --no-enable-prefix-caching --mm-processor-cache-gb 0 \
  --limit-mm-per-prompt '{"image":1}' --max-model-len 32768 --max-num-seqs 1 \
  --gpu-memory-utilization 0.8 \
  --compilation-config '{"cudagraph_mode":"FULL_DECODE_ONLY","cudagraph_capture_sizes":[1,2,4,8]}' \
  --host 127.0.0.1 --port 10000

# 5. 出图（再开一个终端）
.venv-svg-vllm/bin/python infer_vllm.py test.png

# 6. 需要对照时再建 Transformers 环境
bash setup_hf.sh
MODEL_PATH=./models/Unlimited-SVG CUDA_VISIBLE_DEVICES=0 .venv-svg-hf/bin/python infer_hf.py test.png
```

服务起来后也可以直接当 OpenAI 兼容接口用：`http://127.0.0.1:10000/v1`，`model=Unlimited-SVG`，`api_key=EMPTY`。

---

## 附：仓库里给了什么

- `infer_hf.py` / `infer_vllm.py`（本目录已按 5090 适配，支持本地权重路径）
- `setup_hf.sh` / `setup_vllm.sh` / `check_env.sh` / `download_model.sh`
- 许可证 **MIT**，可商用，注意保留版权声明。

---

## 实测结果（192.168.1.99:33009 / RTX 5090 Laptop 24GB / openEuler 24.03 WSL2）

环境已装好并跑通，以下是实测数据和**必须知道的两个坑**。

### 跑通数据

| 项目 | 实测值 |
|---|---|
| torch | 2.7.0+cu128，`sm_120` 正常识别，BF16 matmul 通过 |
| 权重 | 6,672,547,088 字节，逐字节校验一致 |
| 依赖 | 49 个 wheel 离线安装成功（含 15 个 CUDA 运行时库） |
| 首次出图 | **21.3 秒**（768×512 简单图形，贪心解码） |
| 峰值显存 | **12.67 GB**（`gpu-memory-utilization 0.8` 确实够） |
| 输出 | `out.svg` 0.7KB + `out.txt`（原始输出） |

### 坑 1：权重没有 safetensors metadata，transformers 直接崩

官方权重是单分片且**不写 `__metadata__`**，而 transformers 4.46.3 的
`modeling_utils.load_state_dict()` 里有 `metadata.get("format")`，metadata 是
`None` 就抛：

```
AttributeError: 'NoneType' object has no attribute 'get'
```

百度官方脚本用「整表 `load_file` 进 CPU 内存」绕开这个检查，**这才是真凶**：
6.2GB 权重先全量进内存、`from_pretrained` 再复制一份，15GB 内存的机器峰值
12GB+，直接进 swap 抖动。表现是：CPU 100%、内存 8GB、**GPU 0%、卡 20 分钟无输出**、
系统 load 飙到 107（24 核机器），SSH 都连不上。

修复（二选一，本项目两个都做了）：

1. **打补丁**（推荐，改一行，`tools/patch_transformers.py`，幂等）
   ```python
   metadata = metadata or {"format": "pt"}   # 插在 metadata.get 之前
   ```
2. **改 `infer_hf.py`**：删掉官方的整表加载回退，固定走
   `low_cpu_mem_usage=True`（CPU 峰值降到 1~2GB）

> 试过直接给 6.2GB 文件补 `__metadata__`：原 header 本来就是紧凑 JSON，
> 加 `{"format":"pt"}` 净增 26 字节，原地改写会破坏数据区偏移，需要搬 6.2GB，不划算。
> 补丁方案更优。

### 坑 2：输出是 1024×1024 正方形，不是原图比例

日志里 `BASE: torch.Size([1, 1024, 1280])` —— 图像 token 是 1024 个，
模型固定输出 `viewBox="0 0 1024 1024"`。传 `--size 2048` 不会改变这一点，
只会浪费内存。要还原原始 768×512 比例，得生成后裁切/平移 viewBox。

`NO PATCHES` 说明 `crop_mode=False` 生效，没有走切图补丁，这个是对的。

### 运维备注

- 服务器**完全无外网**，所有包必须本机下载后 SFTP 上传（实测 36MB/s）
- Git Bash 调用远程路径要加 `MSYS_NO_PATHCONV=1`，否则 `/opt/...` 被转成 `C:/opt/...`
- `nvidia-smi` 不在 PATH，用 `/usr/lib/wsl/lib/nvidia-smi`
- 跑长任务用 `setsid nohup ... > logs/infer.log 2>&1 &` 落日志，避免 SSH 断开
- 卡死时先 `kill -9`，内存会立刻从 10.5GB 释放到 0.7GB

---

## vLLM 路线的三个坑（33010 实例实测）

环境：`/opt/unlimited-svg-vllm`，vllm 0.33.0 + torch 2.14.0 + CUDA 13（全部来自 pip 的 nvidia-*-cu13），
GPU 仍是 5090 Laptop（sm_120）。模型加载、KV cache、torch.compile 都正常，
唯一的拦路虎是 **flashinfer 的 CUTLASS MoE JIT**（`fused_moe_120`，共 90 个 `.cu`）。

### 坑 1：`MAX_JOBS=4` 编译 CUTLASS MoE 必然 OOM

`ninja ... -j 4` 返回 **exit status 9**（SIGKILL，OOM killer），不是编译错误。
单个 sm120-M128 grouped GEMM 的 nvcc 峰值能吃 6~8GB 宿主机内存，
15GB 的 WSL 实例同时开 4 个必然爆，连 SSH 都会失联。

- `-j 2` 仍会在 15GB 机器上被打满物理内存 + swap 颠簸（15.6/15.7GB，swap 涨到 7GB）
- **`-j 1` 才是稳态**：内存 10.8/15.7GB，swap 回落，编译约 43 秒/个

> `MAX_JOBS` 会被 `flashinfer/jit/cpp_ext.py:_get_num_workers()` 直接读成 `ninja -j`，
> 所以改 `start_vllm.sh` 里的 `MAX_JOBS` 就是改并行度。**改完记得重新上传**，
> 否则服务器上还是旧值（本次就因为没上传，白编译一轮又炸一次）。

另外建议给 WSL 补 swap 兜底（本项目加了 `/swapfile2` 32GB，总 36GB），
nvcc 超内存时会换页而不是被 kill，编译成果不会丢（`.o` 文件是逐个落盘的）。

### 坑 2：编译全过，链接失败 `cannot find -lcudart / -lcuda / -lnvrtc`

pip 装的 `nvidia-cuda-runtime-cu13` / `nvidia-cuda-nvrtc-cu13` **只提供带版本号的**
`libcudart.so.13`、`libnvrtc.so.13`，没有无版本号的 `.so` 开发软链；
而 flashinfer 生成的 `build.ninja` 链接行写死 `-lcudart -lcuda -lnvrtc`，
`-L` 又只指向 `nvidia/cu13/lib64`（这个目录根本不存在，实际是 `lib`）。

修复：造一个 shim 目录放软链，再用 `LIBRARY_PATH` 喂给 gcc（`ld` 不吃 `-L` 之外的东西，
但 gcc 会把 `LIBRARY_PATH` 转成 `-L`）：

```bash
S=/opt/unlimited-svg-vllm/cuda-shim
B=/opt/unlimited-svg-vllm/venv/lib/python3.11/site-packages
ln -sf $B/nvidia/cu13/lib/libcudart.so.13 $S/libcudart.so
ln -sf $B/nvidia/cu13/lib/libnvrtc.so.13  $S/libnvrtc.so
ln -sf /usr/lib/wsl/lib/libcuda.so         $S/libcuda.so
export LIBRARY_PATH=$S:$B/nvidia/cu13/lib:/usr/lib/wsl/lib
```

`relink_vllm.sh` 已封装：扫 `~/.cache/flashinfer/<ver>/120f/cached_ops/*/build.ninja`，
没 `.so` 的补链。**`.o` 已全部编好时补链只要十几秒**，失败时优先走这条路，别重编。

### 坑 3：`pkill -f` 和残留进程

`start_vllm.sh` 里的 `PATTERN="vllm"" serve"` 拆开写，否则 `pgrep` 会匹配到脚本自身。
另外残留的 vLLM 进程会持续占内存/抢编译（本次发现 pid 53427 在后台用旧参数 `-j 4` 反复重试），
重启前务必先 `bash start_vllm.sh stop`。

### 最终实测（33010，vLLM 0.33.0）

| 项目 | 结果 |
|---|---|
| 首次编译 | 90 个 `.cu` + 96 个 `.o`，`-j 1` 约 13 分钟；`fused_moe_120.so` 58MB |
| 采样模块 | `sampling` JIT 约 77 秒 |
| 启动到 API 就绪 | 约 2 分钟（模型 6.2GB + KV cache + cudagraph 捕获） |
| 显存占用 | 20.2 GiB / 24.4 GiB（`--gpu-memory-utilization 0.8`） |
| 简单图（768×512 几何） | 热态 **1.0～1.2 秒**（HF 版同图 8.2 秒） |
| 复杂图（1066×599 飞机，40+ 标注） | **13.5 秒**，11.5KB SVG、16 组 / 54 路径 / 20 个文字 |
| 编译缓存 | `~/.cache/flashinfer/0.7.2.post1/120f/`，重启不再编译 |

> 两个实例**不能同时跑**：vLLM 独占 20.2GB，HF 版要 6.3GB，24GB 卡放不下。
> 33009 停着时 9040 可用，反之亦然。

## 最终预处理方案：保边 → NL-Means 串联（2026-12-05 定版）

档位 `6` = `bilateral(5,25,25)` → `fastNlMeansDenoisingColored(h=8, hColor=10, 7, 21)`，**已设为默认**。
三张图一次通过、无截断：

| 图 | 尺寸 | 耗时 | tok | SVG | 结果 |
|---|---|---|---|---|---|
| test2.jpg | 540×389 | 10.0s | 2884 | 8.1KB | 6/6 标签，飞机完整 |
| 0.png | 1080×1599 | 26.0s | 6853 | 19.0KB | 两架飞机 + 23 标签 |
| plane.png | 1066×599 | 13.7s | 4161 | 11.4KB | 结构 + 配色 |

要点：
1. **双边不能单独用** —— 0.png 上烧满 30700 token、坐标死循环、0 个文字。
2. **NLM 单独用偏软** —— plane 标签 15→14。
3. 串联 = 双边打散块噪（保边）+ NLM 抹平颗粒（保细线），模型输入"干净但结构在"。
4. 模型恒定输出 `viewBox 0 0 1024 1024`；竖长图会被重排得更紧凑，元素不变形但布局与原图非一一对应。

几何描摹（`tools/vec.py`）判定不可用并封存：图形能贴准，但 10~12px 的文字描出来必然碎，
这是源图信息量问题，不是调参能救的。若以后要"形状 100% 精确 + 文字可编辑"，
正确路线是 **图形几何复刻 + OCR 文字重排 `<text>`**。

## 输入画布：自适应 + 灰底（2026-12-05 定版）

1. **画布自适应**：`IMG_SIZE=0`（默认）→ `pick_size`：内容长边 ≤1024 用 1024，否则 2048。
   小于 1024 的图扩到 2048 是白烧 token。
2. **pad 底色必须灰 127**。改白会让模型失去画布边界锚点 → 坐标乱飞、输出 71KB 却渲染近乎空白。
3. **token 硬顶 32768** = 模型 `max_position_embeddings`，改 `--max-model-len` 无效（只会更错）。
   要"无上限"只能切块，每块独立序列。
4. 1024 输入反而更耗 token（4~7 倍）：边缘越锐利，模型越倾向于逐边细描。

| 图 | 画布 | 耗时 | tok | 结果 |
|---|---|---|---|---|
| test2.jpg 540×389 | 1024 | 7.8s | 2566 | 6/6（右下多一排斜线） |
| 0.png 1080×1599 | 2048 | 25.5s | 6853 | 两架 + 23 标签完整 |
| plane.png 1066×599 | 2048 | 14.7s | 4161 | 15/15 |

崩溃对照：0.png@1024 → 缺下半架；plane@1024 → 空框；plane@2048白底 → 空白。

## 大图切块：按 1024 原生像素（2026-12-05 定版）

```python
TILE_NATIVE = 1024
cell = int(TILE_NATIVE * (1 - 2*TILE_OV))        # 984
if max(w,h) <= 2*TILE_NATIVE: return (1,1)       # 小图不切
cols, rows = ceil(w/cell), ceil(h/cell)
# split_tiles: d=20, s=984, st=1024 → 缩放倍率 1.0
# 合并画布 = im.size，块按原图像素摆放
```

| 4090×3438 工程图 | 块数 | 耗时 | token | 结果 |
|---|---|---|---|---|
| 整图 1×1 | 1 | 485.5s | 30700 爆 | 文字全丢、下半截断 |
| 按 1024 切 | 20 (5×4) | 63.3s | 18858 | 结构完整、线号可读 |

- 每块平均 3.2s；50000×30000 = 1581 块 ≈ 84 分钟（token 不累加）。
- 小图 ≤2×1024 不切，回归通过（0.png 6853、test3 2738 不变）。
- `tiles=N` 曾被 min(8,N) 截断成 8×8，已修；合并 XML 遇裸 `&` 会 500，已加 `_sanitize_xml`。

## 前端：开始按钮 + 进度条 + 切块预览（2026-12-05）

- 上传只预览，点「开始生成」才跑；`goBtn` 状态：开始生成 → 生成中… → 重新生成。
- 进度条 `setProg(p,label)`：`p=null` 走不确定动画，数值走百分比；接入上传/排队/第 x-y 块/完成/失败。
- `POST /preview` 返回裁边遮罩 + 青色网格的 PNG（base64）与块数元数据；前端选图后自动调用。
- 块数 ≥6 走后台线程：POST 立即返回 `async:true`，前端轮询 `/progress` 取 `result`；
  `localStorage['svg_job']` 支持刷新恢复。
- 实测：image-5 提交 0.11s、59s 出结果；test3 小图同步 9.4s 正常。
- 入口 `http://192.168.1.99:9040`。

## 大图三处缺陷（2026-12-05）

1. **窄条块会诱发模型填色**：`ceil(W/984)` 切 5 列，最右列仅 154px → 模型在 83% 灰边里画 `#e5e5e5` 矩形。
   改为 `ceil(W/1024)` 定块数 + `split_region` 按块数**均分**（4×4，1022×860）。
2. **重复属性会让整图变白页**：`stroke-width` 重复 → XML 非法 → 浏览器只显示破损图标。
   `_sanitize_xml` 增加 `_dedup_attrs`。**渲染空白先 parse 校验。**
3. **撞上限自动细分**：块 `finish=length` 且深度<2 → 劈 2×2 重跑，最小尺寸才升温重试。

采样参数：`top_p/top_k/seed` 在 t=0 下无效；`repetition_penalty` 必须=1（1.15 实测 7 倍 token 且 Q→<）。

结果：47.9s / 15 179 tok / 52KB，灰块消失、「有效性：全部」正确。

## 前端：自适应 + 降噪组合 + 历史/批量（2026-12-05）

**自适应**：`.wrap` 随窗口（≤1960），两卡 `flex:1` 撑满一屏；结果图改绝对定位 + `object-fit:contain`
（flex 里的百分比 `max-height` 不可靠，会把图压成横条）；点图全屏，Esc 关；`fixSvgSize` 补 SVG 宽高。

**降噪组合**：双边/NL-Means 各自开关 + 参数滑块 + 顺序（bn/nb），预设只负责填控件，
改动即转「自定义」。后端 `denoise(im, dict)`；URL `bil=5,25,25&nlm=8,10,7,21&order=bn`，
无 bil/nlm 时回落 `dn=` 预设（老链接照常）。

**历史**：`history/<id>.svg|json`，`GET /history`、`/history/<id>.svg?dl=1`、`/history/zip`、
`POST /history/del`；400 条自动 GC；前端折叠区含「打包下载 / 清空 / 单张下载 / 删除」。

**批量**：「选文件夹批量…」→ `webkitdirectory`，串行跑，`#stop` 中断，完成后刷新历史。

**工具坑**：SFTP 写入静默失效 → 用 `tools/push.py`（base64 + md5 自检）；
Git Bash 会把 `/opt/...` 参数转成 Windows 路径 → 加 `MSYS2_ARG_CONV_EXCL='*'`；
HTML 必须 `r"""`，否则 `\<svg\b` 的 `\b` 变退格符。

## 修复：busy 锁死导致点击/拖拽全失效（2026-12-05 下午）

`/progress` 加 `known`（PROGRESS/RESULTS 里有没有这个 id），前端据此立刻收手；
异步轮询加 90 秒无进度超时；`runSeq/mySeq` 代次守卫防止旧循环污染新任务；
`beat()/guardBusy()/forceIdle()`：忙时给提示、停摆 20 秒自动解锁；
拖拽监听挪到 `document`（整页接，卡片外也不会打开文件），非图片明确提示。

## 自动判断是否需要降噪（2026-12-05）

`analyze_image`：原生分辨率 4×760px 块，主指标 = 白色 8×8 块 std 中位数（缩图会平均掉噪声，不能用缩略图）；
分类 lineart/scan/diagram/photo；σ<0.8 直接不降噪。`denoise(im,"auto")`，`/api/svg` 默认 auto，
`/preview` 回 `rec`；前端「自动推荐」默认勾选，选图后自动填参并展示理由。

## 单画布对比 + 上下布局 + 历史回看 + 开放 API（2026-12-05 下午）

- 对比：同一 `#vstage` 两层图，只改外层 transform → 同尺度同步平移/缩放；分割线屏幕坐标 + clip-path；
  适应上限 1.0、1:1、全屏；拖动分割线 ±18px 判定，其余为平移。
- 1×1 结果：`pad_box`/`crop_svg_canvas` 把方画布裁到内容框（否则四周一圈灰边，原图显得极小）。
- 辅助线：1×1 画青框 + 信息条；`run()` 不再用原图顶掉带网格的预览（这是"生成后网格消失"的真因）。
- 历史：存 `.src.png` 对照底图（裁白边、≤1600、不降噪）；点卡片载入对比；`#h=<id>` 深链。
- API：`POST /api/auto`、`POST /api/gen?tiles=&t=&dn=|bil=&nlm=&order=&crop=&ov=`，回 SVG 本体；`GET /api` 文档；CORS。
