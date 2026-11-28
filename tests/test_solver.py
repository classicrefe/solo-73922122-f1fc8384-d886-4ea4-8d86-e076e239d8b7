"""求解器单元测试，含暴力枚举交叉验证最轻解。"""

from __future__ import annotations

import itertools
from fractions import Fraction
from math import lcm

from app.solver import solve_correction


def _brute_force(ratios, weights, capacity, packages):
    """穷举每色每规格 0..余包，找满足精确配比且不溢杯的最轻加入量。"""
    n = len(ratios)
    ranges = [range(q + 1) for pkgs in packages for _net, q in pkgs]
    best = None
    for combo in itertools.product(*ranges):
        idx = 0
        added = [0] * n
        total_added = 0
        for i, pkgs in enumerate(packages):
            for net, q in pkgs:
                x = combo[idx]
                idx += 1
                added[i] += x * net
                total_added += x * net
        finals = [weights[i] + added[i] for i in range(n)]
        if any(finals[i] % ratios[i] != 0 for i in range(n)):
            continue
        ks = [finals[i] // ratios[i] for i in range(n)]
        if len(set(ks)) != 1:
            continue
        k = ks[0]
        if k * sum(ratios) > capacity:
            continue
        if best is None or total_added < best[0]:
            best = (total_added, k, finals)
    return best


def _assert_matches_brute(ratios, weights, capacity, packages):
    plan = solve_correction(ratios, weights, capacity, packages)
    best = _brute_force(ratios, weights, capacity, packages)
    if best is None:
        assert plan is None
        return
    assert plan is not None
    assert plan["added_total_grams"] == best[0]
    assert plan["k"] == best[1]
    # 还原的明细必须能加总回目标重量。
    for i, item in enumerate(plan["per_color"]):
        assert item["target_weight"] == best[2][i]
        assert item["current_weight"] == weights[i]
        assert sum(line["added_grams"] for line in item["lines"]) == item["added_grams"]
        assert item["added_grams"] == item["target_weight"] - item["current_weight"]
        # 包数不超库存。
        for line in item["lines"]:
            stock = dict(packages[i])[line["net_weight"]]
            assert line["add_packages"] <= stock


def test_bruteforce_cross_check_small():
    # 多组随机化固定种子的小算例，与穷举结果逐一比对。
    import random

    random.seed(20261128)
    for case in range(60):
        n = random.randint(2, 3)
        ratios = [random.randint(1, 5) for _ in range(n)]
        weights = [random.randint(0, 12) for _ in range(n)]
        capacity = random.randint(sum(weights), sum(weights) + 40)
        packages = []
        for _ in range(n):
            kinds = random.randint(1, 3)
            nets = random.sample(range(1, 9), kinds)
            packages.append([(net, random.randint(0, 4)) for net in nets])
        _assert_matches_brute(ratios, weights, capacity, packages)


def test_simple_two_color_lightest():
    # 配比 (1,1)，现状 (10,7)，容量 30。A 包 5g，B 包 3g。
    # 需补到 (k,k)：k>=10，k=10 时 A 加 0、B 加 3g => B 一包 3g，最轻。
    plan = solve_correction(
        ratios=[1, 1],
        weights=[10, 7],
        capacity=30,
        packages=[[(5, 5)], [(3, 5)]],
    )
    assert plan is not None
    assert plan["k"] == 10
    assert plan["added_total_grams"] == 3
    assert plan["per_color"][0]["lines"] == []
    assert plan["per_color"][1]["lines"] == [
        {"net_weight": 3, "add_packages": 1, "added_grams": 3}
    ]
    assert plan["final_total_grams"] == 20


def test_no_solution_when_ratio_unreachable():
    # 配比 (2,3)，现状 (0,1)：k=1 时第二色需 2g，只有 5g 包，不可达；
    # k=2 时第一色需 4g 也不可达（只有 5g 包）；更大 k 受容量限制无解。
    plan = solve_correction(
        ratios=[2, 3],
        weights=[0, 1],
        capacity=10,
        packages=[[(5, 3)], [(5, 3)]],
    )
    assert plan is None


def test_no_solution_when_exceeds_capacity():
    # 现状 25/25，配比 (1,1)，容量 30：最小 k=25 => 总量 50 > 30。
    plan = solve_correction(
        ratios=[1, 1],
        weights=[25, 25],
        capacity=30,
        packages=[[(1, 100)], [(1, 100)]],
    )
    assert plan is None


def test_already_exact_ratio_zero_addition():
    # 现状 (4,6)，配比 (2,3)，k=2 已精确：零包补法，加入 0g。
    plan = solve_correction(
        ratios=[2, 3],
        weights=[4, 6],
        capacity=30,
        packages=[[(5, 2)], [(5, 2)]],
    )
    assert plan["k"] == 2
    assert plan["added_total_grams"] == 0
    assert all(item["lines"] == [] for item in plan["per_color"])


def test_bounded_inventory_respected():
    # 空杯 k=1 时无需加墨即最轻；把现状抬到 (3,0)，则 k>=3：
    # 第一色在 k=3 恰好不加，第二色需 3g 但 1g 包只剩 2 包 => k=3 不可行；
    # k=4：第一色需 1g 也只有 2 包（可行 1 包），第二色需 4g 不可行；
    # k=5：两色各需 2g/5g，第二色最多 2g => 全程无解。
    plan = solve_correction(
        ratios=[1, 1],
        weights=[3, 0],
        capacity=10,
        packages=[[(1, 2)], [(1, 2)]],
    )
    assert plan is None

    # 放宽库存到 5 包后，k=3 可行：第一色 0 包、第二色 3 包。
    plan = solve_correction(
        ratios=[1, 1],
        weights=[3, 0],
        capacity=10,
        packages=[[(1, 5)], [(1, 5)]],
    )
    assert plan["k"] == 3
    assert plan["added_total_grams"] == 3
    assert plan["per_color"][0]["lines"] == []
    assert plan["per_color"][1]["lines"] == [
        {"net_weight": 1, "add_packages": 3, "added_grams": 3}
    ]


def test_empty_cup_requires_positive_k():
    # 空杯不允许 k=0 的空补法：必须实际加墨到配比上。
    plan = solve_correction(
        ratios=[1, 1],
        weights=[0, 0],
        capacity=20,
        packages=[[(2, 3)], [(3, 3)]],
    )
    assert plan["k"] == 6  # 最小公共可行 k：青 3 包 2g、品红 2 包 3g
    assert plan["added_total_grams"] == 12


def test_zero_inventory_color_cannot_leave_zero_weight():
    # 第二色无库存且当前为 0，配比要求 >0 => 无解。
    plan = solve_correction(
        ratios=[1, 1],
        weights=[3, 0],
        capacity=20,
        packages=[[(1, 10)], [(2, 0)]],
    )
    assert plan is None


def test_multiple_package_kinds_reconstruction():
    # 现状 3g、单配比、容量 10：k_min=3 且现状已在配比上，零添加即最轻解。
    plan = solve_correction(
        ratios=[1],
        weights=[3],
        capacity=10,
        packages=[[(3, 1), (2, 3)]],
    )
    assert plan["k"] == 3
    assert plan["added_total_grams"] == 0
    assert plan["per_color"][0]["lines"] == []

    # 现状 5g：k_min=5 零添加；取现状 1g 则 k=1 零添加。
    # 要验证非零多规格：现状 3g，k=5 需加 2g（一包 2g），k=4 需加 1g 不可达。
    plan = solve_correction(
        ratios=[1],
        weights=[3],
        capacity=10,
        packages=[[(3, 1), (2, 3), (1, 0)]],
    )
    # k=3 零添加仍最先命中，因此改用现状不在配比整数倍上的构造：
    # 配比 2、现状 3g：k_min=2（目标 4g），需加 1g 不可达；k=3 目标 6g 需 3g（一包 3g）。
    plan = solve_correction(
        ratios=[2],
        weights=[3],
        capacity=10,
        packages=[[(3, 1), (2, 3)]],
    )
    assert plan["k"] == 3
    lines = {line["net_weight"]: line["add_packages"] for line in plan["per_color"][0]["lines"]}
    assert lines == {3: 1}
    assert plan["added_total_grams"] == 3


def test_multi_kind_mixed_reconstruction():
    # 两色配比 (1,1)、现状 (1,0)，容量 30：
    # 色 A 库存 3g×1、4g×1（可达 0/3/4/7）；色 B 库存 8g×2（可达 0/8/16）。
    # k_min=1。色 B 的需加量为 k，只能在 {0,8,16} 中取值；
    # k=8 是首个两色同时可行的点：色 A 加 7g=3+4（混合两规格），色 B 加 8g=一包。
    plan = solve_correction(
        ratios=[1, 1],
        weights=[1, 0],
        capacity=30,
        packages=[[(3, 1), (4, 1)], [(8, 2)]],
    )
    assert plan is not None
    assert plan["k"] == 8
    color_a = {line["net_weight"]: line["add_packages"] for line in plan["per_color"][0]["lines"]}
    color_b = {line["net_weight"]: line["add_packages"] for line in plan["per_color"][1]["lines"]}
    assert color_a == {3: 1, 4: 1}
    assert color_b == {8: 1}
    assert plan["added_total_grams"] == 15
    assert plan["final_total_grams"] == 16


def test_capacity_limit_30000_scale():
    # 大规模算例（接近上限容量、多种余包），确认性能与正确性。
    packages = [[(100, 300), (50, 200), (200, 100)] for _ in range(4)]
    plan = solve_correction(
        ratios=[3, 5, 7, 11],
        weights=[1000, 2000, 3000, 4000],
        capacity=30000,
        packages=packages,
    )
    assert plan is not None
    assert plan["final_total_grams"] <= 30000
    for i, item in enumerate(plan["per_color"]):
        ratio = [3, 5, 7, 11][i]
        assert item["target_weight"] == ratio * plan["k"]


def _brute_force_fractional(ratios, weights, capacity, packages):
    """分数重量版穷举：k 限 1/D 格点（D 为各重量分母的最小公倍数）。"""
    n = len(ratios)
    ws = [Fraction(w) for w in weights]
    den = lcm(*(w.denominator for w in ws))
    ranges = [range(q + 1) for pkgs in packages for _net, q in pkgs]
    best = None
    for combo in itertools.product(*ranges):
        idx = 0
        added = [0] * n
        total_added = 0
        for i, pkgs in enumerate(packages):
            for net, q in pkgs:
                x = combo[idx]
                idx += 1
                added[i] += x * net
                total_added += x * net
        finals = [ws[i] + added[i] for i in range(n)]
        ks = {finals[i] / ratios[i] for i in range(n)}
        if len(ks) != 1:
            continue
        k = ks.pop()
        if k <= 0:
            continue
        if all(w == 0 for w in ws) and k < 1:
            continue  # 空杯不允许空补法
        if (k * den).denominator != 1:
            continue  # k 必须落在 1/D 格点上
        if k * sum(ratios) > capacity:
            continue
        if best is None or total_added < best[0]:
            best = (total_added, k, finals)
    return best


def test_bruteforce_cross_check_fractional():
    # 分数重量（模拟取样后的杯中状态）与穷举逐一比对。
    import random

    random.seed(20261129)
    for case in range(40):
        n = random.randint(2, 3)
        ratios = [random.randint(1, 5) for _ in range(n)]
        den = random.choice([1, 2, 3, 4, 5, 6])
        weights = [Fraction(random.randint(0, 24), den) for _ in range(n)]
        total = sum(weights)
        capacity = int(total) + random.randint(0, 40)
        packages = []
        for _ in range(n):
            kinds = random.randint(1, 3)
            nets = random.sample(range(1, 9), kinds)
            packages.append([(net, random.randint(0, 4)) for net in nets])

        plan = solve_correction(ratios, weights, capacity, packages)
        best = _brute_force_fractional(ratios, weights, capacity, packages)
        if best is None:
            assert plan is None, f"case {case}: 求解器有解但穷举无解"
            continue
        assert plan is not None, f"case {case}: 穷举有解但求解器无解"
        assert plan["added_total_grams"] == best[0]
        assert plan["k"] == best[1]
        for i, item in enumerate(plan["per_color"]):
            assert item["target_weight"] == best[2][i]
            assert item["current_weight"] == weights[i]
            assert sum(line["added_grams"] for line in item["lines"]) == item["added_grams"]
            assert item["added_grams"] == item["target_weight"] - item["current_weight"]
            for line in item["lines"]:
                stock = dict(packages[i])[line["net_weight"]]
                assert line["add_packages"] <= stock


def test_fractional_weights_after_sampling():
    # 配比 (1,1)，取样后重量 (15/2, 9/2)：k 以 1/2 步进。
    # k=15/2：青加 0、品红加 3（3g 包 ×1），总加 3g 最轻。
    plan = solve_correction(
        ratios=[1, 1],
        weights=[Fraction(15, 2), Fraction(9, 2)],
        capacity=300,
        packages=[[(50, 4), (2, 6)], [(30, 5), (3, 8)]],
    )
    assert plan is not None
    assert plan["k"] == Fraction(15, 2)
    assert plan["added_total_grams"] == 3
    assert plan["per_color"][0]["lines"] == []
    assert plan["per_color"][1]["lines"] == [
        {"net_weight": 3, "add_packages": 1, "added_grams": 3}
    ]
    assert plan["per_color"][0]["target_weight"] == Fraction(15, 2)
    assert plan["per_color"][1]["target_weight"] == Fraction(15, 2)
    assert plan["final_total_grams"] == 15


def test_fractional_no_solution_incongruent():
    # 配比 (1,1)，分数重量 (160/17, 112/17)：两色重量差 48/17 非整数，
    # 整包加入永远无法使两色相等，即使 1g 包充足也无解。
    plan = solve_correction(
        ratios=[1, 1],
        weights=[Fraction(160, 17), Fraction(112, 17)],
        capacity=300,
        packages=[[(1, 100)], [(1, 100)]],
    )
    assert plan is None


def test_fractional_capacity_boundary():
    # k=15/2 时总量恰为 15：容量 15 可行，容量 14 无解。
    kwargs = dict(
        ratios=[1, 1],
        weights=[Fraction(15, 2), Fraction(9, 2)],
        packages=[[(2, 6)], [(3, 8)]],
    )
    plan = solve_correction(capacity=15, **kwargs)
    assert plan is not None
    assert plan["final_total_grams"] == 15
    assert solve_correction(capacity=14, **kwargs) is None


def test_fractional_mixed_denominators():
    # 分母不同（2 与 6）时按最小公倍数 6 步进。
    # 配比 (3,1)，重量 (1/2, 5/6)：k=5/6 时目标 (5/2, 5/6)，
    # 第一色加 2g（1g 包 ×2）、第二色加 0，总加 2g。
    plan = solve_correction(
        ratios=[3, 1],
        weights=[Fraction(1, 2), Fraction(5, 6)],
        capacity=100,
        packages=[[(1, 20)], [(1, 20)]],
    )
    assert plan is not None
    assert plan["k"] == Fraction(5, 6)
    assert plan["added_total_grams"] == 2
    assert plan["per_color"][0]["lines"] == [
        {"net_weight": 1, "add_packages": 2, "added_grams": 2}
    ]
    assert plan["per_color"][1]["lines"] == []
