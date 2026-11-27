"""向量路：numpy 暴力 cosine（§7.3）。

為何唔用向量資料庫：
  26,000 × 512 維 = 53MB，matmul 十幾毫秒；100,000 × 512 = 205MB / ~50ms。
  呢個規模加 LanceDB / Qdrant / Milvus 係純粹增加依賴，冇任何好處。
  升級臨界點約 **20 萬條 chunk**，到時先考慮 ANN 索引。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import numpy as np

from ..index.embedder import embed_one


class VectorIndex:
    """把 chunks 嘅向量載入記憶體，做暴力 cosine。

    矩陣會 cache；索引改動之後要 `reload()`。
    """

    def __init__(self, conn: sqlite3.Connection, model_name: str,
                 cache_dir: Path | None = None):
        self.conn = conn
        self.model_name = model_name
        self.cache_dir = cache_dir
        self._ids: list[str] | None = None
        self._mat: np.ndarray | None = None

    # ── 載入 ──────────────────────────────────────────────────────────
    def reload(self) -> None:
        self._ids = None
        self._mat = None

    def _ensure(self) -> None:
        if self._mat is not None:
            return
        rows = self.conn.execute(
            "SELECT id, vec FROM chunks WHERE vec IS NOT NULL").fetchall()
        if not rows:
            self._ids, self._mat = [], None
            return
        self._ids = [r["id"] for r in rows]
        mat = np.vstack([np.frombuffer(r["vec"], dtype=np.float32) for r in rows])
        norms = np.linalg.norm(mat, axis=1, keepdims=True)
        norms[norms == 0] = 1.0
        self._mat = mat / norms     # 預先正規化 → cosine = 點積

    @property
    def size(self) -> int:
        self._ensure()
        return len(self._ids or [])

    # ── 查詢 ──────────────────────────────────────────────────────────
    def search(self, query: str, k: int, book_id: str | None = None,
               book_ids: set[str] | None = None) -> list[tuple[str, float]]:
        """暴力 cosine。

        `book_id` 係單本書嘅便利參數；`book_ids` 係多本（例如一個科目有幾本書）。
        """
        self._ensure()
        if not self._ids or self._mat is None:
            return []
        q = np.asarray(embed_one(query, self.model_name, self.cache_dir),
                       dtype=np.float32)
        norm = np.linalg.norm(q)
        if norm:
            q = q / norm
        scores = self._mat @ q

        allowed = book_ids if book_ids is not None else (
            {book_id} if book_id else None)
        if allowed:
            ids_in = ",".join("?" * len(allowed))
            present = {r["id"] for r in self.conn.execute(
                f"SELECT id FROM chunks WHERE book_id IN ({ids_in})",
                list(allowed))}
            if not present:
                return []
            mask = np.fromiter((i in present for i in self._ids),
                               dtype=bool, count=len(self._ids))
            if not mask.any():
                return []
            scores = np.where(mask, scores, -np.inf)

        k = max(1, min(k, len(scores)))
        top = np.argpartition(-scores, k - 1)[:k]
        top = top[np.argsort(-scores[top])]
        return [(self._ids[i], float(scores[i])) for i in top
                if np.isfinite(scores[i])]
