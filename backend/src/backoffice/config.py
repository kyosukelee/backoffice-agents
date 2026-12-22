"""設定値。モデルIDとリージョンは環境変数で差し替えられる。"""
from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    region: str
    creator_model_id: str
    reviewer_model_id: str


def settings() -> Settings:
    return Settings(
        region=os.environ.get("BEDROCK_REGION", "ap-southeast-2"),
        # AU地理の推論プロファイル（シドニーとメルボルンの間で処理される）
        creator_model_id=os.environ.get("CREATOR_MODEL_ID", "au.anthropic.claude-haiku-4-5-20251001-v1:0"),
        reviewer_model_id=os.environ.get("REVIEWER_MODEL_ID", "au.anthropic.claude-sonnet-4-6"),
    )
