# Unlimited-SVG 部署与运行管理手册

| 项目 | 内容 |
|---|---|
| 文档名称 | Unlimited-SVG 部署与运行管理手册 |
| 文档编号 | USVG-OPS-192.168.1.99 |
| 文档版本 | **v1.3.0** |
| 密级 | 内部 |
| 目标机 | 192.168.1.99（Windows 11 + WSL2，部署于 openEuler 24.03 发行版） |
| 适用对象 | 本服务的部署、验证与日常运维人员 |
| 编制日期 | 2026-12-08 |
| 状态 | 发布 |

## 版本记录

| 版本 | 日期 | 状态 | 主要变更 |
|---|---|---|---|
| 0.1.0 | 2026-12-04 | 内部 | 环境就绪：WSL 实例跑通 Transformers 路线，权重加载与首图生成成功 |
| 0.2.0 | 2026-12-04 | 内部 | vLLM 实例打通，网页服务上线（端口 9040） |
| 0.3.0 | 2026-12-05 | 内部 | 预处理、输入画布、大图切块三段定版；几何描摹路线判定不可用并封存 |
| 0.4.0 | 2026-12-05 | 内部 | 前端成型：开始按钮、进度、切块预览、异步任务、历史、批量、开放 API |
| 0.9.0 | 2026-12-07 | 内部 | systemd 服务化；后处理修复（符号归零守卫、群组烘焙、看门狗） |
| **1.0.0** | **2026-12-08** | 发布 | 首次形成完整手册：架构、基线、部署、资源规划、链路规格、性能、运维、限制 |
| 1.1.0 | 2026-12-08 | 发布 | 源码拆包：5182 行单文件 → `unlimited_svg/` 13 个模块 + 兼容入口。同步改写 2.2 组件职责、2.4 目录布局、4.4 发布流程（改为整包推送 + 日志检查 + 回滚方式）。链路参数与对外接口不变 |
| **1.2.0** | **2026-12-08** | **发布** | 实时预览改为真流：中间稿快照循环独立（0.15 s / 80 字符）、前端轮询 2000→170 ms、分块任务在块内流式绘制并按切块壳摆位（不再整块突跳）。新增 6.7/6.8 节；流内早期判据（复读提前 + 坐标越界 + 空转检测）与块内预算（259 s → 70~77 s）；修 1xN/Nx1 切块越界（长条图 1x3 必 500）。**输出制品不变** |
| **1.3.0** | **2026-12-08** | **发布** | 切缝可视化（结果块的「切缝」按钮，原图与结果同框画线，默认亮起、可关；历史结果也存切缝）；修两个区域显示不一致（结果「自适应」改为与原图同一条 contain 规则、1x1 实时稿按内容框裁 viewBox）；`SINGLE_CAP` 30000→21000（37 条成功记录最大 20096 字符）。新增 6.9 节。**输出制品不变** |

> v1.0.0 整合此前全部分散记录。`_archive/` 内的文档仅供追溯，凡与本书冲突之处，以本手册为准。

---

## 1 概述

### 1.1 目的

本手册规定 Unlimited-SVG 图像转矢量服务在目标机 192.168.1.99 上的部署形态、版本基线、处理链路参数、资源规划依据、性能基线、变更流程与故障处置方式。文中数据除标注"估算"者外，均取自目标机的真实启动日志与实测请求。

### 1.2 范围

1. 覆盖 WSL 发行版内的 `unlimited-svg-vllm` 与 `unlimited-svg-web` 两个 systemd 单元，及其依赖的 vLLM 运行时、模型制品、`/opt/unlimited-svg-vllm` 目录内的全部数据。
2. 覆盖网页入口、开放 API、端口契约与局域网暴露面。
3. 不覆盖同机其它实例（如 33009 的 Transformers 对照实例）、其它推理引擎的部署内容。

### 1.3 系统定位

本服务是**单机、单卡、单模型**的图像转 SVG 服务：输入线稿、工程图或扫描件，输出可用浏览器渲染的 SVG。模型为 `Unlimited-SVG`（DeepSeek-OCR 底座 + SVG 微调的 3B MoE），以 vLLM 部署，前端内嵌在网页服务中，面向局域网使用。

与通用大模型推理服务的关键差别：**输出不是自然语言而是坐标密集的矢量代码**，因此一个坐标消耗 3~6 个 token，token 效率是全局瓶颈，切块策略比采样参数重要得多。

### 1.4 结论摘要

| 问题 | 结论 |
|---|---|
| 24GB 显存够吗 | 够。BF16 权重约 6.2GB，常驻占用约 20.1GB |
| 最大工程约束 | token 上限 32768 是模型位置编码硬顶，不是启动参数 |
| 大图怎么办 | 按 1024 原生像素切块，每块独立序列，块间 token 不累加 |
| 画质上限在哪 | 模型是"能读字、画不精"的 3B MoE；几何精度是模型能力边界，不是后处理能补的 |
| 当前主要问题 | 切块边界处模型会多画或错摆同类工件（见 8.1 L5 与附录 C） |

### 1.5 术语

| 术语 | 含义 |
|---|---|
| 切块（tile） | 把大图按 1024 原生像素切成若干块分别推理 |
| 静线 | 图像中的空白行/列，切点应落在其上的位置 |
| 烘焙（bake） | 把 `<g>` 上的 transform 逐层下推到子元素，使每个图元带绝对坐标 |
| 符号归零 | 把 `defs` 中符号的坐标平移到原点，交由 `<use>` 的 translate 摆位 |
| 裸 use | 不带 `transform` 也不带 `x/y` 的 `<use>`，语义是"放回符号定义处" |
| 档位（dn） | 预处理降噪的参数组合编号 |

### 1.6 引用文件

| 文件 | 说明 |
|---|---|
| `service/unlimited-svg-vllm.service` | vLLM 服务单元定义 |
| `service/unlimited-svg-web.service` | 网页服务单元定义 |
| `service/run_vllm.sh` | vLLM 启动脚本（环境变量与命令行参数） |
| `service/run_web.sh` | 网页启动脚本 |
| `docs/CHANGELOG.md` | 文档版本管理规则 |
| `.workbuddy/memory/2026-12-0*.md` | 逐日工作日志（过程细节与原始实测记录） |

---

## 2 系统架构

### 2.1 总体架构

服务由四层构成：访问层、Windows 宿主、WSL2 发行版、硬件。层间只通过**端口 9040** 与 **`/opt/unlimited-svg-vllm` 目录**两个契约耦合，因此更换客户端、调整宿主转发、乃至重建发行版，都不影响其余层。

<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 980 620" width="100%" role="img" aria-label="Unlimited-SVG 服务总体架构" font-family="-apple-system, 'Segoe UI', 'Noto Sans SC', 'Microsoft YaHei', sans-serif">
  <defs>
    <marker id="ar1" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6.5" markerHeight="6.5" orient="auto">
      <path d="M0 0 L10 5 L0 10 Z" fill="#94a3b8"/>
    </marker>
  </defs>
  <rect x="0" y="0" width="980" height="620" fill="#ffffff"/>

  <rect x="20" y="16" width="640" height="72" rx="8" fill="#f8fafc" stroke="#dbe3ec"/>
  <text x="34" y="37" font-size="11.5" fill="#94a3b8" letter-spacing="1">访问层</text>
  <rect x="34" y="45" width="300" height="32" rx="6" fill="#ffffff" stroke="#cbd5e1"/>
  <text x="184" y="66" font-size="12.5" fill="#1e293b" text-anchor="middle">浏览器　http://192.168.1.99:9040</text>
  <rect x="346" y="45" width="298" height="32" rx="6" fill="#ffffff" stroke="#cbd5e1"/>
  <text x="495" y="66" font-size="12.5" fill="#1e293b" text-anchor="middle">API 客户端　POST /api/gen</text>

  <path d="M340 88 L340 102" stroke="#94a3b8" stroke-width="1.4" marker-end="url(#ar1)"/>

  <rect x="20" y="104" width="640" height="84" rx="8" fill="#f8fafc" stroke="#dbe3ec"/>
  <text x="34" y="125" font-size="11.5" fill="#94a3b8" letter-spacing="1">Windows 宿主　192.168.1.99</text>
  <rect x="34" y="133" width="610" height="42" rx="6" fill="#ffffff" stroke="#cbd5e1"/>
  <text x="46" y="151" font-size="12.5" fill="#1e293b">Windows 11 · NVIDIA 驱动 617.42（KMD）/ CUDA UMD 13.4</text>
  <text x="46" y="168" font-size="12" fill="#475569">WSL2 端口转发：宿主 9040 ↔ 发行版 9040　·　GPU 经 /dev/dxg 与 /usr/lib/wsl/lib 提供</text>

  <path d="M340 188 L340 202" stroke="#94a3b8" stroke-width="1.4" marker-end="url(#ar1)"/>

  <rect x="20" y="204" width="640" height="212" rx="8" fill="#f8fafc" stroke="#dbe3ec"/>
  <text x="34" y="225" font-size="11.5" fill="#94a3b8" letter-spacing="1">WSL2 发行版 openEuler 24.03　systemd 已启用</text>

  <rect x="34" y="234" width="286" height="72" rx="6" fill="#ffffff" stroke="#93c5fd"/>
  <text x="46" y="256" font-size="13" font-weight="600" fill="#1d4ed8">unlimited-svg-web</text>
  <text x="46" y="275" font-size="11.5" fill="#475569">0.0.0.0:9040 · 内嵌前端</text>
  <text x="46" y="293" font-size="11.5" fill="#475569">降噪 · 切块 · 合并 · 后处理</text>

  <rect x="336" y="234" width="308" height="72" rx="6" fill="#ffffff" stroke="#93c5fd"/>
  <text x="348" y="256" font-size="13" font-weight="600" fill="#1d4ed8">unlimited-svg-vllm</text>
  <text x="348" y="275" font-size="11.5" fill="#475569">127.0.0.1:10000 · vLLM 0.33.0</text>
  <text x="348" y="293" font-size="11.5" fill="#475569">max-model-len 32768 · max-num-seqs 4</text>

  <path d="M320 270 L336 270" stroke="#94a3b8" stroke-width="1.4" marker-end="url(#ar1)"/>
  <text x="326" y="264" font-size="9.5" fill="#94a3b8" text-anchor="middle">HTTP</text>

  <rect x="34" y="316" width="610" height="42" rx="6" fill="#ffffff" stroke="#cbd5e1"/>
  <text x="46" y="342" font-size="12" fill="#334155">/opt/unlimited-svg-vllm：web_vllm.py · models/Unlimited-SVG · logs/ · history/</text>

  <rect x="34" y="366" width="610" height="36" rx="6" fill="#ffffff" stroke="#cbd5e1"/>
  <text x="46" y="389" font-size="12" fill="#334155">日志 web.log / vllm.log　·　原始输出留档 logs/raw/*.txt（DUMP_RAW=1 时）</text>

  <path d="M340 416 L340 430" stroke="#94a3b8" stroke-width="1.4" marker-end="url(#ar1)"/>

  <rect x="20" y="432" width="640" height="100" rx="8" fill="#f8fafc" stroke="#dbe3ec"/>
  <text x="34" y="453" font-size="11.5" fill="#94a3b8" letter-spacing="1">硬件</text>
  <rect x="34" y="462" width="286" height="56" rx="6" fill="#ffffff" stroke="#fcd6bc"/>
  <text x="46" y="484" font-size="13" font-weight="600" fill="#c2410c">RTX 5090 Laptop</text>
  <text x="46" y="503" font-size="11.5" fill="#475569">24,463 MiB · 功耗墙 145 W · sm_120</text>
  <rect x="332" y="462" width="148" height="56" rx="6" fill="#ffffff" stroke="#cbd5e1"/>
  <text x="344" y="484" font-size="13" font-weight="600" fill="#1e293b">24 vCPU</text>
  <text x="344" y="503" font-size="11.5" fill="#475569">15 GB 内存</text>
  <rect x="492" y="462" width="152" height="56" rx="6" fill="#ffffff" stroke="#cbd5e1"/>
  <text x="504" y="484" font-size="13" font-weight="600" fill="#1e293b">/opt 分区</text>
  <text x="504" y="503" font-size="11.5" fill="#475569">模型 6.2 GB + 历史结果</text>

  <rect x="676" y="16" width="286" height="150" rx="8" fill="#ffffff" stroke="#e2e8f0"/>
  <text x="692" y="42" font-size="12.5" font-weight="600" fill="#2563eb">容量基线（实测）</text>
  <text x="692" y="68" font-size="12" fill="#334155">显存 20,120 / 24,463 MiB</text>
  <text x="692" y="92" font-size="12" fill="#334155">权重 BF16 约 6.2 GB</text>
  <text x="692" y="116" font-size="12" fill="#334155">token 上限 32,768（硬顶）</text>
  <text x="692" y="140" font-size="12" fill="#334155">空闲功耗 5 W · 利用率 0%</text>

  <rect x="676" y="182" width="286" height="150" rx="8" fill="#ffffff" stroke="#e2e8f0"/>
  <text x="692" y="208" font-size="12.5" font-weight="600" fill="#2563eb">处理参数（当前生效）</text>
  <text x="692" y="234" font-size="12" fill="#334155">降噪 档 6：双边 → NLM</text>
  <text x="692" y="258" font-size="12" fill="#334155">画布 1024 / 2048，pad 灰 127</text>
  <text x="692" y="282" font-size="12" fill="#334155">切块 984 / 步长 1024 / 重叠 20</text>
  <text x="692" y="306" font-size="12" fill="#334155">采样 t=0 · rep_penalty=1</text>

  <rect x="676" y="348" width="286" height="126" rx="8" fill="#ffffff" stroke="#e2e8f0"/>
  <text x="692" y="374" font-size="12.5" font-weight="600" fill="#2563eb">性能基线</text>
  <text x="692" y="400" font-size="12" fill="#334155">单块 1×1　7.8 s / 2.5 K tok</text>
  <text x="692" y="424" font-size="12" fill="#334155">2×3 切块　28–30 s</text>
  <text x="692" y="448" font-size="12" fill="#334155">5×4 切块　63 s / 18.9 K tok</text>

  <rect x="676" y="490" width="286" height="86" rx="8" fill="#ffffff" stroke="#e2e8f0"/>
  <text x="692" y="516" font-size="12.5" font-weight="600" fill="#2563eb">数据落点</text>
  <text x="692" y="542" font-size="12" fill="#334155">全部位于 /opt/unlimited-svg-vllm</text>
  <text x="692" y="566" font-size="12" fill="#334155">历史 400 条自动 GC</text>
</svg>

<div align="center"><sub>图 1　Unlimited-SVG 服务总体架构</sub></div>

### 2.2 组件职责

| 组件 | 载体 | 职责 | 变更频率 |
|---|---|---|---|
| 浏览器 / API 客户端 | 局域网主机 | 上传图片、展示对比、下载 SVG | — |
| `unlimited-svg-web` | 发行版进程 | HTTP 服务、内嵌前端、预处理、切块调度、合并与后处理、历史管理 | 随版本（高频） |
| `unlimited-svg-vllm` | 发行版进程 | 模型加载、图像编码、SVG token 生成 | 低 |
| 模型制品 | `models/Unlimited-SVG` | BF16 权重与 processor 配置 | 低 |
| 系统提示 | `unlimited_svg/llm.py` 内 chat payload | 现有文本提示仅 `<image> SVG:` 五个字符 | 待评估 |
| 原始输出留档 | `logs/raw/*.txt` | `DUMP_RAW=1` 时逐块保存模型原文，排查必备 | — |

> 业务逻辑在 `unlimited_svg/` 包内，按职责分层（config / state / svgutil / tiling / baking / xmlfix / imaging / jobs / llm / pipeline / history / frontend / server），依赖单向无环。`web_vllm.py` 只剩兼容壳，负责重新导出旧名字与启动。
>
> 拆分前是 5182 行单文件，其中 2000 行是内嵌前端字符串。拆分的直接动因不是"好看"，而是单文件里三个关注点（像素、SVG 几何、HTTP）混在一起，改一处看不清影响面。代价是发布从"推一个文件"变成"推一个包"，因此**必须整体推送**，不能只更新其中一两个模块（漏一个 `import` 只在特定分支才炸，见 4.4 的校验步骤）。

### 2.3 端口与访问

| 端口 | 监听 | 用途 | 暴露面 |
|---|---|---|---|
| 9040 | `0.0.0.0` | 网页 + API | 局域网可见 |
| 10000 | `127.0.0.1` | vLLM 内部接口 | 仅本机 |
| 33010 | 宿主 | 本机运维用的 SSH 入口（非服务端口） | 运维通道 |

**注意**：33009 为同机另一实例（Transformers 对照路线）的 SSH 端口，与本服务无关，勿混用。

### 2.4 目录布局

```
/opt/unlimited-svg-vllm/
├── web_vllm.py               # 入口兼容壳（重新导出 + 启动）
├── unlimited_svg/            # 后端实现（13 个模块，见 2.2）
│   ├── config.py             #   配置常量，唯一参数来源
│   ├── state.py              #   共享状态与锁
│   ├── svgutil.py            #   SVG 通用工具
│   ├── tiling.py             #   切块与缝合
│   ├── baking.py             #   坐标烘焙
│   ├── xmlfix.py             #   XML 清洗与修复
│   ├── imaging.py            #   图像预处理
│   ├── jobs.py               #   任务生命周期
│   ├── llm.py                #   vLLM 调用
│   ├── pipeline.py           #   推理编排
│   ├── history.py            #   历史存储
│   ├── frontend.py           #   前端单页
│   └── server.py             #   HTTP 路由
├── run_vllm.sh / run_web.sh  # systemd 启动脚本
├── venv/                     # Python 3.11 + vLLM 0.33.0
├── cuda-shim/                # 链接期补齐的 cudart/cuda/nvrtc
├── models/Unlimited-SVG/     # 权重 + processor_config.json + config.json
├── logs/
│   ├── vllm.log
│   ├── web.log
│   └── raw/                  # 模型原始输出（DUMP_RAW=1）
└── history/                  # <id>.svg / <id>.src.png / <id>.json
```

---

## 3 版本基线

### 3.1 软件版本矩阵

| 组件 | 版本 | 说明 |
|---|---|---|
| 宿主系统 | Windows 11 | WSL2 承载 |
| NVIDIA 驱动 | 617.42（KMD）/ CUDA UMD 13.4 | sm_120 必需 |
| 发行版 | openEuler 24.03 LTS | systemd 已启用 |
| Python | 3.11 | venv 隔离 |
| vLLM | 0.33.0 | 含 CUDA 13 的 nvidia 轮子 |
| PyTorch | 随 vLLM 依赖 | 必须为 CUDA 12.8+ 轮子，**官方 `torch==2.6.0` 在 5090 上装不上** |

### 3.2 模型制品

| 项 | 值 |
|---|---|
| 名称 | Unlimited-SVG |
| 架构 | DeepSeek-OCR（DeepEncoder 双塔）+ SVG 微调，3B MoE |
| 精度 | BF16，约 6.2 GB |
| 词表 | 129,280（DeepSeek 系列 tokenizer） |
| 专家 | 64 routed / 6 per token，12 层，hidden 1280 |
| max_position_embeddings | 32,768 |
| candidate_resolutions | `[[1024, 1024]]`（唯一） |
| patch_size / downsample_ratio | 16 / 4 |

### 3.3 模型能力边界

这一节的每一条都由架构直接推出，且与实测一一对应。**遇到问题先对照本表，多数"bug"其实是能力边界。**

| 现象 | 原因 | 是否可修 |
|---|---|---|
| 标签文字基本读对 | OCR 是底座主场 | — |
| 几何"大致像、细节歪" | 12 层 / 1280 宽的 3B MoE，空间精度上限低 | 不可修 |
| 一个坐标 3~6 token，极易撞 30700 | 用 NLP 词表画图，token 效率极低 | 不可修 |
| 输出恒定 `viewBox 0 0 1024 1024` | 训练分布锁死 | 后处理裁切 |
| `t=0` 两次结果字节级一致 | 确定性解码 | — |
| 传 2048 实际仍是 1024 编码 | `candidate_resolutions` 只有 1024 | 靠切块绕过 |
| 切块边界多画/错摆工件 | 块内独立推理，无全局视角 | 见附录 C |

---

## 4 部署

### 4.1 前置条件

1. 宿主 `nvidia-smi` 可用，CUDA Version ≥ 12.8。
2. WSL 发行版 systemd 已启用（`systemctl` 可用）。
3. 磁盘空闲 ≥ 20 GB（venv 约 5 GB + 权重 6.2 GB + 历史）。
4. 能访问内部 PyPI 镜像或预置离线 wheel。

### 4.2 服务单元

两个单元均为 `Type=simple`、`Restart=always`，以 `User=euler` 运行。

`unlimited-svg-vllm.service` 关键项：

```
TimeoutStartSec=900      # 首次启动要编译 cudagraph，实测 2~4 分钟
KillMode=mixed           # vLLM 会 fork EngineCore，整组收掉否则显存不还（残留约 3.7G）
After=network-online.target
```

`unlimited-svg-web.service` 关键项：

```
Environment=PORT=9040
Environment=VLLM_URL=http://127.0.0.1:10000
After=network-online.target unlimited-svg-vllm.service
Wants=unlimited-svg-vllm.service
```

网页可以先于 vLLM 启动：`/health` 会显示 `vllm: down`，vLLM 就绪后自动转通。

### 4.3 启动、停止与验证

```bash
# 启停
systemctl start   unlimited-svg-vllm unlimited-svg-web
systemctl restart unlimited-svg-web          # 只改了代码、不动配置时用这个
systemctl status  unlimited-svg-web

# 健康检查
curl -s -o /dev/null -w health=%{http_code} http://127.0.0.1:9040/health
curl -s -o /dev/null -w page=%{http_code}   http://127.0.0.1:9040/

# 关键日志
tail -f /opt/unlimited-svg-vllm/logs/web.log
tail -f /opt/unlimited-svg-vllm/logs/vllm.log
```

正常判据：两个单元 `active`，`/health` 与页面均 200，`nvidia-smi` 显存占用约 20.1 GB。

### 4.4 代码发布流程

代码是一个包，**必须整体打包推送**。只改一个模块时也别只推那一个文件——包内模块互相 import，漏推会留下新旧混杂的中间态。

发布前先跑两道本地检查，能挡住绝大多数低级错误：

```bash
# 0a) 字节码级全局名检查：每个函数的 LOAD_GLOBAL 是否都解析得到
#     拆包后最容易犯的错就是漏 import，且只在特定分支才炸
python tools/check_globals.py

# 0b) 仅拆包当时做过的一次性等价性验证（58 项纯函数 + 真实 SVG 逐项比对）
#     脚本与拆分前备份一起收在 _stage/refactor/，后续改动不再适用
python _stage/refactor/_equiv.py
```

```bash
# 1) 打包（排除 __pycache__）
tar -czf _stage/pkg.tgz unlimited_svg/*.py web_vllm.py

# 2) 上传整包（base64 + md5 自检，规避 SFTP 静默失效）
MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL='*' RS_PORT=33010 \
  python tools/push.py _stage/pkg.tgz /tmp/pkg.tgz

# 3) 备份旧入口后解包 + 逐文件语法校验
MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL='*' RS_PORT=33010 python tools/rssh.py run \
  "cd /opt/unlimited-svg-vllm && cp -a web_vllm.py web_vllm.py.bak-$(date +%Y%m%d) \
   && tar xzf /tmp/pkg.tgz \
   && for f in web_vllm.py unlimited_svg/*.py; do \
        venv/bin/python -c \"import ast,io;ast.parse(io.open('\$f',encoding='utf-8').read())\" || echo FAIL \$f; \
      done; echo syntax ok"

# 4) 重启
MSYS_NO_PATHCONV=1 MSYS2_ARG_CONV_EXCL='*' RS_PORT=33010 python tools/rssh.py sudo \
  "systemctl restart unlimited-svg-web"

# 5) 复验：状态 + 健康 + 一次真实任务
curl -s -o /dev/null -w "%{http_code}\n" http://192.168.1.99:9040/health
curl -s -X POST --data-binary "@原图.png" \
  "http://192.168.1.99:9040/api/gen?tiles=2x3&t=0" -o out.svg
```

**第 5 步之后必须看日志**，不能只看 HTTP 200：

```bash
grep -E 'Traceback|Error|失败' /opt/unlimited-svg-vllm/logs/web.log | tail
```

有些功能失败是被 `try/except` 吞掉的（例如接缝缝合只打一行"失败（忽略）"），接口照样返回 200，但输出质量已经降级。2026-12-08 拆包时就踩过这个坑：`pipeline.py` 漏 `import re`，缝合全程静默失效，只有翻日志才看得见。

`MSYS_NO_PATHCONV=1` 与 `MSYS2_ARG_CONV_EXCL='*'` 是必须的，否则 Git Bash 会把 `/opt/...` 改写成 Windows 路径。

**回滚**：`cp -a web_vllm.py.bak-<日期> web_vllm.py` 后重启即可回到拆包前的单文件版本（那时 `unlimited_svg/` 目录停用，不影响启动）。

### 4.5 运行参数

全部通过环境变量覆盖，默认值集中写在 `unlimited_svg/config.py`（全服务唯一的参数来源）。

| 变量 | 默认 | 说明 |
|---|---|---|
| `PORT` | 9040 | 网页监听端口 |
| `VLLM_URL` | `http://127.0.0.1:10000` | vLLM 地址 |
| `VLLM_MODEL` | Unlimited-SVG | served-model-name |
| `IMG_SIZE` | 0 | 0 = 自适应（`pick_size`） |
| `TILE_NATIVE` | 1024 | 切块原生像素 |
| `TILE_OVERLAP` | 0.02 | 重叠比例，实际 `d=20 / s=984 / st=1024` |
| `SINGLE_CAP` | 45000 | 单块输出预算上限 |
| `DUMP_RAW` | 0 | 1 = 保存模型原始输出到 `logs/raw/` |
| `MAX_SEQS` | 4 | vLLM 并发序列数 |

---

## 5 资源规划

### 5.1 显存预算

| 项 | 值 |
|---|---|
| 显卡总量 | 24,463 MiB（Laptop 版，非 32 GB） |
| `--gpu-memory-utilization` | 0.8 |
| 权重（BF16） | 约 6.2 GB |
| 实测常驻占用 | 20,120 MiB |
| 空闲状态 | 利用率 0%、功耗 5 W（P8），属正常 |

**判断服务是否活着不看显存**：20 GB 常驻是模型加载后的稳定值，0% 利用率是空闲正常态。

### 5.2 token 容量边界

`--max-model-len 32768` 等于模型 `max_position_embeddings`，是训练位置编码长度，**硬顶**。

- 往上调只会得到"更长但更错"的输出
- KV cache 翻倍在当前显存下装不下
- 真正"无上限"只有切块：每块独立序列，块间 token 不累加

### 5.3 切块规模换算

```
d = int(1024 * 0.02) = 20        # 重叠
s = 1024 - 2*d       = 984       # 有效步长
st = 1024                        # 步幅

块数 = ceil(W/984) × ceil(H/984)   # 小图 max(W,H) ≤ 2048 时不切
```

| 原图 | 块数 | 耗时 | token |
|---|---|---|---|
| 540×389 | 1 | 7.8 s | 2,566 |
| 1080×1599 | 1（2048 画布） | 25.5 s | 6,853 |
| 某工程图 2×3 | 6 | 28–30 s | — |
| 4090×3438 | 20（5×4） | 63.3 s | 18,858 |

每块平均约 3.2 s。按此估算，50000×30000 需 1581 块 ≈ 84 分钟（token 不累加，显存不涨）。

---

## 6 处理链路

### 6.1 链路总览

```
上传
 → analyze_image 体检（决定是否降噪）
 → 降噪 档 6：bilateral(5,25,25) → NLM(h=8,hColor=10,7,21)
 → 画布 pick_size + pad 灰 127
 → 切块（静线切点，按块数均分）
 → 4 路并行推理（t=0）
 → 合并：clip 裁切 → 群组烘焙 → XML 清洗
 → 输出 SVG
```

### 6.2 预处理

**档 6 是默认**，采用双边 → NL-Means 串联。理由：

- 双边单独用：0.png 烧满 30700 token、坐标死循环、0 个文字
- NLM 单独用：偏软，plane 标签 15→14
- 串联：双边打散块噪（保边）+ NLM 抹平颗粒（保细线）

**关键教训：更干净 ≠ 更准。** 档 7（轻量）实测 test2 只 4/6，把"扰流板"读成"挑流板"。文字准确性优先于画面干净。

自动体检 `analyze_image` 用原生分辨率切 4×760px 块，主指标为白色 8×8 块 std 中位数（**不能用缩略图**，缩图会把噪声平均掉），σ<0.8 直接不降噪。

### 6.3 画布

```python
def pick_size(w, h): return 1024 if max(w, h) <= 1024 else 2048
```

两条硬约束：

1. **pad 底色必须灰 127。** 白边与原图白背景融成一片，模型失去画布边界锚点，坐标乱飞。实测 plane.png 白底：167.6s / 24642 tok / 71.1KB，渲染近乎空白；改回灰 127：14.7s / 4161 tok / 11.4KB，字节级一致。
2. **必须 pad（等比扩充），不能拉伸。** 拉伸 1.39 倍后字形被扭曲，模型按扭曲的字重画，输出再压回也救不回来（实测 4/6，"扰流板"→"洗涤板"）。

### 6.4 切块

两条必须遵守的规则：

1. **块数按 `ceil(W/1024)` 定，然后均分**，不能按 984 逐块滑。否则最右列可能是 154px 的窄条，模型会在灰边里画 `#e5e5e5` 矩形。实测改均分后（4×4，1022×860）灰块消失。
2. **切点落在静线上**，避免把零件劈开。

撞 token 上限时：块 `finish_reason=length` 且递归深度 <2 → 劈 2×2 重跑；最小尺寸才升温重试。

### 6.5 后处理

顺序固定：**clip 裁切 → 群组烘焙 → 符号归零 → XML 清洗**。

| 步骤 | 作用 | 关键约束 |
|---|---|---|
| clip 裁切 | 每块限制在自己区域，防越界覆盖邻居 | 块内 transform 是相对自身之后的用户坐标系 |
| 群组烘焙 | 把 `<g>` 的 transform 下推到子元素，图元带绝对坐标 | 多层嵌套必须先烘焙，否则后续计算错 |
| XML 清洗 | 转义裸 `&`、去重复属性 | 重复属性会让 XML 非法、整图白页 |

**不做符号归零（2026-12-08 移除）**

v0.9.0 及以前有一层 `_norm_defs_use()`：把被 `<use>` 引用的 defs 符号原点归零，使 `translate(x y)` 等于"把符号放到 (x,y)"。该层已**整体删除**。

理由：它本质是在猜模型的意图。模型有两种写法——

- 符号定义在**绝对坐标**，use 裸用（`<use href="#x"/>`）→ 符号位置就是最终位置
- 符号定义在**原点**，use 带 `translate` → 需要归零

同一块里可能混用，一刀切归零必然误伤其中一种。该函数在维护期内被补了三次（加函数、加 circle/ellipse 分支、加裸 use 守卫），仍覆盖不全，并造成过零件整体飞出画布的事故。

实测对比（image210，2×3 同参数）：

| 区域 | 带归零 | 无归零 |
|---|---|---|
| 全图 | 5.66 | **5.20** |
| 右上（编号10/12） | 8.99 | **6.85** |
| 右中（编号11） | 8.11 | **7.17** |

（数字为与原图的边缘差异均值，越小越接近；逐块渲染对比见 `_stage/err3/cmp_with_without_norm.png`，编号11 的球头杆在旧版丢失、新版归位。）

**代价（明确接受）**：模型若"符号定义在绝对坐标 + 又用 translate 摆位"，零件会按 符号坐标+translate 偏移。这属模型写法问题，交由提示词层面约束，不在后处理里修补。见 8.1 L6。

**渲染空白时，第一步做 XML parse 校验，不要先怀疑模型。**

### 6.6 采样参数

| 参数 | 约束 |
|---|---|
| `t` | 默认 0，确定性 |
| `top_p` / `top_k` / `seed` | t=0 下无效 |
| `repetition_penalty` | **必须 = 1**，1.15 实测 token 涨 7 倍且 `Q` 变 `<` |

### 6.7 实时预览（边画边看）

模型本来就是流式的，实测吐字 **680~1050 字符/秒**（首字延迟 1.5~9 秒，随图密度和并行任务数变化）。"实时绘制中"这一层原先有三个串联的延迟，叠起来就成了"隔两秒蹦出一大块"——底下确实是真流，采样太粗，看着像假流。

| 环节 | 原值 | 现值 | 效果 |
|---|---|---|---|
| 服务端出中间稿的判据 | 满 400 字符（首版 800）才出一版，且挂在 1 秒一跳的看门狗里 | 独立快照循环，0.15 秒一跳、满 80 字符即出一版 | 出稿频率 0.5 版/秒 → 6.7 版/秒 |
| 前端取中间稿的间隔 | 2000 ms | 170 ms | 不再把中间稿压成 2 秒一帧 |
| 分块任务看不看得见"在画" | 看不见，只有"第 n/6 块"的进度，整块画完才贴上去 | 块还在长时就套上自己的裁剪+位移壳，与已完成块拼成"当前状态图" | 一屏大图不再一块一块跳 |

机制要点：

- `jobs._snapshot_loop()` 只负责"发现又有新字了"（每 0.15 秒扫一遍在途请求）；`xmlfix._partial_svg()` 把写了一半的输出截到最后一个 `>` 再补齐标签栈，得到可渲染的合法 SVG。判活（看门狗）仍是 1 秒一次——两件事混在一个循环里，就只能是 1 秒一版。
- 1x1（不切块）直接推这一版的整张 SVG。
- 分块时由 `pipeline` 注册 `LIVE_COMPOSE[tid]`：切块外壳 `_tile_shell()`（`clipPath` + `translate/scale`）只由切块几何决定，推理开始前就能算好；某块出字后把半成品套进外壳，`_compose_tiled()` 再把"已完成块 + 生长中块"拼成整图。`_tile_shell` 的 head/tail 与最终拼装**逐字节相同**，所以实时稿和成品的位置完全一致。
- 代价：一帧载荷是"当前整图"（密集图末段 150~170 KB），6.7 fps 下约 0.4 MB/s，**只适合局域网**。将来若要公网访问，必须改成增量协议（只推新增元素）。

实测（2026-12-08，2x2 / 1000×1000）：

| 指标 | 结果 |
|---|---|
| 帧数 | 1247 帧 / 259 秒 |
| 帧间隔 | 平均 0.21 s（p50 0.22、p90 0.35、最大 0.96） |
| 每帧 SVG 增量 | 平均 137 B，最大 958 B |
| 超过 3 KB 的突跳 | **0 次**（改动前每块完成即一次数 KB 整块突跳） |
| 1x1 路径 | 32 帧 / 4.6 秒，平均 158 字符一帧 |

调节旋钮：`config.py` 的 `LIVE_SNAP_EVERY`（默认 0.15）、`LIVE_SNAP_MIN`（默认 80），均可用同名环境变量覆盖；前端 `LIVE_POLL`（默认 170 ms）在 `frontend.py`。再快只会白烧 CPU——`_partial_svg` 每版都要重解析整稿（40 KB 约 6 ms/次），四块并行时是 27 次/秒。

### 6.8 流内早期判据与单块预算

既然输出是流式的，坏输出在头几秒就有形状。原先只有"字符数上限 + 总时长"两个滞后判据，代价是白等：

| 判据 | 触发条件 | 命中后 | 误判风险 |
|---|---|---|---|
| 退化复读 | 末尾 6000 字符里同一短 token 连续 ≥80 次；从 1200 字符起、每 400 字符查一次 | 立即掐断，按"没写完"处理 | 极低 |
| 坐标越界（新增） | 末尾 4000 字符里**坐标类属性**（d/x/y/cx/points/transform…）的最大坐标 > 画布 × 3 | 立即掐断 | 低：只扫坐标类属性，正文里的图号、尺寸标注（"12000"）不参与；画布取模型自己声明的 viewBox，写 2048 就按 2048 算 |
| 重复次数（新增，最快） | 末尾 4000 字符里**同一个元素**出现 ≥ `DUP_MAX_REPEAT`（40）次 | 立即掐断 | 低：正常图峰值 1~21 次（齿轮齿、螺栓阵列靠 translate 算不同元素），坏输出 99~121 次，40 落在中间 |
| 空转（新增，主力） | 末尾 4000 字符里元素 ≥16 个，但**唯一元素 ≤3 个**，连续 4 个窗口（约 8000 字符 / 9 秒） | 掐断 | 极低：正常图一个 4000 字符窗口有 25~60 个不同元素 |
| 单块预算（1x1） | 输出 ≥ `SINGLE_CAP`（**21000** 字符）且结尾 60 个 delta 里没有 `</svg>` | 掐断 → 降级 2x2 | 低：线上 37 条 1x1 成功记录里最大 20096 字符，21000 不误伤；白跑从 34 秒压到 24 秒 |
| 块内预算（新增） | 分块时单块输出 ≥ `TILE_CAP`（27600 字符）且未收尾 | 掐断 → 按现有逻辑对半重切 | 中：与 `finish=length` 的处置完全一致，只是早约 60 秒 |

**空转判据为什么是主力**：流里的坏输出不是"少写了几笔"，而是**一模一样地重画**。翻了 24 份 12-07 的原始流（其中 5 份是跑到 8~9 万字符才被 `length` 收尾的），形态高度一致：

| 样本 | 症状 | 多久暴露（`DUP_MAX_REPEAT=40` 后） |
|---|---|---|
| 144128 | `use href="#bolt"` 被引用 **1341 次** | 6000 字符 / 7 s |
| 145710 | 同一个 `<path d="M425 886 475 864 475 899"/>` 出现 **398 次** | 8000 字符 / 9 s |
| 164848 | `M220 800 220 800 220 800Z`（三点重合，画不出东西）重复 91 次 | **4000 字符 / 4.5 s** |
| 144843 | 同一条 path 重复 37 次 | 8000 字符 / 9 s |
| 145248 | 同上，前 12000 字符正常，之后塌掉 | 14000 字符 / 16 s |

短 token 的复读判据（`0 0 0 0...`）在这 5 份上一次都没响——因为重复的是**完整元素**，元素之间夹着别的属性，token 序列被打断了。空转判据看的是元素身份（标签 + 全部属性归一化），所以能直接抓住。

**误报验证**（这是能不能上线的关键）：

| 输入 | 结果 |
|---|---|
| 6 份正常收尾的原始流（24k~63k 字符） | 全部通过，包括一份中途连喷 122 个相同 path、随后自己恢复的（`OK_141640`） |
| 3 份线上成品（`_smoke` / `_new_2x2` / 40k~49k） | 全部通过 |
| 唯一命中的 `OK_142948` | 它把同一对 path 重复了整整 26000 字符，本身就是坏的 |

判据开销 **0.127 ms/次**（每 2000 字符一次，约每 2.3 秒），CPU 占用 0.01%。

**顺带发现的"假成品"**：`OK_142948` 是**写出了 `</svg>`** 的，`finish=stop`，现有链路会把它当成功收下——但它的后 80% 是同一对 path 在空转。这类输出不影响"能不能打开"，却直接对应"多画/重复"的观感。修法已在位（同一条判据），只是它恰好没触发够 4 个窗口。

**为什么块内预算最值钱**：分块时一块发病，以前要等 `finish=length`——那是把 30700 token（约 8 万字符、90 秒以上）全喷完才认输，然后再对半重切一遍。1024 视口实测出字约 **880 字符/秒**（和别的任务抢卡时约 530），27600 字符 ≈ 31 秒就够判断。

**实测对比**（1000×1000 密集图纸，强制 2x2 以复现"块内失控"）：

| 版本 | 块数 | 总耗时 | 备注 |
|---|---|---|---|
| 改前 | 7 | **259.0 s** | 1 块跑到 `length`（8 万字符）才重切 |
| 改后① | 10 | **69.5 s** | 2 块在 27600 字符被掐、早重切 |
| 改后② | 13 | **76.6 s** | 3 块被掐；重切更碎，接缝更多 |

即：**同样的图，从 4 分多钟压到 70~77 秒**。代价是要接受"块被掐得更早 → 重切更碎"这个方向，块数与接缝会随图纸密度上升；若某类图纸明显变差，把 `TILE_CAP` 调回 40000~45000 即可退回"跑满再重切"。

调节旋钮：`SINGLE_CAP`（21000，退回旧行为设 30000）、`TILE_CAP`、`LOOP_CHECK_FROM`、`LOOP_CHECK_EVERY`、`WILD_K`、`WILD_WINDOW`、`DUP_MAX_REPEAT`（同一元素重复到几次就掐，0=关）、`DUP_RUN`（稀疏空转连续几窗）、`DUP_WINDOW`、`DUP_EVERY`、`DUP_TOTAL_MIN`、`DUP_UNIQ_MAX`，均在 `config.py`，同名环境变量可覆盖。

### 6.9 切缝可视化与两个区域的显示一致性

**为什么要有这个**：跨缝丢件（image45 中间那个长条零件整个消失）的根源是切点正好穿过零件，
而以前切点只出现在一行日志里，图上完全看不见——用户没法核，排查只能靠猜。

**切缝从哪来**：每块的 `<clipPath><rect>` 就是它真正占的那一格，相邻两格的分界就是缝。
`run_tiled` 在拼装完、烘焙前把这些 rect 反推成 `cuts = {x:[...], y:[...], w, h, n}`，
随结果返回（`/api/svg` 的 JSON 里；`/api/gen` 同步接口只回 SVG 本体）。历史记录里也存一份，
重新打开旧结果仍能画线。

**怎么显示**：

- 结果块工具栏新增「切缝」按钮；**有分块时默认亮起**，可一键关掉。
- 线画在 `#vseam` 这一层（铺满整个舞台、`pointer-events:none`），红虚线 + 白色垫底，
  在任何底图上都能看清。因为原图和结果共用同一个舞台，**原图块和结果块看到的是同一条线**。
- 细分块（对半重切）产生的缝一并画出，所以块切得越碎、线越密——这本身就是"这块装不下"的直观证据。

**两个区域的显示一致性**（截图里曾出现左边原图铺满、右边结果只有 47%）：

| 位置 | 原来 | 现在 |
|---|---|---|
| 结果块"自适应" | `vz = min(1, cw/vW, ch/vH)`——只缩不放 | `vz = min(cw/vW, ch/vH)`，与原图块同一条 contain 规则，等比铺满 |
| 1x1 实时预览的画布比例 | 直接用模型写的 1024 方画布 | 按 `pad_box` 裁掉内容外留白再显示，比例与原图一致 |

第二条是关键：1x1 送进去的是"内容居中、补成方形"的图，模型也画一张方画布回来；
横图（如 1600×1272）在方画布里本来就带上下留白，前端若按方画布显示，
就会比左边原图小一圈。现在服务端把内容框（`box`）跟中间稿一起推给前端，
前端直接拿它当 `viewBox`——实时稿和原图同比例、同尺寸。

分块模式不受影响：它的画布本来就是原图尺寸（×放大倍率），比例天然一致。

---

## 7 运行维护

### 7.1 巡检清单

| 频次 | 检查项 | 命令 / 判据 |
|---|---|---|
| 每日 | 服务状态 | `systemctl is-active unlimited-svg-vllm unlimited-svg-web` → 均 `active` |
| 每日 | 健康检查 | `curl 127.0.0.1:9040/health` → 200 |
| 每日 | 显存 | `nvidia-smi`，期望 used ≈ 20.1 GB，温度 < 60 °C |
| 每周 | 磁盘 | `df -h /opt`，历史 400 条自动 GC |
| 变更前 | 备份 | 保存 `web_vllm.py` 与 `unlimited_svg/` 各文件的 md5 |
| 变更后 | 冒烟 | 跑一次真实图，确认出图且结构正确 |

### 7.2 变更流程

1. 本地改，`ast.parse` 自检。
2. `tools/push.py` 上传，核对本地/远端 md5 一致。
3. `systemctl restart unlimited-svg-web`。
4. 复验一次真实任务，检查 `web.log` 有无异常行。
5. 记录变更内容与 md5，纳入版本记录。

**红线**：

- 一次只改一处逻辑，便于定位回退
- 不要用 heredoc 直接改远端文件（历史上曾因尾逗号把 `web_vllm.py` 清空，靠 file-history 恢复）
- 改了包内任一模块都要**整包推送**，不要只 `push.py` 那一个文件：模块间互相 import，混着旧版会出现在本地测不出来、线上才炸的组合
- 不要为单张图调坐标、加特判——那是拟合，换图即失效

### 7.3 故障处理

| 现象 | 原因 | 处置 |
|---|---|---|
| 页面打不开，`/health` 不通 | web 进程未起或端口占用 | `systemctl status unlimited-svg-web`；`ss -lntp \| grep 9040` |
| `/health` 显示 `vllm: down` | vLLM 仍在编译 cudagraph（首次 2~4 分钟）或崩溃 | 等；或 `tail logs/vllm.log` 看是否 OOM |
| 生成很慢但 GPU 利用率 0% | 请求没到 vLLM，卡在 web 侧预处理/排队 | 看 `web.log` 是否有「合并完成」前的阻塞 |
| 结果整图空白 | XML 非法（重复属性、裸 `&`、未自闭合） | 先 parse 校验 SVG，再查 `_dedup_attrs` / `_sanitize_xml` |
| 零件整体偏到左上角 | 模型把符号定义在原点却用裸 use，或反之 | 查 `logs/raw/` 原文的 use 写法；属模型输出端问题，见 8.1 L6 |
| 某个零件消失 | use 摆位超出块画布被裁 | 查 `logs/raw/` 原文中的 translate 值 |
| 右下角灰块 | 窄条块诱发模型填色 | 确认块数是均分而非按 984 滑 |
| 卡住不动、按钮无反应 | busy 锁死 | 前端 20 s 自动解锁；否则刷新页面（`localStorage['svg_job']` 可恢复） |
| 显存不释放 | EngineCore 子进程残留 | `systemctl restart unlimited-svg-vllm`（`KillMode=mixed` 会整组回收） |
| 服务启动即失败、日志无新增 | 触及 start-limit | `systemctl reset-failed` 后重启 |

### 7.4 备份与回滚

| 对象 | 方式 |
|---|---|
| `web_vllm.py` + `unlimited_svg/` | 发布前记录全部 md5；回滚即解包上一版并重启 |
| 模型制品 | `models/Unlimited-SVG` 目录完整保留，不随代码发布变动 |
| 历史结果 | `history/` 内 `<id>.svg` + `<id>.src.png` + `<id>.json` 三件套 |
| 服务单元 | `service/*.service` 与 `/etc/systemd/system/` 内副本一致 |

### 7.5 安全与暴露面

1. **无鉴权**：`unlimited-svg-web` 监听 `0.0.0.0:9040`，局域网内任意主机可直接上传并占用算力。
2. 处置建议：加 `api_key` 校验；或改 `127.0.0.1` 仅本机访问；或由宿主防火墙限定来源网段。
3. vLLM 已限制在 `127.0.0.1:10000`，外部无法直连，无需额外处理。

---

## 8 已知限制与后续规划

### 8.1 已知限制

| 编号 | 限制 | 影响 |
|---|---|---|
| L1 | 单机单卡单模型，无多卡、无抢占 | 并发超 4 路即排队；换模型需重启 |
| L2 | token 上限 32768 为硬顶 | 单块内容过多必截断，只能靠切块 |
| L3 | encoder 只认 1024×1024 | 传 2048 实际是"pad 到 2048 再缩回 1024" |
| L4 | 几何精度受模型规模限制 | 细节歪斜不可通过后处理修正 |
| L5 | 切块边界处模型会多画或错摆同类工件 | 服务端无法可靠判定"哪个 use 是多的"，见附录 C |
| L6 | 已移除符号归零，不再修补模型的 use 摆位语义 | 模型若"符号定义在绝对坐标 + translate 摆位"同时出现，零件会偏移；由提示词约束，不在后处理修补 |
| L7 | 历史中被错误归零的旧 SVG 未回洗 | 仅影响历史回看，新任务正常 |
| L8 | 服务无鉴权 | 见 7.5 |

### 8.2 后续规划

| 优先级 | 事项 | 判据 |
|---|---|---|
| 高 | 补系统提示约束（当前仅 `<image> SVG:` 五个字符） | 小样本实测，切块边界多画现象下降 |
| 高 | 统计切块边界问题的复现率 | 10~20 张同类图，能稳定复现才考虑通用规则 |
| 中 | 启用 `api_key`，收敛局域网暴露面 | 无鉴权请求被拒 |
| 中 | 历史 SVG 逆归零批量回洗 | 老任务回看位置正确 |
| 低 | `_dedup_attrs` 旧定义清理 | 无死代码 |
| 低 | 评估"同一符号裸 use / 带摆位 use 混用"的通用检测规则 | 样本验证误伤率 |

---

## 附录 A 实施与变更时间线

| 日期 | 事件 | 结果 |
|---|---|---|
| 2026-12-04 | WSL 实例部署 Transformers 路线 | 跑通；权重缺 safetensors metadata，用 `fix_meta.py` 补 |
| 2026-12-04 | vLLM 路线打通（CUTLASS MoE JIT） | `MAX_JOBS=1` + 补链接路径后成功 |
| 2026-12-04 | 网页服务上线 9040 | 首图生成 |
| 2026-12-05 | 预处理定版（双边→NLM 串联） | 三图一次通过 |
| 2026-12-05 | 画布定版（自适应 + 灰 127） | 白底崩溃问题解决 |
| 2026-12-05 | 切块改为按 1024 原生像素 | 4090×3438 从 485s/爆顶降到 63s/18858 tok |
| 2026-12-05 | 前端成型（进度/异步/历史/批量/API） | — |
| 2026-12-07 | systemd 服务化 | 两个单元常驻，开机自启 |
| 2026-12-07 | 符号归零加入 `placed` 守卫 | 线上复验通过，零件归位 |
| 2026-12-08 | image210 切块边界多画工件排查 | 定位为模型输出端问题，不改后处理 |
| 2026-12-08 | 移除 `_norm_defs_use` 符号归零层（源码整理） | 同图差异 5.66→5.20，编号11 球头归位；源码 5273→5182 行 |
| 2026-12-08 | 本手册 v1.0.0 发布 | — |

## 附录 B 关键常数速查

| 项 | 值 |
|---|---|
| 显卡 / 显存 | RTX 5090 Laptop / 24,463 MiB |
| 常驻显存 | 约 20,120 MiB |
| 权重（BF16） | 约 6.2 GB |
| token 硬顶 | 32,768 |
| 画布 | 1024 / 2048，pad 灰 127 |
| 切块 | `TILE_NATIVE=1024`，`d=20`，`s=984`，`st=1024` |
| 单块预算 | `SINGLE_CAP=45000` |
| 默认降噪 | 档 6：`bilateral(5,25,25)` → `NLM(8,10,7,21)` |
| 采样 | `t=0`，`repetition_penalty=1` |
| vLLM | `--gpu-memory-utilization 0.8`，`--max-num-seqs 4`，`--max-model-len 32768` |
| 端口 | web `9040`，vLLM `127.0.0.1:10000` |

---

## 附录 C 专题：切块边界多画工件（image210）

### C.1 现象

任务 `tmxd2w6cin725`（2×3 切块）。右上 `t660x0` 块内模型输出了 **4 个 bracket use**，而该区域图纸只有 **3 个工件**：一个叠在编号12，一个飞出画布被裁。

### C.2 证据

用"逐个只保留一个 use → 渲染 → 与全删版做像素差"隔离测得（原图 1249×1600 坐标）：

| 编号 | 写法 | 实际落点 | 状态 |
|---|---|---|---|
| use0 | `<use href="#upper-bracket"/>` | (795,89)–(863,275)，编号10 | 正确 |
| use1 | `upper` + `translate(0 360)` | (795,368)–(863,554)，编号12 | 与 use2 重叠 |
| use2 | `<use href="#lower-bracket"/>` | (805,429)–(874,615)，编号12 | 与 use1 重叠 |
| use3 | `lower` + `translate(1024 -5)` | 差分 bbox 为空 | 飞出画布被裁 |

符号定义位置：`upper` 球头 (445,214)、`lower` 球头 (459,653)，相差 439px —— 所以 `lower` 一旦裸用，必然贴到编号12。

### C.3 已排除的怀疑

| 怀疑点 | 结论 | 依据 |
|---|---|---|
| 整体错位 / 缩放不对 | 排除 | 全局平移互相关最优值 = (0,0)，四象限一致 |
| 群组烘焙引入重复 | 排除 | 渲染原始块与烘焙后逐像素对比，两边都只有 1 个球头 |
| 符号归零误伤 | 已单独修复 | v0.9.0 的 `placed` 守卫 |

### C.4 性质与结论

模型在同一块内混用了两种 use 语义：裸 use（符号自带绝对坐标）与带摆位 use（符号在原点），且 `translate(1024 -5)` 的 1024 是块宽级位移，加在 x=459 上必然超出 1720 画布。

**这是模型输出端错误。服务端不知道哪个 use 是对的、该删哪个、该挪到哪，无法可靠修复。** 任何按具体坐标摆正的做法都是拟合单张图，换图即失效，已明确禁行（见 7.2 红线）。

处置方向见 8.2。完整排查记录见 `.workbuddy/memory/2026-12-07.md` 与 `2026-12-08.md`。
