"""补墨 API 端到端测试。"""

from __future__ import annotations

import threading

from conftest import make_cup_payload


def _create_cup(client):
    resp = client.post("/cups", json=make_cup_payload())
    assert resp.status_code == 201, resp.text
    return resp.json()


def test_health_and_docs(client):
    test_client, _main, _db = client
    assert test_client.get("/health").json() == {"status": "ok"}
    assert test_client.get("/docs").status_code == 200
    assert test_client.get("/openapi.json").status_code == 200


def test_create_cup_and_get(client):
    test_client, _main, _db = client
    cup = _create_cup(test_client)
    assert cup["capacity"] == 300
    assert cup["version"] == 0
    assert [c["name"] for c in cup["colors"]] == ["青", "品红"]

    fetched = test_client.get(f"/cups/{cup['id']}").json()
    assert fetched["id"] == cup["id"]
    assert test_client.get("/cups/9999").status_code == 404
    qing_pkgs = {p["net_weight"]: p["remaining"] for p in fetched["colors"][0]["packages"]}
    assert qing_pkgs == {50: 4, 2: 6}


def test_validation_color_count_and_capacity(client):
    test_client, _main, _db = client
    payload = make_cup_payload()
    payload["capacity"] = 30001
    assert test_client.post("/cups", json=payload).status_code == 422

    payload = make_cup_payload()
    payload["colors"].append(
        {"name": "黄", "ratio": 1, "weight": 0, "packages": [{"net_weight": 5, "remaining": 1}]}
    )
    payload["colors"].append(
        {"name": "黑", "ratio": 1, "weight": 0, "packages": [{"net_weight": 5, "remaining": 1}]}
    )
    payload["colors"].append(
        {"name": "白", "ratio": 1, "weight": 0, "packages": [{"net_weight": 5, "remaining": 1}]}
    )
    assert test_client.post("/cups", json=payload).status_code == 422  # 5 色

    payload = make_cup_payload()
    payload["colors"][0]["ratio"] = 0
    assert test_client.post("/cups", json=payload).status_code == 422

    payload = make_cup_payload()
    payload["colors"][0]["packages"] = [
        {"net_weight": 5, "remaining": 1} for _ in range(7)
    ]
    assert test_client.post("/cups", json=payload).status_code == 422  # 7 种规格

    payload = make_cup_payload()
    payload["colors"][1]["name"] = "青"
    assert test_client.post("/cups", json=payload).status_code == 422  # 重名


def test_correction_lightest(client):
    test_client, _main, _db = client
    cup = _create_cup(test_client)
    resp = test_client.get(f"/cups/{cup['id']}/correction")
    assert resp.status_code == 200
    body = resp.json()
    # 配比 (1,1)，现状 10/7，容量 300：最小可行 k=12，
    # 青补 2g（2g 包 ×1）、品红补 5g（5g 包 ×1），总加 7g 为最轻解。
    assert body["status"] == "ok"
    assert body["k"] == 12
    assert body["added_total_grams"] == 7
    assert body["final_total_grams"] == 24
    by_color = {c["color"]: c for c in body["per_color"]}
    assert by_color["青"]["add"] == [
        {"net_weight": 2, "add_packages": 1, "added_grams": 2}
    ]
    assert by_color["品红"]["add"] == [
        {"net_weight": 5, "add_packages": 1, "added_grams": 5}
    ]
    for color, ratio, current in zip(body["per_color"], (1, 1), (10, 7)):
        target = ratio * body["k"]
        assert color["target_weight"] == target
        assert color["current_weight"] == current
        assert color["added_grams"] == target - current
        assert sum(line["added_grams"] for line in color["add"]) == color["added_grams"]
    assert body["final_total_grams"] <= 300


def test_correction_no_solution(client):
    test_client, _main, _db = client
    payload = make_cup_payload()
    payload["capacity"] = 15  # 现状已 17g，最小 k=10 → 总量 20 > 15
    resp = test_client.post("/cups", json=payload)
    assert resp.status_code == 201
    cup_id = resp.json()["id"]
    body = test_client.get(f"/cups/{cup_id}/correction").json()
    assert body["status"] == "no_solution"
    assert "无法补调" in body["message"]


def test_pour_full_flow_and_stock_update(client):
    test_client, _main, _db = client
    cup = _create_cup(test_client)
    cup_id = cup["id"]

    resp = test_client.post(
        f"/cups/{cup_id}/pours",
        json={
            "report_no": "R-001",
            "lines": [
                {"color": "品红", "net_weight": 5, "packages": 2},
                {"color": "青", "net_weight": 2, "packages": 1},
            ],
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "accepted"
    assert body["cup_version"] == 1

    # 杯中重量：青 10+2=12，品红 7+10=17；库存对应扣减。
    refreshed = test_client.get(f"/cups/{cup_id}").json()
    assert refreshed["version"] == 1
    by_name = {c["name"]: c for c in refreshed["colors"]}
    assert by_name["青"]["weight"] == 12
    assert by_name["品红"]["weight"] == 17
    qing_pkgs = {p["net_weight"]: p["remaining"] for p in by_name["青"]["packages"]}
    assert qing_pkgs == {50: 4, 2: 5}
    hong_pkgs = {p["net_weight"]: p["remaining"] for p in by_name["品红"]["packages"]}
    assert hong_pkgs == {30: 5, 5: 6}

    reports = test_client.get(f"/cups/{cup_id}/pours").json()["reports"]
    assert len(reports) == 1
    assert reports[0]["report_no"] == "R-001"
    assert len(reports[0]["lines"]) == 2


def test_pour_idempotent_same_content(client):
    test_client, _main, _db = client
    cup = _create_cup(test_client)
    cup_id = cup["id"]
    payload = {
        "report_no": "R-002",
        "lines": [{"color": "青", "net_weight": 50, "packages": 1}],
    }
    first = test_client.post(f"/cups/{cup_id}/pours", json=payload).json()
    assert first["status"] == "accepted"

    # 同号同内容（含显式补零行、行序不同）重送：只记一次。
    again = test_client.post(
        f"/cups/{cup_id}/pours",
        json={
            "report_no": "R-002",
            "lines": [
                {"color": "青", "net_weight": 2, "packages": 0},
                {"color": "青", "net_weight": 50, "packages": 1},
            ],
        },
    ).json()
    assert again["status"] == "duplicate"

    refreshed = test_client.get(f"/cups/{cup_id}").json()
    assert refreshed["version"] == 1  # 版本未再推进
    assert len(test_client.get(f"/cups/{cup_id}/pours").json()["reports"]) == 1
    assert {c["name"]: c["weight"] for c in refreshed["colors"]}["青"] == 60


def test_pour_same_no_different_content_rejected(client):
    test_client, _main, _db = client
    cup = _create_cup(test_client)
    cup_id = cup["id"]
    test_client.post(
        f"/cups/{cup_id}/pours",
        json={"report_no": "R-003", "lines": [{"color": "青", "net_weight": 50, "packages": 1}]},
    )
    resp = test_client.post(
        f"/cups/{cup_id}/pours",
        json={"report_no": "R-003", "lines": [{"color": "青", "net_weight": 50, "packages": 2}]},
    )
    assert resp.status_code == 409
    assert "内容不同" in resp.json()["detail"]

    # 被退回后库存与重量不变。
    refreshed = test_client.get(f"/cups/{cup_id}").json()
    assert refreshed["version"] == 1
    assert refreshed["colors"][0]["weight"] == 60


def test_pour_unknown_color_and_size_rejected(client):
    test_client, _main, _db = client
    cup = _create_cup(test_client)
    cup_id = cup["id"]
    resp = test_client.post(
        f"/cups/{cup_id}/pours",
        json={"report_no": "R-004", "lines": [{"color": "黄", "net_weight": 10, "packages": 1}]},
    )
    assert resp.status_code == 422

    resp = test_client.post(
        f"/cups/{cup_id}/pours",
        json={"report_no": "R-004", "lines": [{"color": "青", "net_weight": 7, "packages": 1}]},
    )
    assert resp.status_code == 422
    assert len(test_client.get(f"/cups/{cup_id}/pours").json()["reports"]) == 0


def test_pour_exceeding_remaining_rejected(client):
    test_client, _main, _db = client
    cup = _create_cup(test_client)
    cup_id = cup["id"]
    resp = test_client.post(
        f"/cups/{cup_id}/pours",
        json={"report_no": "R-005", "lines": [{"color": "青", "net_weight": 50, "packages": 5}]},
    )
    assert resp.status_code == 409
    assert "余包" in resp.json()["detail"]


def test_pour_recorded_even_when_ratio_unfixable(client):
    # 补不回配比也照实记：倒入后查询补法返回 no_solution，但回报已入账。
    test_client, _main, _db = client
    payload = make_cup_payload()
    payload["capacity"] = 100
    cup_id = test_client.post("/cups", json=payload).json()["id"]
    resp = test_client.post(
        f"/cups/{cup_id}/pours",
        json={"report_no": "R-006", "lines": [{"color": "青", "net_weight": 50, "packages": 1}]},
    )
    assert resp.status_code == 200
    correction = test_client.get(f"/cups/{cup_id}/correction").json()
    assert correction["status"] == "no_solution"
    reports = test_client.get(f"/cups/{cup_id}/pours").json()["reports"]
    assert len(reports) == 1 and reports[0]["report_no"] == "R-006"


def test_correction_stale_when_pour_arrives_during_solve(client):
    # 求解期间另一线程提交实倒并完成入账：出结果前只提示按现状重查。
    test_client, main, database = client
    cup = _create_cup(test_client)
    cup_id = cup["id"]
    original_solve = main.solve_correction
    fired = threading.Event()

    def slow_solve(*args, **kwargs):
        result = original_solve(*args, **kwargs)
        # 模拟计算耗时：在计算途中把实倒入账。
        if not fired.is_set():
            fired.set()
            pour_resp = test_client.post(
                f"/cups/{cup_id}/pours",
                json={"report_no": "R-CONCURRENT",
                      "lines": [{"color": "青", "net_weight": 2, "packages": 1}]},
            )
            assert pour_resp.status_code == 200
        return result

    main.solve_correction = slow_solve
    try:
        body = test_client.get(f"/cups/{cup_id}/correction").json()
    finally:
        main.solve_correction = original_solve
    assert fired.is_set()
    assert body["status"] == "stale"
    assert body["cup_version"] == 1
    assert "重新查询" in body["message"]

    # 再查一次（无新入账）即可得到基于现状的正常方案。
    body2 = test_client.get(f"/cups/{cup_id}/correction").json()
    assert body2["status"] in {"ok", "no_solution"}
    assert body2["cup_version"] == 1


def test_zero_line_only_rejected(client):
    test_client, _main, _db = client
    cup = _create_cup(test_client)
    resp = test_client.post(
        f"/cups/{cup['id']}/pours",
        json={"report_no": "R-007", "lines": [{"color": "青", "net_weight": 50, "packages": 0}]},
    )
    assert resp.status_code == 422


def test_report_no_unique_across_cups(client):
    # 回报号全局唯一：第二个杯子使用已占用的回报号应得到 409 而非 500。
    test_client, _main, _db = client
    cup1 = _create_cup(test_client)
    cup2 = _create_cup(test_client)
    ok = test_client.post(
        f"/cups/{cup1['id']}/pours",
        json={"report_no": "R-SHARED", "lines": [{"color": "青", "net_weight": 50, "packages": 1}]},
    )
    assert ok.status_code == 200
    clash = test_client.post(
        f"/cups/{cup2['id']}/pours",
        json={"report_no": "R-SHARED", "lines": [{"color": "青", "net_weight": 50, "packages": 1}]},
    )
    assert clash.status_code == 409
    assert "其他杯子" in clash.json()["detail"]
