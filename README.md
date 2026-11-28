# 专色补墨 API

印刷师把专色墨多倒了一色，需要用手边**整包**墨把这杯补到精确配比且不溢杯。
本服务用 FastAPI 提供补墨 API，SQLite 保存每杯的配料、包装库存与实倒记录。

## 业务规则

- 一杯录入 **2～4 色**：正整数配比、各色杯中现有重量（整克）、杯容量（**上限 30000 克**）。
- 每色登记 **至多 6 种整包规格**：单包净重（正整数克）与余包数。
- **只能加整包**，要求补完后各色重量严格落在配比上，且总重不超过杯容量。
- 在所有可行补法中返回**总加入重量最轻**的方案，按颜色和规格列出各加几包。
- 无可行解时返回 `status=no_solution`，提示“这杯无法补调”。
- 实倒回报：填回报号与各规格实际倒入包数；杯中重量与余包数一起更新，
  **补不回配比也照实记录**。
  - 同号同内容重送：只记一次（幂等，返回 `duplicate`）。
  - 同号换内容：退回（HTTP 409）。
  - 颜色/规格不存在：422；倒入数超过余包数：409。
- 计算补法期间照常接收实倒回报；出结果前若已有新的实倒入账（版本号变化），
  不返回可能过期的方案，只返回 `status=stale` 提示按现状重查。

## 求解算法

设配比 `r_i`、现状重量 `w_i`、容量 `C`，补完后存在整数 `k ≥ 1` 使每色重量为
`r_i·k`，且 `k·Σr_i ≤ C`。每色需加入 `r_i·k − w_i` 克，由该色整包在余包数内凑出。

1. 由现状重量与容量确定 `k` 的枚举区间 `[k_min, k_max]`。
2. 对每色做一次**有界背包**（二进制拆分 + 0/1 背包），得到可加入整克重量集合及 parent 链。
3. 从 `k_min` 起枚举，第一个每色需加量均可达的 `k` 即最优——
   因为总加入量 `k·Σr_i − Σw_i` 随 `k` 单调递增，首个可行 `k` 必然最轻。
4. 经 parent 链还原每个规格各加几包。

## 目录结构

```
app/
  main.py       FastAPI 路由（开杯/补调/实倒/查询）
  solver.py     最轻补法求解器（有界背包 + k 枚举）
  database.py   SQLite 建表与持久化
  schemas.py    Pydantic 模型与录入校验
tests/          pytest 测试（求解器穷举交叉验证 + API 全流程）
Dockerfile
docker-compose.yml
```

## 用 Docker Compose 启动

```bash
docker compose up --build
# 服务监听 http://localhost:8000
```

SQLite 数据保存在命名卷 `ink-data`（容器内 `/app/data/ink.db`）。

## 本地直接运行（无 Docker 时）

```bash
python3 -m venv --without-pip .venv
.venv/bin/python -m pip install -r requirements.txt -r requirements-dev.txt
.venv/bin/uvicorn app.main:app --reload
```

## 在 /docs 试走

浏览器打开 <http://localhost:8000/docs>（访问 `/` 会自动跳转），按下面顺序试：

### 1. 开杯 `POST /cups`

```json
{
  "capacity": 300,
  "colors": [
    {"name": "青", "ratio": 1, "weight": 10,
     "packages": [{"net_weight": 50, "remaining": 4}, {"net_weight": 2, "remaining": 6}]},
    {"name": "品红", "ratio": 1, "weight": 7,
     "packages": [{"net_weight": 30, "remaining": 5}, {"net_weight": 5, "remaining": 8}]}
  ]
}
```

### 2. 求补法 `GET /cups/{cup_id}/correction`

上例返回最轻补法：`k=12`，青加 2 克包 1 包、品红加 5 克包 1 包，共加 7 克。
`status` 可能为 `ok` / `no_solution` / `stale`。

### 3. 报实倒 `POST /cups/{cup_id}/pours`

```json
{
  "report_no": "R-001",
  "lines": [
    {"color": "青", "net_weight": 2, "packages": 1},
    {"color": "品红", "net_weight": 5, "packages": 2}
  ]
}
```

返回 `accepted` 并带更新后的杯中现状；再 `GET /cups/{cup_id}/correction`
即按新现状重算。用同一 `report_no` 重发相同内容得到 `duplicate`，改包数重发得到 409。

### 4. 查账 `GET /cups/{cup_id}/pours`、`GET /cups/{cup_id}`

## 测试

```bash
.venv/bin/python -m pytest
```

包含 60 组小算例的求解器/暴力穷举交叉验证、无解/库存边界/空杯规则，
以及 API 的幂等、换内容退回、超库存拒绝、stale 并发等端到端用例。
