"""RRF（Reciprocal Rank Fusion）—— 自寫 ~20 行（§8 步驟 3）。

    score(d) = Σ 1 / (k + rank_i(d))

k = 60。兩路都命中嘅結果，分數自然翻倍（實測 0.0164 → 0.0323）。
"""
from __future__ import annotations

from .. import config


def reciprocal_rank_fusion(
        routes: dict[str, list[tuple[str, float]]],
        k: int | None = None) -> tuple[list[tuple[str, float]], dict[str, dict]]:
    """融合多條路嘅排名。

    參數
    ----
    routes: {路名: [(doc_id, 原始分數), ...]}，每條路已按好壞排序（最好喺最前）
    k:      RRF 常數，預設 60

    回傳
    ----
    ([(doc_id, rrf_score), ...] 由高到低, {doc_id: {路名_rank: int, 路名_score: float}})
    """
    k = config.RRF_K if k is None else k
    fused: dict[str, float] = {}
    detail: dict[str, dict] = {}

    for route_name, ranked in routes.items():
        for rank, (doc_id, score) in enumerate(ranked, 1):
            fused[doc_id] = fused.get(doc_id, 0.0) + 1.0 / (k + rank)
            info = detail.setdefault(doc_id, {})
            info[f"{route_name}_rank"] = rank
            info[f"{route_name}_score"] = round(float(score), 4)

    ordered = sorted(fused.items(), key=lambda x: (-x[1], x[0]))
    return ordered, detail


def routes_agreed(detail: dict, route_names: list[str]) -> bool:
    """呢個結果係咪每條路都命中（兩路都中嘅應該排最前）。"""
    return all(f"{name}_rank" in detail for name in route_names)
