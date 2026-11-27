"""RRF 融合測試（§15）。

重點：兩路都命中嘅結果，分數要高過單路命中。
"""
from __future__ import annotations

from bookrag import config
from bookrag.retrieve.fuse import reciprocal_rank_fusion, routes_agreed


def test_rrf_formula():
    fused, _ = reciprocal_rank_fusion({"vec": [("a", 1.0)], "kw": []}, k=60)
    assert fused == [("a", 1 / 61)]


def test_rrf_both_routes_double_score():
    """實測目標：兩路都中 → 分數約為單路嘅雙倍（0.0164 → 0.0323）。"""
    routes = {"vec": [("a", 0.9), ("b", 0.8)], "kw": [("a", 5.0), ("c", 4.0)]}
    fused, detail = reciprocal_rank_fusion(routes, k=60)
    scores = dict(fused)
    rank1 = 1 / 61
    rank2 = 1 / 62
    assert abs(scores["a"] - rank1 * 2) < 1e-9      # 兩路都排第一 → 雙倍
    assert abs(scores["b"] - rank2) < 1e-9
    assert abs(scores["c"] - rank2) < 1e-9
    assert scores["a"] > scores["b"] * 1.9
    # 兩路都中嘅 a 一定排第一
    assert fused[0][0] == "a"
    assert routes_agreed(detail["a"], ["vec", "kw"])
    assert not routes_agreed(detail["b"], ["vec", "kw"])


def test_rrf_fixed_input_order():
    routes = {
        "vec": [("x", 3.0), ("y", 2.0), ("z", 1.0)],
        "kw": [("z", 9.0), ("y", 8.0), ("w", 7.0)],
    }
    fused, _ = reciprocal_rank_fusion(routes, k=60)
    order = [d for d, _ in fused]
    scores = dict(fused)
    # 兩路都中嘅 y、z 一定高過單路嘅 x、w
    assert set(order[:2]) == {"y", "z"}, order
    assert set(order[2:]) == {"x", "w"}, order
    assert scores["y"] > scores["x"] and scores["z"] > scores["w"]


def test_rrf_empty_routes():
    fused, detail = reciprocal_rank_fusion({"vec": [], "kw": []})
    assert fused == [] and detail == {}


def test_rrf_default_k_is_60():
    fused, _ = reciprocal_rank_fusion({"vec": [("a", 1.0)]})
    assert abs(fused[0][1] - 1 / (config.RRF_K + 1)) < 1e-12


def test_rrf_is_deterministic_on_ties():
    routes = {"vec": [("b", 1.0)], "kw": [("a", 1.0)]}
    first, _ = reciprocal_rank_fusion(routes)
    second, _ = reciprocal_rank_fusion(routes)
    assert first == second
    assert [d for d, _ in first] == ["a", "b"]   # 同分時按 id 排，穩定
