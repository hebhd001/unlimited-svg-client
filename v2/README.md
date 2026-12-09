# Unlimited-SVG 2.0.0（内容感知切分）

端口 **9030**，与 1.0.0 的 9040 并存、共用同一个 vLLM。同一张图可以两边同时跑。

## 它和 1.0.0 差在哪

1.0.0 先按格宽铺方格，再把切点挪到"墨量最低的那一行/列"——它不知道墨是什么，
一条缝穿过阀门符号只碰几十个像素，投影上看几乎免费，可符号就是被劈了。

2.0.0 先认墨迹再定价：图框 0 / 闭合符号 10 / 小图元 6 / 开放长线 1，然后找
"穿墨最少 + 不从符号外接框里穿过"的位置。块数不变，只挪位置。

## 目录

```
v2/
├── unlimited_svg2/
│   ├── seg.py        内容感知切点（L1）
│   ├── symbols.py    图内符号复用检测（L2，只记日志）
│   ├── bridge.py     运行时把 pipeline.quiet_cuts 换成 seg 的实现
│   ├── server.py     9030 的 HTTP 层（继承 1.0.0 的全部路由）
│   └── frontend.py   复用 1.0.0 整页 + 注入右上角诊断浮层
├── web_v2.py         入口
└── service/
    ├── run_web_v2.sh
    └── unlimited-svg-web-v2.service
```

## 部署

```bash
# 1. 建目录（只需一次）
sudo mkdir -p /opt/unlimited-svg-v2/logs && sudo chown -R euler:euler /opt/unlimited-svg-v2

# 2. 推包并解压
python tools/push.py dist/unlimited-svg-v2-deploy.tar.gz /tmp/unlimited-svg-v2.tar.gz
cd /opt/unlimited-svg-v2 && tar -xzf /tmp/unlimited-svg-v2.tar.gz

# 3. 软链复用 1.0.0 的包与解释器
ln -sfn /opt/unlimited-svg-vllm/unlimited_svg ./unlimited_svg
ln -sfn /opt/unlimited-svg-vllm/venv ./venv

# 4. 装服务
sudo cp service/unlimited-svg-web-v2.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now unlimited-svg-web-v2

# 5. 验证
curl -s http://127.0.0.1:9030/health
```

## 开关（环境变量）

| 变量 | 默认 | 作用 |
|---|---|---|
| `PORT` | 9030 | 端口 |
| `SEG` | 1 | 0 = 退回 1.0.0 的 quiet_cuts（回滚用） |
| `SEG_WIN` | 0.18 | 切点搜索窗口，占格宽的比例 |
| `SYM` | 1 | 符号复用检测，只记日志 |
| `SHUNT` | 0 | L3 生成分流，未实现，别开 |
| `TILE_WORKERS` | 2 | 与 9040 共用一张卡，别开满 |

## 看效果

- 页面右上角浮层：网格、切断闭合符号数、符号复用率、分析耗时（3 秒刷新）。
- `/api/seg`：同上数据的 JSON。
- 日志 `logs/v2.log` 里每次切块有一行：

```
[v2] 内容感知切点 2x3  切断 闭合3 小图元0 长线0 | 压墨 817px | 连通域 167 | 0.194s
[v2] 符号复用：8 类 / 23 个实例，复用率 41.7%（图元 36 个）| 0.001s
```
