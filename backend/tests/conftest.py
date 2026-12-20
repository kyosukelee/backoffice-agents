import json
import shutil
from datetime import date
from pathlib import Path

import pytest

from backoffice import scenario1
from backoffice.llm import make_llm

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLES = REPO_ROOT / "sample-data"


@pytest.fixture(scope="session")
def expected_s1():
    data = json.loads((SAMPLES / "scenario1" / "expected_results.json").read_text(encoding="utf-8"))
    return {i["key"]: i for i in data["invoices"]}


@pytest.fixture(scope="session")
def plan_s1():
    return scenario1.run(SAMPLES, date(2026, 12, 4), make_llm("offline", "creator"), make_llm("offline", "reviewer"))


@pytest.fixture
def samples_copy(tmp_path):
    """元データを書き換えるテスト用に、サンプルデータを一時フォルダへ複製する。"""
    dst = tmp_path / "sample-data"
    shutil.copytree(SAMPLES, dst, ignore=shutil.ignore_patterns("scenario2", "scenario3"))
    return dst
