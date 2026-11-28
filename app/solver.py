"""补墨求解器（支持取样后的分数重量）。

问题建模
========
设颜色 i 的目标配比为 r_i（正整数），杯中现有重量 w_i（非负有理数，取样后
可能出现分数），杯容量 C。每色有若干整包规格 (净重 p_ij, 余包 q_ij)，只能
整包加入，加入 x_ij 包。

补准后各色重量必须严格落在配比上，即存在正有理数 k 使：

    w_i + sum_j x_ij * p_ij = r_i * k          （每色）
    sum_i r_i * k <= C                           （不溢杯）
    0 <= x_ij <= q_ij                            （库存约束）

目标：总加入量 A = sum_ij x_ij * p_ij 最小（最轻结果）。

k 的取值格
==========
加入量都是整克，因此 r_i * k - w_i 必须是非负整数。设各色重量通分后的公分母
为 D（各分母的最小公倍数；未取样的杯 D=1），令 K = D * k（整数）、
ŵ_i = D * w_i（整数），约束化为：

    r_i * K ≡ ŵ_i (mod D)   且   r_i * K >= ŵ_i

即 k 以 1/D 为步进。D=1 时退化为整数 k，与取样前的行为完全一致。

可行性判定与枚举
================
对每色做一次有界背包（二进制拆分 + 0/1 背包），得到该色“可加入的整克重量
集合”及 parent 链。总加入量 A = (K * sum(r) - sum(ŵ)) / D 随 K 单调递增，
因此第一个可行的 K 即对应全局最轻补法。

为避免在 K 的大区间上逐一扫描（D 可能很大），改为从“可达加入量最少的颜色”
（驱动色）反推候选 K：该色每个可达加入量 a 对应唯一候选 K = (ŵ + D*a) / r，
候选数不超过该色可达重量数（至多容量级别），升序检查全部颜色即可。
"""

from __future__ import annotations

from fractions import Fraction
from math import lcm
from typing import Optional, Sequence, Union

Number = Union[int, Fraction]


def _bounded_knapsack(cap: int, items: Sequence[tuple[int, int]]):
    """有界背包：items 为 (单件净重, 数量) 列表，求 0..cap 内可达重量。

    二进制拆分把每种规格拆成若干 2 的幂组，按 0/1 背包处理。
    parent[a] = (前驱重量, 单件净重, 本组包数)，用于还原方案。
    """
    groups: list[tuple[int, int]] = []
    for weight, qty in items:
        if qty <= 0:
            continue
        chunk = 1
        remaining = qty
        while remaining > 0:
            take = min(chunk, remaining)
            groups.append((weight, take))
            remaining -= take
            chunk <<= 1

    reachable = bytearray(cap + 1)
    reachable[0] = 1
    parent: list[Optional[tuple[int, int, int]]] = [None] * (cap + 1)

    for weight, take in groups:
        group_weight = weight * take
        for amount in range(cap - group_weight, -1, -1):
            target = amount + group_weight
            if reachable[amount] and not reachable[target]:
                reachable[target] = 1
                parent[target] = (amount, weight, take)

    return reachable, parent


def _reconstruct(parent, amount: int) -> dict[int, int]:
    """从 parent 链还原 amount 对应的 {单件净重: 包数}。"""
    counts: dict[int, int] = {}
    current = amount
    while current > 0:
        node = parent[current]
        if node is None:  # pragma: no cover - 只应对可达重量调用
            raise ValueError(f"重量 {amount} 不可达，无法还原方案")
        prev, weight, take = node
        counts[weight] = counts.get(weight, 0) + take
        current = prev
    return counts


def solve_correction(
    ratios: Sequence[int],
    weights: Sequence[Number],
    capacity: int,
    packages: Sequence[Sequence[tuple[int, int]]],
) -> Optional[dict]:
    """求最轻补墨方案。

    参数
    ----
    ratios: 各色正整数配比（按颜色顺序）。
    weights: 各色杯中现有重量，整克或分数（int / Fraction）。
    capacity: 杯容量上限（克）。
    packages: 每色 [(净重, 余包数), ...]。

    返回
    ----
    dict: 最轻方案（含 k、各规格加包数、加入/最终重量；k 与重量为精确
    Fraction）；无解返回 None。
    """
    n = len(ratios)
    ws = [w if isinstance(w, Fraction) else Fraction(w) for w in weights]
    ratio_sum = sum(ratios)
    current_sum = sum(ws, Fraction(0))

    # 通分：K = D * k 为整数，ŵ_i = D * w_i 为整数。
    den = lcm(*(w.denominator for w in ws))
    scaled = [(w * den).numerator for w in ws]

    # K 的下界：配比重量不能少于杯中已有重量；且配比为正，成品杯各色必须为正，
    # 因此整杯为空（全 0 重量）时 K 至少为 1，不允许空补法。
    k_min = 1 if all(w == 0 for w in ws) else 0
    for ratio, w_hat in zip(ratios, scaled):
        lower = (w_hat + ratio - 1) // ratio
        if lower > k_min:
            k_min = lower

    # K 的上界：不溢杯，K * sum(r) <= C * D。
    k_max = (capacity * den) // ratio_sum
    if k_min > k_max:
        return None

    # 每色只做一次背包，容量为枚举区间内该色最大可能加入量。
    dps = []
    for i in range(n):
        max_add = (ratios[i] * k_max - scaled[i]) // den
        if max_add < 0:
            return None
        inventory_total = sum(net * qty for net, qty in packages[i])
        cap = min(max_add, inventory_total)
        reachable, parent = _bounded_knapsack(cap, packages[i])
        dps.append((reachable, parent, cap))

    # 驱动色：可达加入量最少的颜色，用它反推候选 K，避免在 K 区间上盲扫。
    driver = min(range(n), key=lambda i: sum(dps[i][0]))
    d_reachable, _d_parent, d_cap = dps[driver]
    r_d = ratios[driver]
    w_d = scaled[driver]

    # 可达加入量 a 升序 => 候选 K 升序，首个全色可行的 K 即最轻解。
    for add_d in range(d_cap + 1):
        if not d_reachable[add_d]:
            continue
        numerator = w_d + den * add_d  # = r_d * K
        if numerator % r_d != 0:
            continue
        k = numerator // r_d
        if k < k_min or k > k_max:
            continue

        needed: list[int] = []
        feasible = True
        for i in range(n):
            remainder = ratios[i] * k - scaled[i]
            if remainder < 0 or remainder % den != 0:
                feasible = False
                break
            need_add = remainder // den
            reachable, _parent, cap = dps[i]
            if need_add > cap or not reachable[need_add]:
                feasible = False
                break
            needed.append(need_add)
        if not feasible:
            continue

        # 第一个可行 K 即最轻解，还原每色每规格的包数。
        per_color = []
        total_added = 0
        for i in range(n):
            counts = _reconstruct(dps[i][1], needed[i]) if needed[i] else {}
            lines = []
            color_added = 0
            for net_weight, _qty in packages[i]:
                add_packages = counts.get(net_weight, 0)
                if add_packages:
                    added_grams = net_weight * add_packages
                    lines.append(
                        {
                            "net_weight": net_weight,
                            "add_packages": add_packages,
                            "added_grams": added_grams,
                        }
                    )
                    color_added += added_grams
            per_color.append(
                {
                    "color_index": i,
                    "current_weight": ws[i],
                    "target_weight": ws[i] + needed[i],
                    "added_grams": color_added,
                    "lines": lines,
                }
            )
            total_added += color_added

        return {
            "k": Fraction(k, den),
            "added_total_grams": total_added,
            "final_total_grams": current_sum + total_added,
            "capacity_grams": capacity,
            "per_color": per_color,
        }

    return None
