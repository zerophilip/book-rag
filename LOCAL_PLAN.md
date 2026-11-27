# 全本地醫療考試導師系統 — 實作規格書

> 交俾 Coding Agent 執行。讀完呢份應該唔需要再問背景問題。
>
> 版本 1.0 · 2026-10-16 · 平台：macOS / Windows / Linux（純 Python，零伺服器）

---

## 0. 一句話

一個**完全喺本機運行**嘅醫療温習系統：**網頁介面上傳書本** → 自動解析、切塊、嵌入、索引 →  
開一個 **MCP endpoint** 俾 WorkBuddy 接入 → WorkBuddy 扮演導師（問答、總結、出題、批改、追蹤弱項）。

**冇雲端、冇 API key、冇 Ollama、冇 GPU、冇 Docker。** 只有 Python。

### 最核心嘅設計決定

**呢個系統唔會自己生成答案。** 所有 MCP 工具只做兩件事：**檢索** 同 **記錄狀態**。  
生成（答問、出題、批改、總結、翻譯）全部由 WorkBuddy 做。

好處：

- 唔需要喺本機跑任何 LLM（慳幾 GB 同大量設定）
- 答案質素由最強嘅模型負責，唔受本地細模型限制
- 系統邏輯簡單，冇「兩個模型互相打架」嘅問題

---

## 1. 範圍

### 做

- **網頁介面上傳**：PDF / EPUB / MOBI / TXT / MD / ZIP → 自動轉 markdown → 索引
- 書庫管理（列表、狀態、詳情、重新索引、刪除）
- **檢索測試頁**（人手打 query 睇命中同分數）— QA 必需，唔可以省
- 混合檢索：向量（numpy）+ 關鍵字（SQLite FTS5）→ RRF 融合 → parent 展開
- **MCP server（stdio）**：9 個工具，俾 WorkBuddy 接入
- 導師狀態：弱項、複習排程（SM-2）、出題記錄

### 唔做

- ❌ 唔內建 LLM（見上面「最核心嘅設計決定」）
- ❌ 唔上雲、唔需要網絡（除咗首次下載嵌入模型）
- ❌ 唔做多用戶（單機單人；schema 預留 `owner`）
- ❌ 唔用向量資料庫（理由見 §7.3）
- ❌ 前端唔用 build step（唔裝 node / npm）

---

## 2. 技術選型（已鎖定，全部實測過）

| 層       | 選擇                                       | 實測依據                                                                     |
| ------- | ---------------------------------------- | ------------------------------------------------------------------------ |
| 語言      | Python 3.11+                             | —                                                                        |
| 嵌入      | **fastembed**（CPU，onnxruntime）           | 41 個模型可選；`bge-small-zh-v1.5` 92MB / 512 維 / 1,401 條每秒                    |
| 向量儲存    | **SQLite BLOB（float32）**                 | 26,000 × 512 × 4 = 53MB，numpy matmul 十幾毫秒                                |
| 關鍵字檢索   | **SQLite FTS5 + `trigram`**              | ✅ 內建支援；⚠️ 中文必須用 trigram（見 §14 陷阱 2）                                      |
| 融合      | **RRF**（自寫 ~20 行）                        | 兩路都命中嘅結果分數翻倍（實測 0.0164 → 0.0323）                                         |
| 桌面外殼    | **pywebview 6.x**（純 Python，用系統 WebView）  | Windows / macOS / Linux 都支援；**唔使 Rust、唔使 node**                          |
| 前後端橋接   | **pywebview `js_api`**（Python ↔ JS 直接呼叫） | **完全唔需要 HTTP、唔需要 port、唔需要 FastAPI**                                      |
| 打包      | **PyInstaller**（`onedir`）+ 平台安裝器         | 用戶部機**唔需要裝 Python**                                                      |
| 前端      | **純 HTML + vanilla JS**（webview 載入本地檔案）  | **零 build step**，唔使 node / npm / bundler                                 |
| MCP     | **官方 `mcp` 套件 `FastMCP`**（stdio）         | ✅ 已驗證：`from mcp.server.fastmcp import FastMCP`，`.run(transport="stdio")` |
| PDF 解析  | **pymupdf4llm**                          | 實測 24 個表格完整保真、頁碼準確                                                       |
| EPUB 解析 | **stdlib zipfile + bs4 + lxml**          | 實測 8 本 EPUB 全部成功                                                         |
| MOBI 解析 | Calibre 嘅 `ebook-convert`（外部，可選）         | 實測成功；冇裝就提示用戶                                                             |

### 依賴清單（`pyproject.toml`）

```toml
dependencies = [
  "pywebview>=6.2",        # 桌面窗口（用系統 WebView，唔捆綁瀏覽器）
  "fastembed>=0.9",        # 嵌入（CPU）
  "numpy>=2",              # 向量運算
  "mcp>=1.0",              # MCP server（stdio）
  "pymupdf>=1.24",         # PDF
  "pymupdf4llm>=0.0.17",   # PDF → markdown
  "beautifulsoup4>=4.12",  # EPUB / HTML
  "lxml>=5",               # 快啲嘅 HTML parser
]
```

> **唔需要**：torch、transformers、langchain、llama-index、chromadb、lancedb、ollama、  
> docker、node、Rust、**FastAPI / uvicorn / python-multipart**（因為用 js_api 橋接，冇 HTTP）。
>
> 全部 8 個依賴，冇一個係重量級。

---

## 3. 架構

**整個應用係一個 Python process。** 冇 HTTP、冇 port、冇 sidecar、冇 IPC 協議。

```
┌──────────────────────────────────────────────────────────────┐
│  BookRAG（單一 Python process，PyInstaller 打包）              │
│                                                              │
│  ┌────────────────────────────────────────────────────────┐  │
│  │ 系統 WebView（Windows: WebView2 · macOS: WKWebView）     │  │
│  │ 純 HTML + vanilla JS                                    │  │
│  └───────────────────────┬────────────────────────────────┘  │
│                          │ js_api 直接呼叫（唔經網絡）         │
│  ┌───────────────────────▼────────────────────────────────┐  │
│  │ Python 主程序                                           │  │
│  │  ├─ Api 類別（暴露俾 JS 嘅方法）                          │  │
│  │  ├─ 背景執行緒：解析 → 切塊 → 嵌入 → 寫索引              │  │
│  │  └─ 進度用 evaluate_js() 推去前端                        │  │
│  └───────────────────────┬────────────────────────────────┘  │
└──────────────────────────┼───────────────────────────────────┘
                           │
                     ┌─────▼─────┐
                     │ bookrag.db│  ← 單一 SQLite（WAL）
                     │ 元資料 / FTS5 / 向量 / 進度            │
                     └─────▲─────┘
                           │
        ┌──────────────────┴──────────────────┐
        │ 同一個執行檔，用 `mcp` 參數啟動        │
        │ （由 WorkBuddy 以 stdio 拉起）        │
        └──────────────────┬──────────────────┘
                           │ stdio
        ┌──────────────────▼──────────────────┐
        │ WorkBuddy ← 生成答案 / 出題 / 批改     │
        └─────────────────────────────────────┘
```

**同一個執行檔，兩種啟動模式**：

- `BookRAG.exe`（無參數）→ 開窗口（GUI 模式）
- `BookRAG.exe mcp` → stdio MCP server（俾 WorkBuddy）

兩個模式共用同一個 SQLite 檔（WAL mode）。

### 3.1 為何可以完全冇 HTTP

pywebview 提供 `js_api`：將一個 Python 物件暴露俾 JS，前端直接  
`await pywebview.api.method(args)`。

**好處**：

- 唔需要 port（唔會撞）、唔需要 health check、唔需要 CORS
- **冇 localhost 安全邊界問題**（根本冇監聽任何端口）
- 少三個依賴（fastapi / uvicorn / python-multipart）

**進度回報**：Python 端用 `window.evaluate_js()` 主動推去前端，唔需要 poll。

### 3.2 為何用 pywebview（而唔係 Tauri 2）

|            | **pywebview**                 | Tauri 2                        |
| ---------- | ----------------------------- | ------------------------------ |
| 語言         | **只有 Python**                 | Rust + Python（sidecar）         |
| 開發者要裝      | **只有 Python**                 | Rust + Xcode CLT / MSVC + Node |
| 用戶體驗       | double-click → 原生窗口           | 一樣                             |
| 前端程式碼      | **完全一樣**                      | 完全一樣                           |
| 安裝包        | ~300–400MB                    | ~250–350MB                     |
| 窗口質素       | 好（系統 WebView）                 | 最好                             |
| 額外功能       | —                             | 原生選單、系統匣、自動更新                  |
| **MCP 路徑** | `sys.executable`（**自己控制，簡單**） | 帶 target triple 後綴（要 Rust 端計）  |

**對呢個專案（單一內部工具、一個使用者、唔需要自動更新）  
→ pywebview 用一半力氣達到同樣效果。**

### 3.3 用戶部機完全唔需要裝 Python

PyInstaller 將 Python 直譯器同所有依賴（onnxruntime、numpy、pymupdf、WebView 綁定）  
凍結成一個資料夾，再用平台安裝器包成單一安裝檔。

> ⚠️ **用 `onedir` 唔用 `onefile`**：`onefile` 每次啟動都要將 300MB 解壓到臨時目錄，  
> 第一次開要等十幾秒——長者會以為壞咗。`onedir` + 安裝器係正路。

### 3.4 本地版最大嘅優勢（對比 Cloudflare 版）

Cloudflare 版**做唔到** PDF 解析（Worker 只有 10ms CPU、冇 native library），  
要用戶自己先用 CLI 轉 markdown 再上傳。

**本地版冇呢個限制** —— 可以直接跑 pymupdf4llm / bs4。  
所以介面**直接收 PDF / EPUB / MOBI**。

### 3.5 ⚠️ 兩個必須知嘅成本

| 成本                           | 詳情                                                                                                         |
| ---------------------------- | ---------------------------------------------------------------------------------------------------------- |
| **macOS 簽名 + 公證**            | Apple 由 Mojave 起強制公證，否則 Gatekeeper 會攔。要 Apple Developer 帳號（**US$99/年**）。未簽名嘅話長者見到「無法打開，因為來自未識別開發者」就會放棄     |
| **Windows WebView2 Runtime** | Windows 11 同新版 Windows 10 內置；舊機可能冇。**冇嘅話 pywebview 會靜靜地回退去 MSHTML（舊 IE 引擎），介面會爛** → 啟動時要檢查並提示（見 §14 陷阱 13） |

---

## 4. 專案結構

```
book-rag/
├── pyproject.toml
├── README.md
├── src/bookrag/
│   ├── __init__.py
│   ├── __main__.py                 # 入口：無參數 → 開 GUI；`mcp` → MCP server
│   ├── config.py                   # 資料目錄、模型名、切塊參數
│   ├── cli.py                      # index / search / convert / mcp-config（測試用）
│   ├── db.py                       # schema、連線、WAL 設定
│   ├── parse/
│   │   ├── __init__.py             # 按副檔名分派
│   │   ├── epub.py                 # 移植自 convert_epub.py
│   │   ├── pdf.py                  # 移植自 convert_pdf.py
│   │   ├── mobi.py                 # MOBI → Calibre → epub
│   │   ├── text.py                 # TXT / MD
│   │   └── archive.py              # ZIP
│   ├── index/
│   │   ├── chunker.py              # parent-child 切塊（表格原子）
│   │   ├── embedder.py             # fastembed 封裝（⚠️ batch_size=16）
│   │   └── builder.py              # 解析 → 切塊 → 嵌入 → 寫 DB
│   ├── retrieve/
│   │   ├── vector.py               # numpy 暴力 cosine
│   │   ├── keyword.py              # FTS5 trigram（多詞 OR）
│   │   ├── fuse.py                 # RRF
│   │   └── expand.py               # parent 展開
│   ├── mcp/
│   │   ├── server.py               # FastMCP，9 個工具（stdio）
│   │   └── tools.py
│   ├── app/                        # ── 桌面應用層（pywebview）──
│   │   ├── window.py               # create_window + start(gui=...)
│   │   ├── api.py                  # js_api 暴露俾 JS 嘅方法（薄層）
│   │   └── jobs.py                 # 背景執行緒 + evaluate_js 推進度
│   └── ui/                         # ── 前端（純 HTML/JS，零 build）──
│       ├── index.html              # 主畫面（大按鈕 + 檔案選擇器）
│       ├── library.html            # 書庫
│       ├── book.html               # 書本詳情
│       ├── search.html             # 檢索測試（收喺「進階」）
│       ├── app.js
│       └── app.css
├── scripts/
│   ├── build_app.py                # PyInstaller 打包（onedir）
│   └── make_installer.sh           # macOS .dmg / Windows 安裝器
├── installer/
│   └── bookrag.iss                 # Inno Setup 腳本（Windows）
├── .github/workflows/release.yml   # macOS + Windows 各自 build
└── tests/
    ├── test_chunker.py
    ├── test_keyword.py
    ├── test_fuse.py
    └── e2e.sh
```

### 4.1 已有嘅可用程式碼（唔好由零寫）

以下四個檔案已經寫好並實測過，**直接移植／重構成套件**：

| 現有檔案              | 移植去                             | 實測結果                          |
| ----------------- | ------------------------------- | ----------------------------- |
| `convert_epub.py` | `src/bookrag/parse/epub.py`     | 8 本 EPUB 成功；MOBI 走 calibre 成功 |
| `convert_pdf.py`  | `src/bookrag/parse/pdf.py`      | 24 個表格保真、頁碼準確、掃描版偵測           |
| `build_index.py`  | `src/bookrag/index/*` + `db.py` | 12 本 / 15,959 chunk / 154 秒   |
| `query.py`        | `src/bookrag/retrieve/*`        | 向量 + FTS5 + RRF 已驗證           |

移植時**保留**已有嘅修正（見 §14 陷阱），唔好重寫掉。

---

## 5. 資料模型

### 5.1 資料目錄

```
~/.bookrag/                 # 可用 BOOKRAG_HOME 環境變數覆蓋
├── bookrag.db              # SQLite（WAL）
├── library/<book_id>/      # 每本書嘅 markdown（逐節 + 全書）
├── uploads/                # 上傳嘅原檔（備份用）
├── models/                 # fastembed 模型 cache
└── config.json             # 用戶設定（模型名、科目等）
```

### 5.2 Schema（`src/bookrag/db.py`）

```sql
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;

CREATE TABLE IF NOT EXISTS books (
  id            TEXT PRIMARY KEY,       -- slug
  title         TEXT NOT NULL,
  subject       TEXT,                   -- 科目，見 §12
  author        TEXT,
  source_file   TEXT,                   -- 原始上傳檔名
  source_format TEXT,                   -- pdf|epub|mobi|txt|md|zip
  page_count    INTEGER,
  section_count INTEGER DEFAULT 0,
  chunk_count   INTEGER DEFAULT 0,
  chars         INTEGER DEFAULT 0,
  status        TEXT NOT NULL DEFAULT 'pending',
                -- pending|parsing|chunking|embedding|ready|failed
  error         TEXT,
  owner         TEXT,
  created_at    INTEGER NOT NULL,
  indexed_at    INTEGER
);

CREATE TABLE IF NOT EXISTS sections (
  id           TEXT PRIMARY KEY,        -- <book_id>#<ordinal>
  book_id      TEXT NOT NULL,
  ordinal      INTEGER NOT NULL,
  title        TEXT NOT NULL,
  level        INTEGER,
  chapter      TEXT,                    -- 上層標題
  page_start   INTEGER,
  page_end     INTEGER,
  content_type TEXT,                    -- 見 §12
  path         TEXT NOT NULL,           -- markdown 檔位置
  char_count   INTEGER,
  table_count  INTEGER
);
CREATE INDEX IF NOT EXISTS idx_sections_book ON sections(book_id, ordinal);

CREATE TABLE IF NOT EXISTS chunks (
  id         TEXT PRIMARY KEY,          -- <section_id>#<ordinal>
  section_id TEXT NOT NULL,
  book_id    TEXT NOT NULL,
  ordinal    INTEGER NOT NULL,
  text       TEXT NOT NULL,             -- 已加 [書 > 節] 前綴
  chars      INTEGER,
  has_table  INTEGER DEFAULT 0,
  vec        BLOB                       -- float32 bytes
);
CREATE INDEX IF NOT EXISTS idx_chunks_book ON chunks(book_id);
CREATE INDEX IF NOT EXISTS idx_chunks_section ON chunks(section_id);

-- ⚠️ 中文必須用 trigram tokenizer（見 §14 陷阱 2）
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
  text, chunk_id UNINDEXED, tokenize='trigram'
);

-- 導師層：進度（SM-2）
CREATE TABLE IF NOT EXISTS progress (
  topic         TEXT NOT NULL,
  subject       TEXT NOT NULL DEFAULT '',
  attempts      INTEGER NOT NULL DEFAULT 0,
  correct       INTEGER NOT NULL DEFAULT 0,
  ease          REAL NOT NULL DEFAULT 2.5,
  interval_days REAL NOT NULL DEFAULT 0,
  due_at        INTEGER,
  last_seen     INTEGER,
  notes         TEXT,
  PRIMARY KEY (topic, subject)
);
CREATE INDEX IF NOT EXISTS idx_progress_due ON progress(due_at);

-- 導師層：出題記錄
CREATE TABLE IF NOT EXISTS questions (
  id         INTEGER PRIMARY KEY,       -- 唔用 AUTOINCREMENT
  topic      TEXT, subject TEXT, qtype TEXT,
  question   TEXT NOT NULL, answer TEXT NOT NULL,
  citations  TEXT,                      -- JSON
  created_at INTEGER NOT NULL
);

-- 背景工作
CREATE TABLE IF NOT EXISTS jobs (
  id         TEXT PRIMARY KEY,
  kind       TEXT NOT NULL,             -- parse|index|reindex|delete
  book_id    TEXT,
  stage      TEXT,                      -- 目前階段（俾前端顯示）
  total      INTEGER DEFAULT 0,
  done       INTEGER DEFAULT 0,
  status     TEXT NOT NULL,             -- running|done|failed
  error      TEXT,
  created_at INTEGER, updated_at INTEGER
);

CREATE TABLE IF NOT EXISTS index_meta (key TEXT PRIMARY KEY, value TEXT);
-- 存：model（嵌入模型名）、built_at、schema_version
```


## 7. 索引層

### 7.1 切塊（`chunker.py`）— 最影響準確度

**Parent-child**：

- **Parent = 節**（完整 markdown，存檔案）→ 命中後餵俾 LLM 做 context
- **Child = chunk**（檢索單位）

| 參數   | 值                             | 理由            |
| ---- | ----------------------------- | ------------- |
| 目標大細 | **700 字**（中文約 500 token）      | 醫療內容精細        |
| 重疊   | **120 字**                     | 避免答案被切斷       |
| 表格   | **整個表格必須完整落喺同一個 chunk**       | 分期表／準則表切斷就廢   |
| 前綴   | 每個 chunk 前面加 `[<書名> > <節名>] ` | 大幅提升命中率，成本近乎零 |

### 7.2 嵌入（`embedder.py`）

```python
model = TextEmbedding(config.model_name)      # 預設 BAAI/bge-small-zh-v1.5
vectors = list(model.embed(texts, batch_size=16))
```

> ⚠️ **`batch_size=16` 唔可以改大。** 默認 256 會令記憶體衝到 **7GB** 被 OOM kill。  
> 實測：bs=8 → 448MB/105條秒、bs=16 → 710MB/107、bs=128 → 3.3GB/96。  
> **速度一樣，記憶體差 7 倍。**

模型選擇（`config.json` 可換；換咗要重新索引）：

| 情境       | 模型                                                            | 維度   | 大細       |
| -------- | ------------------------------------------------------------- | ---- | -------- |
| 中文為主（預設） | `BAAI/bge-small-zh-v1.5`                                      | 512  | 92 MB    |
| 英文為主     | `BAAI/bge-base-en-v1.5`                                       | 768  | 215 MB   |
| 中英混合     | `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` | 384  | 225 MB   |
| 最高質量     | `Qwen/Qwen3-Embedding-0.6B-Q`                                 | 1024 | 1,147 MB |

`bookrag index --list-models` 列出全部 41 個。

### 7.3 為何唔用向量資料庫

| 規模              | 記憶體    | matmul 時間 |
| --------------- | ------ | --------- |
| 26,000 × 512 維  | 53 MB  | 十幾毫秒      |
| 100,000 × 512 維 | 205 MB | ~50 ms    |

**呢個規模加 LanceDB / Qdrant / Milvus 係純粹增加依賴，冇任何好處。**  
SQLite BLOB + numpy 就夠。升級臨界點約 **20 萬條 chunk**，到時先考慮 ANN 索引。

### 7.4 索引流程（背景執行，更新 `jobs` 表）

```
上傳檔 → 解析成 markdown（stage: parsing）
      → 逐節切塊（stage: chunking）
      → 分批嵌入（stage: embedding，每批 256 條、commit 一次）
      → 寫 chunks + chunks_fts + 向量
      → books.status = 'ready'
```

**分批係必要嘅**：一次過做完一本 5M 字嘅書，trigram 索引喺單一 transaction 內累積會被 kill。

---

## 8. 檢索層（`src/bookrag/retrieve/`）

```
1. query 正規化（trim、全形轉半形）
2. 並行兩路：
   a. 向量路：嵌入 query → numpy cosine → top 40
   b. 關鍵字路：FTS5 trigram，**逐詞 OR** → 按命中詞數排序 → top 40
3. RRF 融合：score(d) = Σ 1 / (60 + rank_i(d))
4. 取前 8 個 chunk
5. 按 section_id 分組，最多取 3 個 section
6. 讀返呢 3 個 section 嘅完整原文（parent 展開）
7. 回傳：命中 chunk（附分數）+ section 原文 + 引用資訊
```

**實測效果**：修正多詞處理之後，同一條 query 由「只有向量命中」變成「兩路都命中」，  
RRF 分數由 **0.0164 → 0.0323**（雙倍）。兩路都同意嘅結果會被推到最頂。

---

## 9. MCP 工具規格（9 個）

**全部工具都係「檢索 + 狀態」，冇一個會生成文字。** 呢個係刻意嘅。

每個工具嘅 `description` **必須**包含：

> 只可以根據回傳內容作答。回傳 `found: false` 就同用戶講「書入面搵唔到」，唔准用自己嘅知識補。  
> 藥名、劑量、數字、分期必須逐字引用原文。

| #   | 工具                 | 用途                          | 有冇生成 |
| --- | ------------------ | --------------------------- | ---- |
| 9.1 | `list_books`       | 書庫清單                        | 冇    |
| 9.2 | `search_book`      | 混合檢索（核心）                    | 冇    |
| 9.3 | `list_sections`    | 一本書嘅目錄（附頁碼）                 | 冇    |
| 9.4 | `read_section`     | 讀整節原文（**總結／翻譯用**）           | 冇    |
| 9.5 | `high_yield`       | 高頻考點分析（純計算）                 | 冇    |
| 9.6 | `question_sources` | **出題素材**（回傳原文，WorkBuddy 出題） | 冇    |
| 9.7 | `answer_key`       | **批改依據**（回傳原文，WorkBuddy 批改） | 冇    |
| 9.8 | `record_progress`  | 記錄弱項（SM-2）                  | 冇    |
| 9.9 | `due_review`       | 今日要温咩                       | 冇    |

### 9.1 `list_books`

```json
// input
{ "subject": "cardiology" }        // 可選
// output
{ "books": [ { "book_id": "...", "title": "...", "subject": "...",
               "sections": 42, "chunks": 380, "pages": 1200,
               "status": "ready", "indexed_at": 1760000000 } ] }
```

### 9.2 `search_book`

```json
// input
{ "query": "心衰竭嘅診斷準則", "book_id": null, "subject": "cardiology", "k": 8 }
// output
{ "found": true,
  "hits": [ { "chunk_id": "...", "score": 0.032,
              "text": "...", "both_routes": true,
              "citation": "《Harrison's 21e》Ch.252 · Heart Failure: Diagnosis · p.1234" } ],
  "sections": [ { "section_id": "...", "title": "...", "citation": "...",
                  "text": "<整節原文>", "chars": 8200, "tables": 3 } ],
  "note": null }
```

搵唔到：`{ "found": false, "hits": [], "sections": [],
"note": "書庫入面搵唔到相關內容。可以試下換關鍵字，或者用 list_sections 睇下書嘅結構。" }`

### 9.3 `list_sections`

```json
{ "book_id": "harrisons-21e" }
→ { "book_id": "...", "title": "...",
    "sections": [ { "section_id": "...", "ordinal": 12, "title": "...",
                    "chapter": "...", "page_start": 1234, "page_end": 1240,
                    "content_type": "diagnosis", "chars": 8200, "tables": 3 } ] }
```

### 9.4 `read_section`

**呢個係「總結 / 翻譯」嘅核心工具，唔經檢索、直接讀原文，所以最可靠。**

```json
// input（二選一：section_id 或 match 關鍵字）
{ "book_id": "harrisons-21e", "section_id": "harrisons-21e#012" }
{ "book_id": "harrisons-21e", "match": "Heart Failure" }
// output
{ "section_id": "...", "title": "...", "citation": "...",
  "text": "<完整 markdown>", "chars": 8200,
  "truncated": false, "parts": 1 }
```

節太長（> 60,000 字）就分 part 回傳，設 `truncated: true` + `parts: N`，提供 `part` 參數讀下一段。

### 9.5 `high_yield`

**冇題庫時嘅替代方案** —— 基於書本內部信號推算。

```json
// input
{ "subject": "cardiology", "book_id": null, "top_n": 20 }
// output
{ "topics": [ { "topic": "Heart Failure",
                "signals": { "sections": 6, "books": 3, "chars": 48000,
                             "table_count": 9,
                             "markers": ["high-yield","clinical pearl","key point"] },
                "citations": ["《Harrison's》Ch.252"] } ],
  "method": "按節標題聚類 + 篇幅 + 表格數 + 強調標記加權",
  "caveat": "⚠️ 冇 past papers，呢個係教科書內部信號嘅推算，唔係真實考試分佈。" }
```

實作：正規化所有 `sections.title`，bigram 相似度 > 0.6 視為同一 topic，按上述信號加權排序。  
**`caveat` 欄位一定要回，唔可以省。**

### 9.6 `question_sources`（出題素材）

```json
// input
{ "topic": "Heart Failure", "qtype": "mcq", "n": 5, "subject": "cardiology" }
// output
{ "topic": "...", "qtype": "mcq",
  "sources": [ { "section_id": "...", "title": "...", "citation": "...",
                 "text": "<原文>", "tables": 3 } ],
  "hint": "請根據以上原文出 5 條 MCQ。每題必須附 citations，冇引用嘅題目要丟棄。",
  "found": true }
```

> **呢個工具唔出題。** 佢回傳原文素材 + 提示，由 WorkBuddy 出題。  
> 之後 WorkBuddy 應該呼叫 `record_progress` 記錄。

### 9.7 `answer_key`（批改依據）

```json
// input
{ "topic": "Heart Failure", "question": "...", "user_answer": "..." }
// output
{ "sources": [ { "citation": "...", "text": "<相關原文>" } ],
  "hint": "請對照以上原文評分，指出遺漏點，並附 citations。",
  "found": true }
```

### 9.8 `record_progress`

```json
{ "topic": "Heart Failure", "subject": "cardiology", "correct": true }
→ { "topic": "...", "attempts": 4, "accuracy": 0.75,
    "next_review": "2026-10-19", "interval_days": 3 }
```

SM-2：`correct` → `ease` 微調、`interval` 乘大；錯 → `interval` 重設為 1 日。

### 9.9 `due_review`

```json
{ "subject": "cardiology", "limit": 10 }
→ { "due": [ { "topic": "...", "due_at": 1760000000, "accuracy": 0.5, "attempts": 4 } ],
    "summary": "今日有 7 個 topic 到期，最弱係 Heart Failure（50%）" }
```

---

## 10. 桌面應用介面規格（pywebview）

### 10.0 設計原則：為長者而設

使用者係上咗年紀嘅醫生，唔熟電腦。**所有介面決定都要跟以下原則**，  
有衝突時以「長者用得順」為先，唔係以「好睇」為先。

| 原則           | 具體做法                                                 |
| ------------ | ---------------------------------------------------- |
| **唔用技術詞**    | 唔准出現「索引」「向量」「chunk」「embedding」「API」。講「正在整理書本」「已加入書庫」 |
| **字要大**      | 內文 **17px**、按鈕 **19px**、標題 **26px**（比一般桌面應用大一級）      |
| **一屏一件事**    | 主畫面只有一個拖放區 + 三個大按鈕。**冇選單列、冇分頁籤、冇側邊欄**                |
| **唔准要打字**    | 除咗書名（可由檔名自動填，可留空），介面上冇任何必填文字欄                        |
| **錯誤要講解決方法** | 每個錯誤都要有「點解決」嘅一句白話，唔准出 error code 或 traceback         |
| **睇得到進度**    | 大進度條 + 大字百分比 + 白話狀態（「正在讀取書本…」而唔係「parsing」）           |
| **完成有明確回饋**  | 大字對話框：「✓ 已加入《XXX》，可以開始問書了」                           |
| **進階功能收埋**   | 檢索測試頁收喺「進階」入面，長者唔會誤觸                                 |

**對比度**：所有文字對比度 ≥ 4.5:1。唔用淺灰字。

### 10.1 主畫面（開 app 就見到）

```
┌──────────────────────────────────────────────┐
│              智能書庫                         │  ← 26px
│                                              │
│   ┌────────────────────────────────────┐     │
│   │                                    │     │
│   │        加入書本                     │     │  ← 大按鈕（19px）
│   │        （PDF · EPUB · TXT）         │     │     佔畫面一半高
│   │                                    │     │
│   └────────────────────────────────────┘     │
│                                              │
│   已經收錄 5 本書                             │  ← 17px
│                                              │
│   ┌────────────────┐  ┌────────────────┐     │
│   │   查看書庫      │  │  連接 AI 助手   │     │  ← 19px，大按鈕
│   └────────────────┘  └────────────────┘     │
└──────────────────────────────────────────────┘
```

**⚠️ 唔用拖放，用原生檔案選擇器。** 原因有兩個：

1. **pywebview 唔支援檔案拖放**（實測：冇 `file_drop` 事件）。  
   要自己用 JS 讀 file bytes 再傳去 Python，對 50MB 嘅 PDF 唔值得。
2. **更重要：對長者嚟講，按鈕開「開啟檔案」對話框係更熟悉嘅操作。**  
   拖放要理解概念、又要精準控制滑鼠。原生選擇器人人都識。

實作：

```python
paths = window.create_file_dialog(
    webview.FileDialog.OPEN,
    allow_multiple=True,
    file_types=('書本檔案 (*.pdf;*.epub;*.mobi;*.azw3;*.txt;*.md;*.zip)',),
)
```

- **唔使揀科目**：自動由書名推斷，推斷唔到就留空（之後可以喺詳情頁改）
- **「連接 AI 助手」**：彈出一段可複製嘅教學文字（見 10.5）

### 10.2 加入書本時嘅進度畫面

處理中唔可以鎖住窗口，但主畫面要換成進度視圖：

```
┌──────────────────────────────────────────────┐
│                                              │
│      正在加入《Harrison's 21e》               │  ← 22px
│                                              │
│      ████████████████░░░░░░░░  68%           │  ← 大進度條 + 大字
│                                              │
│      正在整理書本…（第 42 節，共 61 節）        │  ← 白話，唔講 chunk
│                                              │
│      預計還要 1 分鐘                          │
│                                              │
│               [ 取消 ]                        │
└──────────────────────────────────────────────┘
```

**階段對應嘅白話**（`jobs.stage` → 顯示文字）：

| 內部 stage    | 顯示文字                 |
| ----------- | -------------------- |
| `parsing`   | 正在讀取書本…              |
| `chunking`  | 正在整理書本…              |
| `embedding` | 正在建立索引…（第 N 節，共 M 節） |
| `ready`     | 完成                   |

**⚠️ 大檔要顯示預計時間**（實測：5M 字嘅書約 110 秒）。

### 10.3 書庫頁

- 大字清單（唔用密密麻麻嘅表格）：每本書一張卡
- 每張卡顯示：書名（19px）、節數、加入日期、狀態（✓ 可用 / ⏳ 處理中 / ✗ 失敗）
- 每張卡兩個按鈕：**「查看」**、**「移除」**（移除要二次確認：「確定要移除《XXX》嗎？」）
- 失敗嘅書要顯示白話原因 + 解決方法（例如「呢個 PDF 係影印本，系統讀唔到文字。要先用 OCR 軟件轉換。」）

### 10.4 書本詳情頁

- 節清單（大字，可摺疊）
- 點一節可以睇原文
- **「進階」入面先顯示 chunk 清單**（俾維護者檢查切塊質素，長者唔會見到）

### 10.5 「連接 AI 助手」按鈕（關鍵功能）

> **設計原則：唔綁死任何一個 AI 客戶端。**
> MCP 係開放標準 —— WorkBuddy、Claude Desktop、Cursor、Cline 都用得。
> 所以呢粒掣**唔會**擅自改用戶任何 AI 嘅設定檔，只會產生一段可複製嘅文字。

按下去之後：

1. 用 `sys.executable` 取得**自己嘅絕對路徑**  
   （PyInstaller 打包後就係 `BookRAG.exe` / `BookRAG` 本身）
2. 用嗰個路徑砌出 JSON 設定：
   ```json
   { "mcpServers": { "smart-library": { "command": "<上一步嘅路徑>", "args": ["mcp"] } } }
   ```
3. 砌出一段**白話教學文字**（`mcpconfig.connection_guide()`），內容包括：
   - 呢個 server 係咩、有邊 9 個工具
   - 上面嗰段可以直接貼嘅 JSON（絕對路徑已經填好）
   - 注意事項：stdio、唔需要 token／url／port、要重啟連線、防幻覺規則
4. 彈出大字對話框顯示嗰段文字，附兩個掣：
   - **「複製完整說明」** → 複製成段文字（貼去 AI 助手）
   - **「只複製設定」** → 只複製 JSON（貼去 MCP 設定檔）
5. 複製用**系統原生工具**（macOS `pbcopy` / Windows `clip` / Linux `xclip`），  
   因為 pywebview 入面 `navigator.clipboard` 唔可靠。

> `bookrag mcp-config --write` 仍然保留，幫 WorkBuddy 用戶一鍵寫入  
> `~/.workbuddy-ai/mcp.json`（會先備份、會 merge）。純粹係**可選**嘅便利功能，
> 唔係接駁嘅唯一路徑。


**為何呢個係整個應用最重要嘅一步**：MCP 要指向一個絕對路徑，  
而呢個路徑喺長者眼中係完全陌生嘅。但因為應用自己知道自己在邊  
（`sys.executable`），所以可以自動填好——用戶只需要撳一個掣。

> 對比 Tauri：Tauri 嘅 sidecar 路徑帶 target triple 後綴  
> （`bookrag-backend-aarch64-apple-darwin`），要由 Rust 端計算。  
> pywebview 版嘅 `sys.executable` **簡單直接**，係揀呢個方案嘅其中一個實際好處。

### 10.6 檢索測試頁（收喺「進階」）

- 輸入 query → 分開顯示：向量路命中、關鍵字路命中、**RRF 融合排序**、最終 section
- **呢個頁面係整個系統質素嘅唯一量尺**，唔可以省（但可以收埋）

### 10.7 前端技術約束

- **零 build step**：純 HTML + vanilla JS。**唔准有 `package.json` / `node_modules` / bundler**
- 前端由 `create_window(url=<本地 HTML 檔案路徑>)` 載入
- **前端唔可以直接讀檔系統** —— 所有操作經 `js_api` 呼叫 Python
- **唔可以依賴任何 CDN**（用戶可能離線）→ CSS / JS 全部係本地檔案
- 唔用 React / Vue / Svelte（冇 build step 就用唔到，亦冇必要）

### 10.8 Python ↔ JS 介面（`js_api`）

前端：`await pywebview.api.<method>(...)`  
Python：`src/bookrag/app/api.py` 嘅 `Api` 類別（薄層，只呼叫 `index/` 同 `retrieve/`）

| 方法                                 | 功能                                         |
| ---------------------------------- | ------------------------------------------ |
| `get_stats()`                      | 統計（書數、chunk 數、DB 大細）                       |
| `pick_and_add_books()`             | **開原生檔案選擇器** → 開始加入書本 → 回 `job_id`         |
| `get_job(job_id)`                  | 查進度（stage / done / total / status / error） |
| `list_books()`                     | 書庫清單                                       |
| `get_book(book_id)`                | 書本詳情（含節清單）                                 |
| `get_section(book_id, section_id)` | 讀一節 markdown                               |
| `reindex_book(book_id)`            | 重新整理                                       |
| `remove_book(book_id)`             | 移除（清 markdown + DB + FTS）                  |
| `search(query, book_id=None)`      | 檢索測試（回兩路命中 + RRF 排序）                       |
| `get_mcp_guide()`                  | 產生「教任何 AI 助手點接」嘅文字 + JSON（見 10.5）        |
| `copy_to_clipboard(text)`          | 用系統原生工具複製（webview 嘅 clipboard 唔可靠）          |
| `open_folder(path)`                | 開系統檔案總管（方便用戶自己備份書庫）                        |

**進度推送**：Python 端用 `window.evaluate_js("onProgress({...})")` 主動推去前端，  
前端**唔需要 poll**。

**冇 HTTP、冇 port、冇 CORS、冇 health check、冇 localhost 安全邊界** ——  
因為根本冇監聽任何端口。

---

## 11. 引用格式 + 防幻覺規則

**引用格式（強制，統一由 `src/bookrag/cite.py` 產生）**：

```
《<書名>》<章> · <節標題> · p.<頁碼>
```

例：`《Harrison's Principles of Internal Medicine 21e》Ch.252 · Heart Failure: Diagnosis · p.1234`

**防幻覺規則（寫入每個工具嘅 description）**：

1. 只可以根據工具回傳嘅內容作答
2. 回傳 `found: false` → 必須同用戶講「書入面搵唔到」，**唔准用自己嘅知識補**
3. 藥名、劑量、數字、分期**必須逐字引用**原文，唔准改寫
4. 每個事實都要附引用

---

## 12. 分類字典

### 科目（`subject`）

`cardiology` `respiratory` `gastroenterology` `nephrology` `endocrinology`  
`haematology` `oncology` `infectious-disease` `neurology` `rheumatology`  
`dermatology` `psychiatry` `obstetrics-gynaecology` `paediatrics` `surgery`  
`orthopaedics` `emergency-medicine` `anaesthesiology` `radiology` `pathology`  
`pharmacology` `public-health` `general`

### 內容類型（`content_type`，由節標題推斷）

| 標題含                                      | content_type      |
| ---------------------------------------- | ----------------- |
| definition, 定義, overview                 | `definition`      |
| pathophysiology, 病理生理, mechanism         | `pathophysiology` |
| epidemiology, 流行病學                       | `epidemiology`    |
| clinical manifestation, symptoms, 臨床表現   | `presentation`    |
| diagnosis, investigation, 診斷, workup     | `diagnosis`       |
| staging, classification, grading, 分期, 分級 | `staging`         |
| treatment, management, therapy, 治療       | `treatment`       |
| dosage, dose, 劑量                         | `dosage`          |
| complication, 併發症                        | `complications`   |
| prognosis, 預後                            | `prognosis`       |
| prevention, screening, 預防                | `prevention`      |

推斷唔到填 `null`。`content_type` 對「只搵治療」呢類查詢好有用，唔好省。

---

## 13. 打包、安裝同接 WorkBuddy

### 13.1 開發者：build 流程（一次性設定）

```
scripts/build_app.py
  └─ PyInstaller（**onedir** 模式）打包 src/bookrag → dist/BookRAG/
       ⚠️ Windows 要 --noconsole，否則會彈黑色命令視窗
       ⚠️ 要 --add-data 打包 ui/ 前端檔案（HTML/CSS/JS）
       ⚠️ 要 hidden-import pywebview 嘅平台後端
          （macOS: pyobjc / WebKit；Windows: pythonnet / clr）
       ⚠️ 要將 fastembed 模型 cache 指去 ~/.bookrag/models（見 §14 陷阱 13）

scripts/make_installer.sh
  ├─ macOS：create-dmg / pkgbuild  → BookRAG_x.y.z.dmg
  └─ Windows：Inno Setup（installer/bookrag.iss）→ BookRAG_x.y.z_setup.exe
```

**跨平台 build 要用 GitHub Actions**：  
`.github/workflows/release.yml`，matrix 包含 `macos-latest` 同 `windows-latest`，  
各自跑 PyInstaller + 安裝器。（PyInstaller **唔可以交叉編譯**，一定要各自平台 build。）

**簽名同公證**：

- macOS：要 Apple Developer 帳號（US$99/年）+ `codesign` + `notarytool`。  
  **唔簽名嘅話長者用戶會見到「無法打開，因為來自未識別開發者」而放棄。**
- Windows：SmartScreen 警告；可以買憑證或用自簽。

### 13.2 用戶：安裝（目標係「一個動作」）

1. 下載 `BookRAG_x.y.z.dmg`（或 `BookRAG_x.y.z_setup.exe`）
2. Double-click → 拖入 Applications（或「下一步」到底）→ 完成
3. 第一次開啟：**唔需要裝 Python、唔需要 pip、唔需要任何設定**
4. 第一次加入書本時：會自動下載嵌入模型（約 92MB，需要上網一次）

> 之後可以完全離線使用。

### 13.3 連接 AI 助手（唔綁死客戶端）

**方式 A（推薦）：喺 app 入面撳「連接 AI 助手」按鈕**

- App 用 `sys.executable` 自動填好正確絕對路徑，砌出一段教學文字 + JSON
- 用戶撳「複製完整說明」→ 貼去任何支援 MCP 嘅 AI 助手
- 詳見 §10.5

**方式 B（後備）：命令行**

```bash
bookrag mcp-config            # 印出 JSON
bookrag mcp-config --guide    # 印出完整教學文字
bookrag mcp-config --write    # [可選] 幫 WorkBuddy 用戶寫入設定檔
```

```json
{
  "mcpServers": {
    "smart-library": {
      "command": "C:\\Users\\<用戶名>\\AppData\\Local\\BookRAG\\BookRAG.exe",
      "args": ["mcp"]
    }
  }
}
```

（實際路徑由 app 嘅「連接 AI 助手」按鈕或 `bookrag mcp-config` 產生，唔好手寫）

**加完之後要重啟／重新載入 MCP 連線** —— 新 MCP 唔會自動生效。
（WorkBuddy 用戶：去連接器頁面右上角撳「**信任**」。）

> stdio 傳輸，**唔需要 token、唔需要 url、唔需要開 port**。

### 13.4 未簽名嘅安裝流程（TASKS 6.6 用嘅方案）

未買 Apple Developer 帳號（US$99/年）時，macOS 嘅 Gatekeeper 會攔截由**瀏覽器下載**
嘅 app。繞過方法係**唔要 quarantine 屬性**：

**方案 A（推薦，完全冇警告）—— 離線複製**

```bash
# 打包好之後，喺 build 機：
#   dist/BookRAG/  整個資料夾
# 用 USB / scp / AirDrop（唔經瀏覽器）複製去目標機：
scp -r dist/BookRAG user@另一部機:~/Applications/

# 目標機上面：
xattr -l ~/Applications/BookRAG        # 應該冇 com.apple.quarantine
open ~/Applications/BookRAG
```

因為檔案唔係經瀏覽器下載，**冇 quarantine 屬性** → 雙擊即開，完全冇警告。

**方案 B（由瀏覽器下載，會出警告）—— 教用戶繞過**

> 1. 撳「**打開**」時會彈「無法打開，因為 Apple 無法檢查是否包含惡意軟體」
> 2. 去「**系統設定 → 私隱與保安**」→ 拉到最底 → 撳「**仍要打開**」
> 3. 再開一次就得

**方案 C（最正路，但要錢）**：買 Apple Developer 帳號 → `codesign` + `notarytool`
（見 `scripts/make_installer.sh` 尾段嘅指令）。

> ⚠️ Windows 嘅 SmartScreen 同理：可以買 code signing 憑證，或者叫用戶撳
> 「其他資訊 → 仍要執行」。

---

## 14. 已實測陷阱（一定要保留修正）

| #  | 陷阱                                                      | 修正                                                                                                |
| -- | ------------------------------------------------------- | ------------------------------------------------------------------------------------------------- |
| 1  | **fastembed 默認 `batch_size=256` → 記憶體衝 7GB 被 OOM kill** | 明確傳 `batch_size=16`（速度一樣，記憶體差 7 倍）                                                                |
| 2  | **SQLite FTS5 默認 tokenizer 搜中文 0 命中**                   | 必須 `tokenize='trigram'`；短詞（<3 字）退回 `LIKE`                                                         |
| 3  | **多詞查詢整句當短語 MATCH → 0 命中**                              | 逐詞 OR，按命中詞數排序                                                                                     |
| 4  | **PDF 內嵌 title 係垃圾**（macOS Quartz 塞 `' .pdf'`）          | 驗證：長度 ≥3、唔似檔名、唔以 `.` 開頭，否則用檔名                                                                     |
| 5  | **`pymupdf4llm` 用 `metadata.page_number`**              | 唔係 `metadata.page`                                                                                |
| 6  | **標題殘留 `**` 同 `<u>`**                                   | 正則清走                                                                                              |
| 7  | **`pages` 參數超出 PDF 頁數會拋錯**                              | clamp 落實際範圍                                                                                       |
| 8  | **一次過索引大書會被 kill**                                      | 分批：每 256 條 flush + commit                                                                         |
| 9  | **SQLite 兩個 process 併發**                                | 開 WAL mode；寫入用短 transaction                                                                       |
| 10 | **`_全書.md` 跳過規則會漏掉純 TXT 書**                             | 若冇逐節檔案，就用 `_全書.md`                                                                                |
| 11 | **MOBI 唔係純 zip，唔可以直接解**                                 | 要經 Calibre `ebook-convert` 轉 epub                                                                 |
| 12 | **前端唔可以引入 build step**                                  | 純 HTML + vanilla JS，唔用 npm                                                                        |
| 13 | **PyInstaller 凍結後模型 cache 路徑會錯**                        | 要明確設定 cache 目錄去 `~/.bookrag/models`（`TextEmbedding(model, cache_dir=...)`），否則模型解壓失敗               |
| 14 | **Windows 冇 WebView2 Runtime 會靜靜地回退去 MSHTML**           | 舊 IE 引擎會令介面完全爛（實測有文獻記錄）。啟動時用 `webview.start(gui='edgechromium')` 強制；失敗就彈白話提示叫用戶裝 WebView2 Runtime |
| 15 | **pywebview 冇檔案拖放事件**                                   | 實測原始碼冇 `file_drop`。改用 `create_file_dialog()` 開原生檔案選擇器——對長者嚟講仲好                                    |
| 16 | **PyInstaller 要 `--noconsole`（Windows）**                | 否則啟動 app 時會彈一個黑色命令視窗，長者會以為中毒                                                                      |
| 17 | **PyInstaller 要打包 pywebview 嘅平台後端**                     | macOS 要 pyobjc / WebKit；Windows 要 pythonnet / clr。漏咗會喺**用戶部機**才爆（自己部機冇事）                          |
| 18 | **PyInstaller 唔可以交叉編譯**                                 | 一定要各自平台 build（用 GitHub Actions matrix）                                                            |
| 19 | **用 `onedir` 唔好用 `onefile`**                            | onefile 每次啟動都要解壓 300MB 到臨時目錄，第一次開十幾秒，長者會以為壞咗                                                      |
| 20 | **macOS 未公證會被 Gatekeeper 攔**                            | 長者見到「無法打開，因為來自未識別開發者」就會放棄。要簽名 + 公證（US$99/年）                                                       |
| 21 | **前端唔可以依賴 CDN**                                         | 用戶下載完模型後可能完全離線。CSS / JS 要全部係本地檔案                                                                  |
| 22 | **`~/.workbuddy-ai/` 唔存在**（WorkBuddy 未裝）                | 寫 MCP 配置前要先建立父目錄，並且偵測唔到 WorkBuddy 時要出白話提示，唔好拋錯                                                    |

### 14.1 實作期間新發現嘅陷阱（2026-10-16 補）

> 呢五個係寫實作時踩到、原規格冇列出嘅。修正已經入咗程式碼，唔好改返轉頭。

| #  | 陷阱                                                      | 修正                                                                                                        |
| -- | ------------------------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| 23 | **FTS5 `DELETE FROM chunks_fts WHERE chunk_id LIKE '書#%'` 對中文完全唔 work** | 移除書本之後 `chunks` 清咗，但 FTS 索引殘留孤兒 → 檢索會撈到死資料。**先由 `chunks` 拎出 `id`，再用 `chunk_id IN (...)` 精確刪**。實測：`=` / `IN` 對中文冇問題，`LIKE` 一律 0 命中（連 ASCII 都唔穩定）。見 `db.fts_delete()` |
| 24 | **pip 26.x 解 sdist 會 `EEXIST: file already exists, mkdir`** | `proxy_tools`（pywebview 嘅依賴，只有 sdist）必中，連 `pip download` 都死。**先由 sdist 手工砌一個 wheel 再裝**，或者 `pip install proxy_tools` 之後再 `pip install -e .`（`install.sh` 已自動 fallback） |
| 25 | **bash `$VAR` 後面緊接全形字元（`：`、`（`）**                | bash 會把全形字元嘅 UTF-8 位元組當成變數名一部分 → `unbound variable: label：`。**一律寫 `${VAR}：「…」`**。寫中文 shell script 必踩 |
| 26 | **MCP 2.x 將 `FastMCP` 改名做 `MCPServer`**                 | `from mcp.server.fastmcp import FastMCP` 喺 mcp 2.x 會 raise `ModuleNotFoundError`。**寫 `mcp/compat.py` 兼容層**，1.x 用 `FastMCP`、2.x 用 `mcp.server.mcpserver.MCPServer`，兩邊都跑得，唔使釘版本 |
| 27 | **合成測試 PDF 用拉丁字型會令中文變 `·`**                        | pymupdf 預設 `helv` 唔支援 CJK → 抽出嚟嘅文字全部係 `·`，標題層級亦偵測唔到。**一定要 `insert_text(..., fontname="china-s")`**（pymupdf 內建 CJK 字型） |
| 28 | **向量路永遠有結果 → WorkBuddy 會以為搵到嘢**                     | 冇相關度門檻嘅話，「今日天氣點呀」都會回一堆書本內容。實測相關查詢 top-1 係 0.61–0.82、無關係 0.30–0.48 → **設 `MIN_VEC_SCORE = 0.55`**，低過就當搵唔到，回 `found: false`（換模型／語系要重新校準） |

### 14.2 打包期間新發現嘅陷阱（2026-10-16 補）

| # | 陷阱 | 修正 |
|---|------|------|
| 29 | **PyInstaller 凍結後 `Path(__file__).parent.parent/"ui"` 可能指錯** | `--add-data` 落嘅係 `_MEIPASS/bookrag/ui`，但 `__file__` 喺凍結環境唔保證對得上。**一定要檢查 `sys.frozen` + `sys._MEIPASS`**，兩個候選路徑都試。見 `window._resolve_ui_dir()` |
| 30 | **macOS `--onedir` 唔加 `--windowed` → 冇 `.app` bundle** | 用戶只會見到一個裸執行檔，唔可以拖入 Applications。**macOS 要加 `--windowed`**（`--osx-bundle-identifier` 只係改 ID，唔會出 bundle） |
| 31 | **`--windowed` 會唔會搞爛 MCP 嘅 stdio？**（最危險嘅未知數） | 好多 GUI 打包會令 stdout 變成 null writer → MCP 靜靜地完全冇反應。**實測：macOS `--windowed` 之後 `Contents/MacOS/BookRAG mcp` 嘅 stdio 照樣正常**（initialize / tools/list / tools/call 全通，stderr 乾淨）。Windows `--noconsole` 未實測 → 留 `--console` 逃生門 |
| 32 | **PyInstaller macOS 同時出 `BookRAG/` 同 `BookRAG.app`** | BUNDLE 係 COLLECT 嘅完整副本 → 白白多佔一倍（218MB → 436MB）。**build 完刪走 `dist/BookRAG/`**，`.app` 自給自足 |
| 33 | **`CFBundleShortVersionString` 預設 `0.0.0`，spec 冇 CLI 可設** | 要 build 後用 `plutil -replace` 改 Info.plist。⚠️ **改完會令 ad-hoc 簽名失效 → macOS 當個 app 損毀**，一定要 `codesign --force --deep --sign -` 重簽 |
| 34 | **`cp -R src/models dst/models` 當 `dst/models` 已存在 → 巢狀 `models/models/`** | `config.ensure_home()` 已經建咗 `models/`，所以直接 `cp -R` 一定中。**要 `cp -R src/models/. dst/models/`**（尾隨 `/.`）。錯咗唔會報錯，只會靜靜地重新下載 90MB |
| 35 | **`scripts/build_app.py --clean` 嘅 `shutil.rmtree` 會被沙盒批量刪除保護攔** | 刪超過 50 個檔要確認 → script 中途死，但因為 `tail` 只見到前幾行，好易誤判成「build 成功」。**背景跑打包腳本唔可靠，要前台跑並確認最後見到「✅ 打包完成」** |
| 36 | **`BAAI/bge-small-zh-v1.5` 唔係量化模型** | 實測 `model_optimized.onnx` 90.3MB、**0 個 `QuantizeLinear`/`DequantizeLinear`**、36 個 fp32 `MatMul`。`model_optimized` 係 onnxruntime **圖優化**，唔係量化。所以係 fp32 跑 CPU，唔需要 GPU |

---

## 15. 測試計劃

| 層       | 測試                    | 方法                                                  |
| ------- | --------------------- | --------------------------------------------------- |
| 單元      | chunker：**表格唔可以被切開**  | 餵含表格嘅 markdown，斷言表格完整喺同一 chunk                      |
| 單元      | chunker：重疊正確          | 相鄰 chunk 頭尾有 120 字重疊                                |
| 單元      | keyword：中文 trigram 命中 | 搜「診斷準則」要命中（用 unicode61 會 0 命中）                      |
| 單元      | keyword：多詞 OR         | 搜「A B C」三個唔相鄰嘅詞要命中                                  |
| 單元      | fuse：RRF 排序           | 固定輸入，斷言輸出順序                                         |
| 整合      | 上傳 → 索引 → 檢索 全流程      | `e2e.sh`：上傳測試書 → poll 到 ready → search 驗證           |
| 整合      | MCP server 起得         | `npx @modelcontextprotocol/inspector` 連本地 stdio     |
| **準確度** | **20 條 query 測試集**    | 每條標註正確答案喺邊個 section；斷言正確 section 喺 top 8。**最重要嘅測試** |
| 安全      | 刪書要清乾淨                | markdown 檔 + DB 記錄 + FTS 索引三處都要清                    |

**準確度測試集必須包含三類**：

1. 概念題：「心衰竭嘅診斷準則」
2. **精確字串題**：「CHA2DS2-VASc 幾多分要抗凝」（考驗關鍵字路）
3. 表格題：「TNM 分期 T3N1M0 係第幾期」（考驗表格保真）

---

## 16. 已知限制（要同用戶講清楚）

1. **「預測考題」唔可以當真。** 冇 past papers 嘅話，`high_yield` 只係基於教科書內部信號嘅推算。  
   最有效嘅升級係攞到官方 syllabus / blueprint 同任何 past papers。
2. **一次只可以處理一節。** 一本 3,000 頁嘅書，單節可能 10 萬字，要分段餵。  
   全書翻譯要逐章跑。
3. **掃描版 PDF 要 OCR。** 系統會偵測到並警告，但唔會自動 OCR（要另外裝 PaddleOCR / MinerU）。
4. **呢個係温習工具，唔係臨床決策工具。** 所有答案附出處，用家要抽查得返。

---

## 17. 附錄：MCP 工具描述範本（直接抄）

```
search_book:
  喺書庫入面做混合檢索（語意 + 關鍵字）。
  只可以根據回傳內容作答。回傳 found=false 就同用戶講「書入面搵唔到」，
  唔准用自己嘅知識補。藥名、劑量、數字、分期必須逐字引用原文。
  每個事實都要附 citation。

read_section:
  讀取某一節嘅完整原文。用嚟做總結、精簡、翻譯。
  呢個工具唔經檢索，直接讀原文，所以最可靠。
  唔可以改寫原文嘅數字同藥名。

question_sources:
  攞出題素材。呢個工具唔會出題 —— 佢回傳原文 + 提示，
  由你（WorkBuddy）根據原文出題。每題必須附 citations，
  冇引用嘅題目要丟棄。出完題應該呼叫 record_progress。

answer_key:
  攞批改依據。回傳相關原文，由你對照原文評分同指出遺漏點。
  唔准用自己嘅知識判斷對錯。
```
