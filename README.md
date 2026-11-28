# 专色补墨 API

印刷师把专色墨多倒了一色，需要用手边**整包**墨把这杯补到精确配比且不溢杯。
本服务用 FastAPI 提供补墨 API，SQLite 保存每杯的配料、包装库存、实倒记录与取样记录。
印刷师还可以登记从搅匀的墨里舀出的试印小样，取样后杯中余量按精确分数保存，
补法求解照常可用。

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
- **取样登记**：填取样单号与舀出的整克数，克数须**大于零并小于杯中总重**。
  - 按入账时各色的重量占比扣减：各色余量 = 原重量 × (总重 − 舀出) / 总重，
    余量以**精确分数**保存（最简分数，不取整）。
  - 再次取样按新的余量重新分摊；实倒则在分数余量上加上整包克数并扣对应余包。
  - 同号同内容重送：只记一次（幂等，返回 `duplicate`）；同号换内容：退回（409）。
  - 克数不合法（≤0 或非整数）：422；不小于总重：409。**登记被退回时原账不动**。
- 杯详情与补法明细都给出**精确重量**：整数保持原 JSON 数字格式，
  分数以字符串 `"分子/分母"`（最简）输出，例如 `"160/17"`。
- 计算补法期间照常接收实倒与取样入账；出结果前若杯账已有更新（版本号变化），
  不返回可能过期的方案，只返回 `status=stale` 提示按现状重查。

## 求解算法

设配比 `r_i`、现状重量 `w_i`、容量 `C`。未取样时重量都是整克；取样后 `w_i`
为精确分数。补完后存在正有理数 `k` 使每色重量为 `r_i·k`，且 `k·Σr_i ≤ C`。
每色需加入 `r_i·k − w_i` 克，必须是非负整数，由该色整包在余包数内凑出。

1. 把各色重量通分，公分母为 `D`（各分母的最小公倍数，未取样时 `D=1`）。
   令 `K = D·k`，则 `K` 为整数且 `r_i·K ≡ D·w_i (mod D)`——即 `k` 以 `1/D`
   步进；`D=1` 时退化为整数 `k`，与取样前完全一致。
2. 对每色做一次**有界背包**（二进制拆分 + 0/1 背包），得到可加入整克重量集合及 parent 链。
3. 总加入量 `(K·Σr_i − Σ(D·w_i)) / D` 随 `K` 单调递增，首个可行 `K` 必然最轻。
   为避免在大区间上盲扫，从**可达加入量最少的颜色**反推候选 `K` 并升序检查。
4. 经 parent 链还原每个规格各加几包。

## 目录结构

```
app/
  main.py       FastAPI 路由（开杯/补调/实倒/取样/查询）
  solver.py     最轻补法求解器（有界背包 + 分数 k 格点枚举）
  database.py   SQLite 建表与持久化（重量按分子/分母存精确分数）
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
    {"name": "品红", "ratio": 1, "weight": 6,
     "packages": [{"net_weight": 30, "remaining": 5}, {"net_weight": 3, "remaining": 8}]}
  ]
}
```

### 2. 求补法 `GET /cups/{cup_id}/correction`

上例返回最轻补法：`k=12`，青加 2 克包 1 包、品红加 3 克包 2 包，共加 8 克。
`status` 可能为 `ok` / `no_solution` / `stale`。

### 3. 取样 `POST /cups/{cup_id}/samples`

```json
{"sample_no": "S-001", "grams": 4}
```

总重 16 克，各色按占比扣 12/16：青余 `15/2`、品红余 `9/2`，杯详情中重量
以精确分数 `"15/2"`、`"9/2"` 展示，总重 `12` 仍为整数格式。
再查 `GET /cups/{cup_id}/correction` 得分数补法：`k="15/2"`，品红加 3 克包 1 包，
共加 3 克。

### 4. 报实倒 `POST /cups/{cup_id}/pours`

```json
{
  "report_no": "R-001",
  "lines": [
    {"color": "品红", "net_weight": 3, "packages": 1}
  ]
}
```

返回 `accepted`：品红余量 `9/2 + 3 = 15/2`，3 克包余包 8→7。
再 `GET /cups/{cup_id}/correction`：`k="15/2"`、加入 0 克——已在配比上，无需加墨。
用同一 `report_no` 重发相同内容得到 `duplicate`，改包数重发得到 409。

### 5. 查账 `GET /cups/{cup_id}`、`GET /cups/{cup_id}/samples`、`GET /cups/{cup_id}/pours`

杯详情含精确重量、总重与库存；取样账列出每单的舀出克数、入账前总重与各色余量。

## 测试

```bash
.venv/bin/python -m pytest
```

包含 60 组整克小算例与 40 组分数重量算例的求解器/暴力穷举交叉验证、
无解/库存边界/空杯规则、分数 k 与混合分母算例，以及 API 的幂等、换内容退回、
超库存拒绝、取样占比扣减、退回保账、取样后补调、stale 并发等端到端用例。
