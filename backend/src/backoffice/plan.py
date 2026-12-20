"""実行計画のハッシュと、元データの指紋。

承認時のハッシュと実行直前のハッシュが一致しなければ実行しない。
審査結果と画面表示用の記録は、承認の対象（実行する中身）ではないので含めない。
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .schemas import ExecutionPlan


def canonical_json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def plan_hash(plan: ExecutionPlan) -> str:
    body = plan.model_dump(mode="json", exclude={"review", "events"})
    return hashlib.sha256(canonical_json(body).encode("utf-8")).hexdigest()


def source_fingerprint(files: list[Path]) -> str:
    h = hashlib.sha256()
    for f in sorted(files, key=lambda p: p.name):
        h.update(f.name.encode("utf-8"))
        h.update(hashlib.sha256(f.read_bytes()).digest())
    return h.hexdigest()
