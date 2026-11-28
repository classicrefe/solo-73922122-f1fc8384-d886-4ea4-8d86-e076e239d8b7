"""pytest 夹具：每个测试使用独立临时 SQLite 库。"""

from __future__ import annotations

import importlib

import pytest
from fastapi.testclient import TestClient


@pytest.fixture()
def client(tmp_path, monkeypatch):
    # 切换数据库路径后重载模块，确保建表与连接都指向临时库。
    import app.database as database

    monkeypatch.setattr(database, "DB_PATH", tmp_path / "test_ink.db")
    import app.main as main

    importlib.reload(main)
    database.init_db()
    with TestClient(main.app) as test_client:
        yield test_client, main, database


def make_cup_payload():
    # 配比 (1,1)，现状 10/7，容量 300。
    # 最小可行 k=12：青补 2g 用 2g 包、品红补 5g 用 5g 包，共加 7g（最轻）。
    return {
        "capacity": 300,
        "colors": [
            {
                "name": "青",
                "ratio": 1,
                "weight": 10,
                "packages": [
                    {"net_weight": 50, "remaining": 4},
                    {"net_weight": 2, "remaining": 6},
                ],
            },
            {
                "name": "品红",
                "ratio": 1,
                "weight": 7,
                "packages": [
                    {"net_weight": 30, "remaining": 5},
                    {"net_weight": 5, "remaining": 8},
                ],
            },
        ],
    }
