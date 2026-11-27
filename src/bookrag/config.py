"""集中設定：資料目錄、模型名、切塊參數。

資料目錄預設 `~/.bookrag`，可以用環境變數 `BOOKRAG_HOME` 覆蓋
（測試同打包後嘅多用戶環境都會用得到）。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

# ── 目錄 ──────────────────────────────────────────────────────────────
HOME: Path = Path(os.environ.get("BOOKRAG_HOME") or (Path.home() / ".bookrag")).expanduser()
DB_PATH: Path = HOME / "bookrag.db"
LIBRARY_DIR: Path = HOME / "library"
UPLOADS_DIR: Path = HOME / "uploads"
MODELS_DIR: Path = HOME / "models"
CONFIG_PATH: Path = HOME / "config.json"

SCHEMA_VERSION = 2

# ── 嵌入模型 ──────────────────────────────────────────────────────────
# ⚠️ 陷阱 33：模型必須支援**跨語言**檢索（中文查詢 → 英文書）。
#    舊預設 `bge-small-zh-v1.5` 係純中文模型，對英文 chunk 嘅跨語言對齊極差：
#    實測 3 條中文查詢，正確章節分數只有 0.41 / 0.47 / 0.49 —— **全部低於門檻**，
#    即係香港用戶用中文問書，永遠回「搵唔到」。
#    2026-10-16 實測 4 個候選模型（全書 14,017 條 chunk）：
#      bge-small-zh-v1.5            512 維  10ms/條  正確章節 #4/#3/#3  0.41-0.49
#      jina-embeddings-v2-base-zh   768 維  51ms/條  正確章節 #1/#2/#1  0.44-0.58
#      Qwen3-Embedding-0.6B-Q      1024 維 280ms/條  正確章節 #1/#1/#1  0.62-0.72
#      paraphrase-multilingual-*    384 維   9ms/條  正確章節 #1/#1/#1  0.64-0.80  ← 揀呢個
#    決定性驗證（10 條相關查詢）：全部命中正確章節（8 條 #1）；
#    無關查詢 top-1 最高只 0.370 → 分界間隙 0.287。
DEFAULT_MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
KNOWN_MODELS = {
    "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2": {
        "dim": 384, "size_mb": 225, "note": "中英跨語言（預設，實測最佳）"},
    "BAAI/bge-small-zh-v1.5": {
        "dim": 512, "size_mb": 92, "note": "中文為主 —— ⚠️ 中文查英文書會失效"},
    "BAAI/bge-base-en-v1.5": {"dim": 768, "size_mb": 215, "note": "英文為主"},
    "Qwen/Qwen3-Embedding-0.6B-Q": {
        "dim": 1024, "size_mb": 1147, "note": "多語言最高質量（慢 30 倍）"},
}

# ── 切塊（§7.1） ──────────────────────────────────────────────────────
TARGET_CHARS = 700          # 目標 chunk 大細（中文約 500 token）
OVERLAP_CHARS = 120         # 重疊，避免答案被切斷

# ── 嵌入（§7.2 / §14 陷阱 1） ─────────────────────────────────────────
# ⚠️ EMBED_BATCH_SIZE 唔可以改大。默認 256 會令峰值記憶體衝到 7GB 被 OOM kill。
#    實測：bs=8 → 448MB / 105 條秒；bs=16 → 710MB / 107 條秒；bs=128 → 3.3GB / 96 條秒。
#    速度一樣，記憶體差 7 倍 → 用 16。
EMBED_BATCH_SIZE = 16
COMMIT_BATCH = 256          # 每幾多條 chunk 寫一次 DB + commit（§14 陷阱 8）

# ── 檢索（§8） ────────────────────────────────────────────────────────
RRF_K = 60
POOL_SIZE = 40              # 每路先取幾多條去融合
DEFAULT_TOP_K = 8
MAX_SECTIONS = 3            # parent 展開最多幾節
MAX_SECTION_CHARS = 60000   # 一節太長就分 part 回傳（§9.4）

# ── 解析（§7.1 / 陷阱 29） ────────────────────────────────────────────
# ⚠️ pymupdf4llm **冇進度回呼**（helpers/progress.py 只係寫 stdout 嘅文字條），
#    所以要我哋自己切批，每批完報一次進度。呢個數就係每批幾多頁。
#    實測（2009 頁 / 238MB 醫療書）：每批會重新載入 layout 模型約 +0.3 秒。
#    100 頁 → 21 批 → 多約 6 秒，換到 21 次進度更新。
#    調細 → 進度更順但更慢；調大 → 相反。50–200 都合理。
PARSE_BATCH_PAGES = 100

# ── 相關度門檻（防止「亂答」） ─────────────────────────────────────────
# ⚠️ 向量路永遠會回結果（cosine 對任何文字都有值）。冇門檻嘅話，
#    「今日天氣點呀」都會回一堆書本內容，AI 助手就會以為搵到真嘢。
#
# 2026-10-16 用 paraphrase-multilingual-MiniLM-L12-v2 實測兩個語料庫：
#   真書（14k 英文 chunk，中文查詢）：
#       相關 top-1 0.656–0.817（10/10 命中正確章節）
#       無關 top-1 0.186–0.370
#   中文温習筆記（13 chunk，中文查詢）：
#       正確節最低 0.449（「利尿劑喺心衰竭嘅角色」→ 治療節）
#       無關 top-1 0.014–0.190
#   → 要同時「擋得住無關」同「撈得返正確」，只有 0.40–0.44 呢個窄窗。
#     取 0.42：高於無關最高 0.370（margin 0.05），低於正確最低 0.449。
#   ⚠️ 換模型或者換語系一定要重新校準呢個值。
MIN_VEC_SCORE = 0.42

# 短查詢冇足夠上下文，唔應該餵太多 chunk 落向量路；長查詢就放寬。
MIN_QUERY_CHARS = 2

DEFAULT_CONFIG: dict = {
    "model": DEFAULT_MODEL,
    "default_subject": "general",
    "ui_language": "zh-HK",
}


def ensure_home() -> Path:
    """建立所有資料目錄（唔存在就建）。回傳 HOME。"""
    for d in (HOME, LIBRARY_DIR, UPLOADS_DIR, MODELS_DIR):
        d.mkdir(parents=True, exist_ok=True)
    return HOME


def load_config() -> dict:
    cfg = dict(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        try:
            cfg.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
        except (json.JSONDecodeError, OSError):
            pass  # 爛檔就用預設，唔好拋錯
    return cfg


def save_config(cfg: dict) -> None:
    ensure_home()
    CONFIG_PATH.write_text(
        json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


def model_name() -> str:
    """目前用嘅嵌入模型（環境變數 > config.json > 預設）。"""
    return os.environ.get("BOOKRAG_MODEL") or load_config().get("model") or DEFAULT_MODEL
