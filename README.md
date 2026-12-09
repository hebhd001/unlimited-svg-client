# Unlimited-SVG 本地方案

把线稿、工程图、扫描件转成 SVG 的本地服务。模型 `Unlimited-SVG`（DeepSeek-OCR 底座 + SVG 微调，3B MoE）跑在 RTX 5090 Laptop 上，vLLM 推理，自带网页界面。

---

## 快速开始

| 项目 | 值 |
|---|---|
| 网页入口 | http://192.168.1.99:9040 |
| 远端主机 | 192.168.1.99（WSL2 / openEuler 24.03） |
| vLLM 端口 | 33010 |
| 部署目录 | `/opt/unlimited-svg-vllm/` |
| systemd 单元 | `unlimited-svg-vllm`、`unlimited-svg-web` |

健康检查：

```bash
curl -s -o /dev/null -w '%{http_code}\n' http://192.168.1.99:9040/health
```

---

## 处理链路（一图流）

```
上传图片
  → 体检 analyze_image（自动决定要不要降噪）
  → 降噪 档位6：bilateral(5,25,25) → NLM(h=8,hColor=10,7,21)
  → 自适应画布 pick_size：长边 ≤1024 用 1024，否则 2048，pad 底色灰 127
  → 放大 2×（默认 `up=2`，Lanczos；整图先放大再切，输出画布也是 2 倍）
  → 切块 每块 1024 视口（= 原图 512px），可 1024/768/512/256，从左上角按块尺寸步进，
         尾部余块不足 1/3 格时并回前一块（避免 155×101 的窄条画出灰块）
  → 4 路并发推理（t=0，确定性；`MAX_SEQS`/`TILE_WORKERS` 可降 2/1；上下文 16384）
  → 合并：clip 裁切 + 群组烘焙 + defs 符号归零
  → 输出 SVG（1720×2202 之类的合并画布；2× 下为原图的 2 倍）
```

细节规格见手册第 6 章 [`docs/Unlimited-SVG-部署与运行管理手册-v1.4.0.md`](docs/Unlimited-SVG-部署与运行管理手册-v1.4.0.md)。

---

## 代码结构

后端按职责拆成包，依赖单向、无循环。改代码前先确认改动落在哪一层，不要跨层。

```
web_vllm.py              入口兼容壳（重新导出旧名字 + 启动），66 行
unlimited_svg/
  config.py              配置常量，唯一的参数来源（全部 env 在这里读）
  state.py               进程内共享状态（PROGRESS/CANCEL/LIVE…）+ 锁 + 异常
  svgutil.py             SVG 通用工具：画布、path 几何、闭合、去复读
  tiling.py              静默切分、切块、跨块缝合
  baking.py              坐标烘焙（改数字，不加 transform）
  xmlfix.py              XML 清洗与修复（去复读→闭合→去重属性→转义→viewBox）
  imaging.py             图像预处理：降噪、裁白、缩放、预览、对比图
  jobs.py                任务生命周期：登记、取消、看门狗
  llm.py                 vLLM 流式调用、退化截断、超时
  pipeline.py            推理编排：run_single（整图）/ run_tiled（切块）
  history.py             历史任务落盘、列表、打包下载（SVG + 同名原图成对）
  frontend.py            前端组装：把 web/ 三件内联成整页（不含模板逻辑）
  web/                   前端源码，三件套
    index.html           页面骨架（双击可直开，相对路径引 css/js）
    app.css              样式，390 行
    app.js               交互逻辑，1409 行
  server.py              HTTP 路由 + 进程入口
```

依赖方向：`server → pipeline → {llm, tiling, baking, xmlfix, imaging} → {svgutil, config}`。
`state` 可被任意层引用；`jobs` 只依赖 `state` 与 `xmlfix`。

改完之后必须跑下面这条，它会用字节码检查每个函数的全局名是否真的解析得到——
单文件时代漏一个 `import re` 会立刻炸，拆包之后只会在进入某条分支时才炸：

```bash
python tools/check_globals.py
```

## 关键文件

| 文件 | 说明 |
|---|---|
| `web_vllm.py` | 入口兼容壳，保留 `python web_vllm.py` 启动方式 |
| `unlimited_svg/` | 后端实现（见上） |
| `unlimited_svg/web/` | 前端源码三件套（`index.html` / `app.css` / `app.js`），改前端只改这里 |
| `service/unlimited-svg-*.service` | systemd 单元定义 |
| `service/run_*.sh` | 服务启动脚本 |
| `tools/rssh.py` | 远端执行（需 `RS_PORT=33010`） |
| `tools/push.py` | 上传到远端（base64 + md5 自检，SFTP 不可靠时的替代） |
| `tools/render.py` | 本地把 SVG 渲染成 PNG（比对用） |
| `input/` | 测试素材 |
| `_stage/` | 实验与排查产物（可清理） |

---

## 文档地图

| 文档 | 内容 |
|---|---|
| `VERSION` / [`docs/VERSION.md`](docs/VERSION.md) | **产品版本**（代码行为口径）。当前 **1.0.0**（冻结基线），2.0.0 = 内容感知切分 L1/L2/L3 |
| [`docs/Unlimited-SVG-部署与运行管理手册-v1.4.0.md`](docs/Unlimited-SVG-部署与运行管理手册-v1.4.0.md) | **唯一权威手册**：架构、版本基线、部署、资源、处理链路、性能、运维、限制 |
| [`docs/CHANGELOG.md`](docs/CHANGELOG.md) | 文档版本规则、版本清单、归档说明 |
| `docs/_archive/` | 被取代的旧文档，只读追溯（含原始部署清单） |
| `.workbuddy/memory/2026-12-0*.md` | 逐日工作日志（过程细节，不搬运） |

> 9 个 `对比-*.html` 与 `显存占用说明.html` 是当时的实验报告页，内容已提炼进 `docs/02`。
> **它们用相对路径 `_stage/xxx.png` 引用图片，移动会让整页断图**，所以保留在根目录，不要归档。

---

## 当前状态（2026-12-09）

- **产品版本 1.0.0**（已冻结，`docs/_release/` 有源码快照 + md5 清单）：固定方格切块
  + 逐块推理这一代。下一版 2.0.0 做内容感知切分（L1 沟槽切 / L2 符号库 / L3 分流），
  计划与验收指标见 [`docs/VERSION.md`](docs/VERSION.md)。
- 服务正常：两个 systemd 单元 `active`，`/health` 200，页面 200。
- 显存常态占用 **约 12.1GB / 4 路**（权重 6.24 + KV 池 5.0 + 激活 0.6）；KV 池由 `--kv-cache-memory-bytes 5G` 钉死，
  不再按 `--gpu-memory-utilization` 比例吃满（旧口径 20.1GB）。小卡改 `MAX_SEQS=1 KV_MEM=2G` → 9.7GB。
  空闲利用率 0%、功耗 5W。
- 源码已拆包：5182 行单文件 → `unlimited_svg/` 13 个模块 + 66 行兼容入口，依赖单向无环。15 个文件 md5 与线上一致，线上复跑正常。
- 已移除模型输出后的 `_norm_defs_use` 符号归零层，同图复跑差异 5.66→5.20，编号11 球头归位。代价见手册 8.1 L6。
- 已知问题：切块边界处模型会多画或错摆同类工件，属模型输出端。详见手册 8.1 L5 与附录 C。
- 环境注意：开发机未装 opencv/numpy，降噪与噪声体检会走降级分支；线上（cv2 5.1.0 / numpy 2.3.5）不受影响。
