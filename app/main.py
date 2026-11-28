"""补墨 API：开杯、求补法、实倒回报、取样登记。"""

from __future__ import annotations

import sqlite3
from contextlib import asynccontextmanager
from fractions import Fraction

from fastapi import FastAPI, HTTPException, status
from fastapi.responses import RedirectResponse

from . import database as db
from .schemas import CupCreate, PourCreate, SampleCreate
from .solver import solve_correction


@asynccontextmanager
async def lifespan(_app: FastAPI):
    db.init_db()
    yield


app = FastAPI(
    title="专色补墨 API",
    description=(
        "录入一杯专色墨的配比、现状重量、杯容量与整包库存，"
        "求补到精确配比且不溢杯的最轻整包补法；实倒回报照实入账并更新库存；"
        "取样按各色重量占比扣减，余量以精确分数保存。"
    ),
    version="1.1.0",
    lifespan=lifespan,
)


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse(url="/docs")


@app.get("/health")
def health():
    return {"status": "ok"}


def _fmt_qty(value) -> int | str:
    """精确重量的 JSON 表示：整数保持原格式，分数给最简分数串。"""
    frac = value if isinstance(value, Fraction) else Fraction(value)
    if frac.denominator == 1:
        return frac.numerator
    return f"{frac.numerator}/{frac.denominator}"


def _solver_inputs(cup: dict):
    """把杯中现状整理成求解器入参。"""
    colors = cup["colors"]
    ratios = [c["ratio"] for c in colors]
    weights = [c["weight"] for c in colors]
    packages = [
        [(p["net_weight"], p["remaining"]) for p in c["packages"]] for c in colors
    ]
    return colors, ratios, weights, packages


def _decorate_plan(cup: dict, raw_plan: dict) -> dict:
    """给求解结果补上颜色名与每色规格明细，重量按精确值输出。"""
    colors = cup["colors"]
    per_color = []
    for item in raw_plan["per_color"]:
        color = colors[item["color_index"]]
        per_color.append(
            {
                "color": color["color_name"],
                "color_index": item["color_index"],
                "current_weight": _fmt_qty(item["current_weight"]),
                "target_weight": _fmt_qty(item["target_weight"]),
                "added_grams": item["added_grams"],
                "add": item["lines"],
            }
        )
    return {
        "status": "ok",
        "message": "已求得最轻补法",
        "cup_id": cup["id"],
        "cup_version": cup["version"],
        "k": _fmt_qty(raw_plan["k"]),
        "added_total_grams": raw_plan["added_total_grams"],
        "final_total_grams": _fmt_qty(raw_plan["final_total_grams"]),
        "capacity_grams": raw_plan["capacity_grams"],
        "per_color": per_color,
    }


@app.post("/cups", status_code=status.HTTP_201_CREATED, tags=["杯子"])
def create_cup(payload: CupCreate):
    colors = [
        {
            "color_index": i,
            "color_name": color.name,
            "ratio": color.ratio,
            "weight": color.weight,
        }
        for i, color in enumerate(payload.colors)
    ]
    packages = [
        [
            {"color_index": i, "net_weight": pkg.net_weight, "remaining": pkg.remaining}
            for pkg in color.packages
        ]
        for i, color in enumerate(payload.colors)
    ]
    cup_id = db.create_cup(payload.capacity, colors, packages)
    cup = db.get_cup(cup_id)
    return _cup_view(cup)


@app.get("/cups/{cup_id}", tags=["杯子"])
def read_cup(cup_id: int):
    cup = db.get_cup(cup_id)
    if cup is None:
        raise HTTPException(status_code=404, detail="杯子不存在")
    return _cup_view(cup)


@app.get("/cups/{cup_id}/correction", tags=["补调"])
def get_correction(cup_id: int):
    """按杯中现状求最轻补法。

    求解期间照常接收实倒与取样入账；出结果前若杯账已有更新（版本号变化），
    不返回可能过期的方案，只提示按现状重查。
    """
    lock = db.get_lock()
    with lock:
        cup = db.get_cup(cup_id)
        if cup is None:
            raise HTTPException(status_code=404, detail="杯子不存在")
        version_before = cup["version"]
        colors, ratios, weights, packages = _solver_inputs(cup)

    # 不持锁计算，实倒回报与取样登记可在此期间正常入账。
    raw_plan = solve_correction(ratios, weights, cup["capacity"], packages)

    with lock:
        version_after = db.snapshot_version(cup_id)
        if version_after is None:
            raise HTTPException(status_code=404, detail="杯子不存在")
        if version_after != version_before:
            return {
                "status": "stale",
                "message": "求解期间已有新的实倒或取样入账，请按杯中现状重新查询补法",
                "cup_id": cup_id,
                "cup_version": version_after,
            }
        if raw_plan is None:
            return {
                "status": "no_solution",
                "message": "这杯无法补调：现有整包库存无法在不溢杯的前提下补到精确配比",
                "cup_id": cup_id,
                "cup_version": version_after,
            }
        return _decorate_plan(cup, raw_plan)


@app.post("/cups/{cup_id}/pours", tags=["实倒"])
def report_pour(cup_id: int, payload: PourCreate):
    """印刷师实倒回报。

    - 同号同内容重送：只记一次，返回已有记录（幂等）。
    - 同号换内容：退回（409）。
    - 规格/颜色不存在、倒入超过余包数：退回（422/409）。
    - 补不回配比也照实入账，杯中重量与余包数一起更新。
    """
    lock = db.get_lock()
    with lock:
        cup = db.get_cup(cup_id)
        if cup is None:
            raise HTTPException(status_code=404, detail="杯子不存在")

        existing = db.find_report(cup_id, payload.report_no)

        name_to_index = {c["color_name"]: c["color_index"] for c in cup["colors"]}
        inventory = {
            (c["color_index"], p["net_weight"]): p["remaining"]
            for c in cup["colors"]
            for p in c["packages"]
        }

        parsed_lines = []
        for line in payload.lines:
            if line.color not in name_to_index:
                raise HTTPException(
                    status_code=422, detail=f"颜色 {line.color} 不在本杯配料中"
                )
            color_index = name_to_index[line.color]
            key = (color_index, line.net_weight)
            if key not in inventory:
                raise HTTPException(
                    status_code=422,
                    detail=f"颜色 {line.color} 没有净重 {line.net_weight} 克的包装",
                )
            if line.packages > inventory[key]:
                raise HTTPException(
                    status_code=409,
                    detail=(
                        f"颜色 {line.color} 净重 {line.net_weight} 克包装余包 "
                        f"{inventory[key]} 包，无法倒入 {line.packages} 包"
                    ),
                )
            parsed_lines.append(
                {
                    "color_index": color_index,
                    "net_weight": line.net_weight,
                    "packages_poured": line.packages,
                }
            )

        content_hash = db.canonical_pour_content(cup_id, parsed_lines)

        if existing is not None:
            if existing["content_hash"] == content_hash:
                return {
                    "status": "duplicate",
                    "message": "同号同内容回报已入账，本次不重复记录",
                    "cup_id": cup_id,
                    "report_no": payload.report_no,
                    "accepted_at": existing["accepted_at"],
                    "lines": existing["lines"],
                }
            raise HTTPException(
                status_code=409,
                detail=(
                    f"回报号 {payload.report_no} 已存在且内容不同；"
                    "同号换内容不予接收，请核对后使用新回报号"
                ),
            )

        try:
            db.record_pour(cup_id, payload.report_no, content_hash, parsed_lines)
        except sqlite3.IntegrityError:
            # 并发下回报号被其他杯子抢先占用（report_no 全局唯一）。
            raise HTTPException(
                status_code=409,
                detail=f"回报号 {payload.report_no} 已被其他杯子使用，请更换回报号",
            )
        saved = db.find_report(cup_id, payload.report_no)
        refreshed = db.get_cup(cup_id)

    return {
        "status": "accepted",
        "message": "实倒已入账，杯中重量与余包数已更新",
        "cup_id": cup_id,
        "cup_version": refreshed["version"],
        "report_no": payload.report_no,
        "accepted_at": saved["accepted_at"],
        "lines": saved["lines"],
        "cup": _cup_view(refreshed),
    }


@app.get("/cups/{cup_id}/pours", tags=["实倒"])
def list_pours(cup_id: int):
    cup = db.get_cup(cup_id)
    if cup is None:
        raise HTTPException(status_code=404, detail="杯子不存在")
    return {"cup_id": cup_id, "reports": cup["pour_reports"]}


@app.post("/cups/{cup_id}/samples", tags=["取样"])
def register_sample(cup_id: int, payload: SampleCreate):
    """登记从搅匀的墨里舀出的试印小样。

    - 舀出的整克数须大于零并小于杯中总重，否则退回（422/409），原账不动。
    - 按入账时各色的重量占比扣减：各色余量 = 原重量 × (总重 − 舀出) / 总重，
      余量以精确分数保存。
    - 同号同内容重送：只记一次，返回已有记录（幂等）。
    - 同号换内容：退回（409），原账不动。
    """
    lock = db.get_lock()
    with lock:
        cup = db.get_cup(cup_id)
        if cup is None:
            raise HTTPException(status_code=404, detail="杯子不存在")

        total = sum((c["weight"] for c in cup["colors"]), Fraction(0))
        if payload.grams >= total:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"杯中总重 {_fmt_qty(total)} 克，取样 {payload.grams} 克"
                    "不满足小于总重，登记被退回"
                ),
            )

        content_hash = db.canonical_sample_content(payload.grams)
        existing = db.find_sample(cup_id, payload.sample_no)
        if existing is not None:
            if existing["content_hash"] == content_hash:
                return {
                    "status": "duplicate",
                    "message": "同号同内容取样已入账，本次不重复记录",
                    "cup_id": cup_id,
                    "sample_no": payload.sample_no,
                    "accepted_at": existing["accepted_at"],
                    "sample": _sample_view(cup, existing),
                }
            raise HTTPException(
                status_code=409,
                detail=(
                    f"取样单号 {payload.sample_no} 已存在且内容不同；"
                    "同号换内容不予接收，请核对后使用新单号"
                ),
            )

        # 按入账时各色重量占比扣减：w_i' = w_i * (T - s) / T。
        factor = Fraction(total - payload.grams, total)
        remaining = [
            {"color_index": c["color_index"], "weight": c["weight"] * factor}
            for c in cup["colors"]
        ]

        try:
            db.record_sample(
                cup_id, payload.sample_no, content_hash, payload.grams, total, remaining
            )
        except sqlite3.IntegrityError:
            # 并发下取样单号被其他杯子抢先占用（sample_no 全局唯一）。
            raise HTTPException(
                status_code=409,
                detail=f"取样单号 {payload.sample_no} 已被其他杯子使用，请更换单号",
            )
        saved = db.find_sample(cup_id, payload.sample_no)
        refreshed = db.get_cup(cup_id)

    return {
        "status": "accepted",
        "message": "取样已入账，杯中余量已按各色重量占比扣减",
        "cup_id": cup_id,
        "cup_version": refreshed["version"],
        "sample_no": payload.sample_no,
        "accepted_at": saved["accepted_at"],
        "sample": _sample_view(refreshed, saved),
        "cup": _cup_view(refreshed),
    }


@app.get("/cups/{cup_id}/samples", tags=["取样"])
def list_samples(cup_id: int):
    cup = db.get_cup(cup_id)
    if cup is None:
        raise HTTPException(status_code=404, detail="杯子不存在")
    return {
        "cup_id": cup_id,
        "samples": [_sample_view(cup, sample) for sample in cup["sample_reports"]],
    }


def _sample_view(cup: dict, sample: dict) -> dict:
    """取样单视图：单号、舀出克数、入账前总重与各色余量（精确重量）。"""
    names = {c["color_index"]: c["color_name"] for c in cup["colors"]}
    return {
        "sample_no": sample["sample_no"],
        "grams": sample["grams"],
        "accepted_at": sample["accepted_at"],
        "total_before": _fmt_qty(sample["total_before"]),
        "remaining": [
            {
                "color_index": line["color_index"],
                "color": names.get(line["color_index"]),
                "weight": _fmt_qty(line["weight"]),
            }
            for line in sample["lines"]
        ],
    }


def _cup_view(cup: dict) -> dict:
    total = sum((c["weight"] for c in cup["colors"]), Fraction(0))
    return {
        "id": cup["id"],
        "capacity": cup["capacity"],
        "version": cup["version"],
        "created_at": cup["created_at"],
        "total_weight": _fmt_qty(total),
        "colors": [
            {
                "color_index": c["color_index"],
                "name": c["color_name"],
                "ratio": c["ratio"],
                "weight": _fmt_qty(c["weight"]),
                "packages": c["packages"],
            }
            for c in cup["colors"]
        ],
        "pour_report_count": len(cup["pour_reports"]),
        "sample_report_count": len(cup["sample_reports"]),
    }
