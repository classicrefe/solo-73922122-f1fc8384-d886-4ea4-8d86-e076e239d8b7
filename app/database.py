"""SQLite 持久层：一杯的配料、包装库存、实倒记录与取样记录。

杯中重量按精确分数保存（weight_num / weight_den，最简分数，分母为正），
未取样的杯分母恒为 1，即整克。
"""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from fractions import Fraction
from pathlib import Path
from typing import Optional

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "ink.db"
_write_lock = threading.RLock()


def get_lock() -> threading.RLock:
    """供 API 在“求解 → 复查”期间持有的可重入写锁。"""
    return _write_lock


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


@contextmanager
def get_conn():
    conn = _connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


SCHEMA = """
CREATE TABLE IF NOT EXISTS cups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    capacity INTEGER NOT NULL,
    version INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS cup_colors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cup_id INTEGER NOT NULL REFERENCES cups(id),
    color_index INTEGER NOT NULL,
    color_name TEXT NOT NULL,
    ratio INTEGER NOT NULL,
    weight_num INTEGER NOT NULL,
    weight_den INTEGER NOT NULL DEFAULT 1,
    UNIQUE(cup_id, color_index)
);

CREATE TABLE IF NOT EXISTS packages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cup_id INTEGER NOT NULL REFERENCES cups(id),
    color_index INTEGER NOT NULL,
    net_weight INTEGER NOT NULL,
    remaining INTEGER NOT NULL,
    UNIQUE(cup_id, color_index, net_weight)
);

CREATE TABLE IF NOT EXISTS pour_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cup_id INTEGER NOT NULL REFERENCES cups(id),
    report_no TEXT NOT NULL UNIQUE,
    content_hash TEXT NOT NULL,
    accepted_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS pour_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_id INTEGER NOT NULL REFERENCES pour_reports(id),
    cup_id INTEGER NOT NULL REFERENCES cups(id),
    color_index INTEGER NOT NULL,
    net_weight INTEGER NOT NULL,
    packages_poured INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS samples (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cup_id INTEGER NOT NULL REFERENCES cups(id),
    sample_no TEXT NOT NULL UNIQUE,
    grams INTEGER NOT NULL,
    content_hash TEXT NOT NULL,
    total_before_num INTEGER NOT NULL,
    total_before_den INTEGER NOT NULL,
    accepted_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS sample_lines (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sample_id INTEGER NOT NULL REFERENCES samples(id),
    cup_id INTEGER NOT NULL REFERENCES cups(id),
    color_index INTEGER NOT NULL,
    weight_num INTEGER NOT NULL,
    weight_den INTEGER NOT NULL
);
"""


def init_db() -> None:
    with get_conn() as conn:
        conn.executescript(SCHEMA)


def create_cup(
    capacity: int,
    colors: list[dict],
    packages: list[list[dict]],
) -> int:
    """新建一杯，返回 cup_id。开杯重量为整克，分母存 1。"""
    with _write_lock, get_conn() as conn:
        cur = conn.execute("INSERT INTO cups (capacity) VALUES (?)", (capacity,))
        cup_id = cur.lastrowid
        for color in colors:
            conn.execute(
                "INSERT INTO cup_colors"
                " (cup_id, color_index, color_name, ratio, weight_num, weight_den)"
                " VALUES (?, ?, ?, ?, ?, 1)",
                (
                    cup_id,
                    color["color_index"],
                    color["color_name"],
                    color["ratio"],
                    color["weight"],
                ),
            )
        for color_pkgs in packages:
            for pkg in color_pkgs:
                conn.execute(
                    "INSERT INTO packages (cup_id, color_index, net_weight, remaining)"
                    " VALUES (?, ?, ?, ?)",
                    (cup_id, pkg["color_index"], pkg["net_weight"], pkg["remaining"]),
                )
        return cup_id


def get_cup(cup_id: int) -> Optional[dict]:
    """取一杯的完整现状（配料、精确重量、库存、实倒与取样记录）。"""
    with get_conn() as conn:
        cup = conn.execute("SELECT * FROM cups WHERE id = ?", (cup_id,)).fetchone()
        if cup is None:
            return None

        color_rows = conn.execute(
            "SELECT * FROM cup_colors WHERE cup_id = ? ORDER BY color_index",
            (cup_id,),
        ).fetchall()
        pkg_rows = conn.execute(
            "SELECT * FROM packages WHERE cup_id = ? ORDER BY color_index, net_weight",
            (cup_id,),
        ).fetchall()
        report_rows = conn.execute(
            "SELECT * FROM pour_reports WHERE cup_id = ? ORDER BY id", (cup_id,)
        ).fetchall()
        line_rows = conn.execute(
            "SELECT * FROM pour_lines WHERE cup_id = ? ORDER BY id", (cup_id,)
        ).fetchall()
        sample_rows = conn.execute(
            "SELECT * FROM samples WHERE cup_id = ? ORDER BY id", (cup_id,)
        ).fetchall()
        sample_line_rows = conn.execute(
            "SELECT * FROM sample_lines WHERE cup_id = ? ORDER BY id", (cup_id,)
        ).fetchall()

        colors = []
        for row in color_rows:
            item = dict(row)
            item["weight"] = Fraction(item["weight_num"], item["weight_den"])
            colors.append(item)

        pkgs: dict[int, list[dict]] = {}
        for row in pkg_rows:
            pkgs.setdefault(row["color_index"], []).append(dict(row))
        for color in colors:
            color["packages"] = pkgs.get(color["color_index"], [])

        lines_by_report: dict[int, list[dict]] = {}
        for row in line_rows:
            lines_by_report.setdefault(row["report_id"], []).append(dict(row))
        reports = []
        for row in report_rows:
            item = dict(row)
            item["lines"] = lines_by_report.get(row["id"], [])
            reports.append(item)

        sample_lines_by_id: dict[int, list[dict]] = {}
        for row in sample_line_rows:
            item = dict(row)
            item["weight"] = Fraction(item["weight_num"], item["weight_den"])
            sample_lines_by_id.setdefault(item["sample_id"], []).append(item)
        samples = []
        for row in sample_rows:
            item = dict(row)
            item["total_before"] = Fraction(
                item["total_before_num"], item["total_before_den"]
            )
            item["lines"] = sample_lines_by_id.get(row["id"], [])
            samples.append(item)

        return {
            "id": cup["id"],
            "capacity": cup["capacity"],
            "version": cup["version"],
            "created_at": cup["created_at"],
            "colors": colors,
            "pour_reports": reports,
            "sample_reports": samples,
        }


def find_report(cup_id: int, report_no: str) -> Optional[dict]:
    """按回报号查已入账记录（report_no 全局唯一，仍带 cup_id 语义过滤）。"""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM pour_reports WHERE report_no = ? AND cup_id = ?",
            (report_no, cup_id),
        ).fetchone()
        if row is None:
            return None
        lines = conn.execute(
            "SELECT color_index, net_weight, packages_poured FROM pour_lines"
            " WHERE report_id = ? ORDER BY id",
            (row["id"],),
        ).fetchall()
        return {
            "id": row["id"],
            "cup_id": row["cup_id"],
            "report_no": row["report_no"],
            "content_hash": row["content_hash"],
            "accepted_at": row["accepted_at"],
            "lines": [dict(line) for line in lines],
        }


def record_pour(
    cup_id: int,
    report_no: str,
    content_hash: str,
    lines: list[dict],
) -> None:
    """实倒入账：写回报、扣库存、加杯中重量，并推进版本号。

    调用方须先完成库存/规格校验并持有写锁。整包克数为整数，
    杯中分数重量的分母不变，仅分子增加 added * weight_den。
    """
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO pour_reports (cup_id, report_no, content_hash) VALUES (?, ?, ?)",
            (cup_id, report_no, content_hash),
        )
        report_id = cur.lastrowid
        for line in lines:
            conn.execute(
                "INSERT INTO pour_lines (report_id, cup_id, color_index, net_weight,"
                " packages_poured) VALUES (?, ?, ?, ?, ?)",
                (
                    report_id,
                    cup_id,
                    line["color_index"],
                    line["net_weight"],
                    line["packages_poured"],
                ),
            )
            conn.execute(
                "UPDATE packages SET remaining = remaining - ?"
                " WHERE cup_id = ? AND color_index = ? AND net_weight = ?",
                (
                    line["packages_poured"],
                    cup_id,
                    line["color_index"],
                    line["net_weight"],
                ),
            )
            conn.execute(
                "UPDATE cup_colors SET weight_num = weight_num + ? * weight_den"
                " WHERE cup_id = ? AND color_index = ?",
                (
                    line["net_weight"] * line["packages_poured"],
                    cup_id,
                    line["color_index"],
                ),
            )
        conn.execute(
            "UPDATE cups SET version = version + 1 WHERE id = ?", (cup_id,)
        )


def find_sample(cup_id: int, sample_no: str) -> Optional[dict]:
    """按取样单号查已入账记录（sample_no 全局唯一，仍带 cup_id 语义过滤）。"""
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM samples WHERE sample_no = ? AND cup_id = ?",
            (sample_no, cup_id),
        ).fetchone()
        if row is None:
            return None
        lines = conn.execute(
            "SELECT color_index, weight_num, weight_den FROM sample_lines"
            " WHERE sample_id = ? ORDER BY id",
            (row["id"],),
        ).fetchall()
        return {
            "id": row["id"],
            "cup_id": row["cup_id"],
            "sample_no": row["sample_no"],
            "grams": row["grams"],
            "content_hash": row["content_hash"],
            "total_before": Fraction(row["total_before_num"], row["total_before_den"]),
            "accepted_at": row["accepted_at"],
            "lines": [
                {
                    "color_index": line["color_index"],
                    "weight": Fraction(line["weight_num"], line["weight_den"]),
                }
                for line in lines
            ],
        }


def record_sample(
    cup_id: int,
    sample_no: str,
    content_hash: str,
    grams: int,
    total_before: Fraction,
    remaining: list[dict],
) -> None:
    """取样入账：写取样单与各色余量、扣减杯中重量，并推进版本号。

    调用方须先完成克数校验并持有写锁。remaining 为各色扣减后的精确
    余量（Fraction），与杯中重量一起落库，保证账实一致。
    """
    with get_conn() as conn:
        cur = conn.execute(
            "INSERT INTO samples"
            " (cup_id, sample_no, grams, content_hash, total_before_num,"
            "  total_before_den)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                cup_id,
                sample_no,
                grams,
                content_hash,
                total_before.numerator,
                total_before.denominator,
            ),
        )
        sample_id = cur.lastrowid
        for line in remaining:
            weight = line["weight"]
            conn.execute(
                "INSERT INTO sample_lines"
                " (sample_id, cup_id, color_index, weight_num, weight_den)"
                " VALUES (?, ?, ?, ?, ?)",
                (
                    sample_id,
                    cup_id,
                    line["color_index"],
                    weight.numerator,
                    weight.denominator,
                ),
            )
            conn.execute(
                "UPDATE cup_colors SET weight_num = ?, weight_den = ?"
                " WHERE cup_id = ? AND color_index = ?",
                (
                    weight.numerator,
                    weight.denominator,
                    cup_id,
                    line["color_index"],
                ),
            )
        conn.execute(
            "UPDATE cups SET version = version + 1 WHERE id = ?", (cup_id,)
        )


def snapshot_version(cup_id: int) -> Optional[int]:
    with get_conn() as conn:
        row = conn.execute("SELECT version FROM cups WHERE id = ?", (cup_id,)).fetchone()
        return None if row is None else row["version"]


def canonical_pour_content(cup_id: int, lines: list[dict]) -> str:
    """把实倒内容规范成确定性字符串，用于同号重送的内容比对。

    含全部色/规格（零包也展开），保证“缺省零包”与“显式零包”等价。
    """
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT color_index, net_weight FROM packages WHERE cup_id = ?"
            " ORDER BY color_index, net_weight",
            (cup_id,),
        ).fetchall()
    counts = {(line["color_index"], line["net_weight"]): line["packages_poured"] for line in lines}
    ordered = [
        [row["color_index"], row["net_weight"], counts.get((row["color_index"], row["net_weight"]), 0)]
        for row in rows
    ]
    return json.dumps(ordered, separators=(",", ":"))


def canonical_sample_content(grams: int) -> str:
    """把取样内容规范成确定性字符串，用于同号重送的内容比对。"""
    return json.dumps({"grams": grams}, separators=(",", ":"))
