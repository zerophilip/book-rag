# BookRAG — 智能書庫

一個**完全喺本機運行**嘅書庫檢索系統：

**上傳書本** → 自動解析、切塊、嵌入、索引 → 開一個 **MCP endpoint** 俾 AI 助手接入 →
AI 助手扮演導師（問答、總結、出題、批改、追蹤弱項）。

**冇雲端、冇 API key、冇 Ollama、冇 GPU、冇 Docker。** 只有 Python。

> 🔓 **唔綁死任何一個 AI 助手。** MCP 係開放標準 ——
> WorkBuddy、Claude Desktop、Cursor、Cline……任何支援 MCP 嘅客戶端都用得。
> App 入面撳「**連接 AI 助手**」會出一段文字，複製俾邊個助手都得。

---

## 最核心嘅設計決定

**呢個系統唔會自己生成答案。**

所有 MCP 工具只做兩件事：**檢索** 同 **記錄狀態**。
生成（答問、出題、批改、總結、翻譯）全部由接上嘅 AI 助手做。

好處：

- 唔需要喺本機跑任何 LLM（慳幾 GB 同大量設定）
- 答案質素由最強嘅模型負責，唔受本地細模型限制
- 系統邏輯簡單，冇「兩個模型互相打架」嘅問題
- 防幻覺規則寫死喺每個工具嘅 description 度：**搵唔到就講搵唔到，唔准用自己嘅知識補**

---

## 用戶安裝（三步）

> 用戶部機**完全唔需要裝 Python**。安裝包已經包好直譯器同所有依賴。

| 平台 | 檔案 | 點裝 | 狀態 |
|---|---|---|---|
| macOS | `BookRAG_x.y.z.dmg` | 雙擊 → 拖入 Applications → 完成 | ✅ **已實測**（1.0.0，arm64） |
| Windows | `BookRAG_x.y.z_setup.exe` | 雙擊 → 下一步到底 → 完成 | ⏳ 未 build（要喺 Windows 或 CI 出） |

1. **下載安裝包**，裝好
2. **開 BookRAG** → 撳「**加入書本**」→ 揀 PDF / EPUB / MOBI / TXT / MD / ZIP
3. **撳「連接 AI 助手」** → 撳「複製完整說明」→ 貼去你嘅 AI 助手
   （跟住佢會教你／或者直接幫你加入 MCP 設定）

之後就可以喺 AI 助手直接問書入面嘅內容。

### 第一次用要上網一次

第一次加入書本時會自動下載嵌入模型（`BAAI/bge-small-zh-v1.5`，實測 **90.3MB**）。
之後可以**完全離線**使用。

**想連第一次都唔上網？** 由一部已經用過嘅機複製模型 cache 過去：

```bash
# 目標機先開一次 app（會建立 ~/.bookrag/models）
mkdir -p ~/.bookrag/models
cp -R <來源機>/.bookrag/models/. ~/.bookrag/models/     # ⚠️ 一定要有最後嘅 /. 同 /
```

> ⚠️ 唔好用 `cp -R ~/.bookrag/models ~/.bookrag/models` —— 目標目錄已經存在，
> 會變成巢狀 `models/models/`，程式搵唔到就照樣重新下載（實測踩過）。

### 個模型係咩？

| 項目 | 實測值 |
|---|---|
| 模型 | `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`（fastembed 用 ONNX 量化版） |
| 檔案 | 225 MB（下載後放 `~/.bookrag/models/`） |
| 執行 | onnxruntime **CPU**，唔需要 GPU / CUDA |
| 維度 | 384 |
| 速度 | **9.3 ms/條**（實測 14,017 條 = 131 秒） |

⚠️ **2026-10-16 換咗模型**。舊預設 `BAAI/bge-small-zh-v1.5` 係**純中文**模型，
對英文書做中文查詢會完全失效（見陷阱 33）。呢個係香港用戶嘅致命問題，所以一定要換。

呢個模型只負責「檢索」（將文字變向量）；**生成答案嘅係接上嘅 AI 助手，唔係本地 LLM**。

### 私隱

- 書本、索引、進度**全部留喺你部電腦**（`~/.bookrag/`），**唔會上傳去任何地方**。
- 唯一嘅網絡請求係第一次下載嵌入模型。
- 冇帳號、冇登入、冇遙測。

---

## 連接 AI 助手（MCP，唔綁死一個）

MCP 係開放標準，**任何支援 MCP 嘅客戶端都用得**：WorkBuddy、Claude Desktop、
Cursor、Cline、Continue……

### 方式 A（推薦）：喺 app 入面撳「連接 AI 助手」

App **唔會**擅自改你任何 AI 嘅設定檔。佢只會彈出一段文字，入面包含：

- 呢個 MCP server 係咩、有邊 9 個工具
- 可以直接貼嘅 JSON 設定（**絕對路徑已經自動填好**）
- 接駁時嘅注意事項（stdio、要重啟、防幻覺規則）

撳「**複製完整說明**」→ 貼去你嘅 AI 助手，佢睇完就識接。
想自己貼設定檔嘅，撳「**只複製設定**」。

### 方式 B：命令行

```bash
bookrag mcp-config            # 印出要貼嘅 JSON（絕對路徑）
bookrag mcp-config --guide    # 印出完整教學文字（複製俾 AI 助手）
bookrag mcp-config --write    # [可選] 幫 WorkBuddy 用戶直接寫入設定檔
```

macOS / Linux 開發模式會出：

```json
{
  "mcpServers": {
    "smart-library": {
      "command": "/Users/你/.venv/bin/python",
      "args": ["-m", "bookrag", "mcp"]
    }
  }
}
```

打包之後（PyInstaller）會變成：

```json
{
  "mcpServers": {
    "smart-library": {
      "command": "/Applications/BookRAG.app/Contents/MacOS/BookRAG",
      "args": ["mcp"]
    }
  }
}
```

> ⚠️ 加完之後要**重啟／重新載入 MCP 連線**，新 server 先會生效。
>
> stdio 傳輸，**唔需要 token、唔需要 url、唔需要開 port**。
>
> `--write` 只係俾 WorkBuddy 用戶嘅便利選項（寫入 `~/.workbuddy-ai/mcp.json`，
> 寫入前會備份、會合併唔覆蓋其他 server）。用其他助手就唔需要佢。

---

## 開發者：安裝同執行

```bash
git clone <repo> && cd book-rag
./install.sh                      # 建 venv + 裝依賴 + 初始化資料庫
.venv/bin/bookrag serve           # 開桌面窗口
```

Windows：

```powershell
powershell -ExecutionPolicy Bypass -File install.ps1
```

### CLI 速查

```bash
bookrag init                          # 建立資料目錄同資料庫（WAL）
bookrag index book.pdf                # 加入一本書（自動解析 + 索引）
bookrag index                         # 索引書庫入面未索引嘅書
bookrag index --rebuild               # 砍掉重練
bookrag index --list-models           # 列出 41 個可用嵌入模型
bookrag convert book.epub             # 只解析成 markdown，唔索引
bookrag search "心衰竭嘅診斷準則"       # 混合檢索（向量 + 關鍵字 + RRF）
bookrag search "CHA2DS2-VASc" --json  # JSON 輸出
bookrag books                         # 列出書庫
bookrag sections <book_id>            # 列出目錄
bookrag read --book-id X --match 治療  # 讀一節完整原文
bookrag stats                         # 統計
bookrag integrity                     # 驗收：chunk 數 == FTS 數 == 向量數
bookrag remove <book_id>              # 移除一本書（三處都清）
bookrag due                           # 今日要温咩
bookrag mcp-config                    # 印出接駁任何 AI 助手嘅 JSON 設定
bookrag mcp-config --guide            # 印出完整教學文字（複製俾 AI 助手）
bookrag mcp-config --write            # [可選] 幫 WorkBuddy 用戶寫入設定檔
bookrag mcp                           # 以 stdio 跑 MCP server
```

### 測試

```bash
.venv/bin/python -m pytest tests/ -q        # 108 個單元／整合測試
./tests/e2e.sh                              # 端到端（加入 → 索引 → 檢索 → MCP → 移除）
```

> ⚠️ 如果 `pytest` 報 `PermissionError: EEXIST ... mkdir`（有啲沙盒環境唔准喺
> 系統臨時目錄 mkdir），加 `--basetemp=.tmp/pytest` 就得。

### 打包

```bash
python scripts/build_app.py              # PyInstaller onedir → dist/BookRAG.app（macOS）
./scripts/make_installer.sh              # macOS .dmg / Windows setup.exe
```

macOS 產出 `dist/BookRAG.app`（**269MB** —— 含 PyMuPDF layout 模型 50MB，見陷阱 28），dmg 壓縮後約 **130MB**。

| 要注意 | 原因 |
|---|---|
| macOS 用 `--windowed` | 出正式 `.app` bundle，Finder 雙擊 / 拖入 Applications。**實測 `--windowed` 唔會搞爛 MCP 嘅 stdio**（`Contents/MacOS/BookRAG mcp` 照通）。 |
| 自動刪 `dist/BookRAG/` | PyInstaller 同時出 COLLECT 同 BUNDLE，後者係前者副本，會多佔一倍。`.app` 自給自足。 |
| 自動改版本號 + 重簽 | PyInstaller 預設 `CFBundleShortVersionString = 0.0.0`，spec 冇 CLI 可設 → 改完 Info.plist **一定要重新 ad-hoc 簽名**，否則 macOS 當個 app 損毀。 |
| ⚠️ **arm64 only** | 本機 build 只出 Apple Silicon 版。Intel Mac 要喺 Intel 機 build（或做 universal2，但要 onnxruntime 等全部有 universal wheel）。 |
| Windows 用 `--noconsole` | 唔要黑色命令視窗。如果 MCP stdio 有問題，用 `--console` 重 build。 |

跨平台一定要用 GitHub Actions（PyInstaller **唔可以交叉編譯**）：

```bash
git tag v1.0.0 && git push --tags        # 自動出兩個平台嘅安裝包
```

---

## 架構

**整個應用係一個 Python process。** 冇 HTTP、冇 port、冇 sidecar、冇 IPC 協議。

```
┌──────────────────────────────────────────────────────────┐
│  BookRAG（單一 Python process，PyInstaller 打包）          │
│                                                          │
│  系統 WebView（macOS: WKWebView · Windows: WebView2）      │
│  純 HTML + vanilla JS（零 build step、零 CDN）             │
│            │ js_api 直接呼叫（唔經網絡）                   │
│   Python 主程序                                           │
│    ├─ Api 類別（暴露俾 JS 嘅方法）                         │
│    ├─ 背景執行緒：解析 → 切塊 → 嵌入 → 寫索引              │
│    └─ 進度用 evaluate_js() 推去前端                       │
└───────────────────────┬──────────────────────────────────┘
                        │
                  ┌─────▼─────┐
                  │ bookrag.db│  單一 SQLite（WAL）
                  │ 元資料 / FTS5 / 向量 / 進度            │
                  └─────▲─────┘
                        │
     ┌──────────────────┴──────────────────┐
     │ 同一個執行檔，用 `mcp` 參數啟動        │
     └──────────────────┬──────────────────┘
                        │ stdio
     ┌──────────────────▼──────────────────┐
     │ 任何 AI 助手 ← 生成答案 / 出題 / 批改  │
     │ （WorkBuddy / Claude / Cursor / …）   │
     └─────────────────────────────────────┘
```

**同一個執行檔，兩種啟動模式**（共用同一個 SQLite）：

- `BookRAG`（無參數）→ 開窗口（GUI）
- `BookRAG mcp` → stdio MCP server（俾任何 AI 助手接入）

### 專案結構

```
book-rag/
├── pyproject.toml
├── install.sh / install.ps1          開發者安裝
├── src/bookrag/
│   ├── config.py                     資料目錄、模型名、切塊參數
│   ├── db.py                         schema（WAL）、FTS 刪除（陷阱 23）
│   ├── cli.py                        命令列入口
│   ├── cite.py                       引用格式（統一由呢度產生）
│   ├── taxonomy.py                   科目 + 內容類型推斷
│   ├── tutor.py                      SM-2 複習排程
│   ├── mcpconfig.py                  產生 MCP 連線說明（唔綁死客戶端）
│   ├── parse/                        epub / pdf / mobi / text / archive
│   ├── index/                        chunker / embedder / builder
│   ├── retrieve/                     vector / keyword / fuse / expand / highyield
│   ├── mcp/                          server（9 個工具）+ compat
│   ├── app/                          pywebview 窗口 / api / jobs
│   └── ui/                           純 HTML + vanilla JS（零 build）
├── scripts/                          build_app.py / make_installer.sh
├── installer/bookrag.iss             Windows Inno Setup
├── .github/workflows/release.yml     macOS + Windows matrix
└── tests/                            108 個測試 + e2e.sh
```

---

## 技術選型（全部實測過）

| 層 | 選擇 | 實測依據 |
|---|---|---|
| 嵌入 | **fastembed**（CPU，onnxruntime） | 41 個模型可選；`bge-small-zh-v1.5` 92MB / 512 維 |
| 向量儲存 | **SQLite BLOB（float32）** | 26,000 × 512 × 4 = 53MB，numpy matmul 十幾毫秒 |
| 關鍵字檢索 | **SQLite FTS5 + `trigram`** | ✅ 內建支援；⚠️ 中文**必須**用 trigram |
| 融合 | **RRF**（自寫 ~20 行） | 兩路都命中嘅結果分數翻倍（0.0164 → 0.0328） |
| 桌面外殼 | **pywebview 6.x**（純 Python） | 唔使 Rust、唔使 node |
| 前後端橋接 | **pywebview `js_api`** | 完全唔需要 HTTP / port / FastAPI |
| 打包 | **PyInstaller `onedir`** | 用戶部機唔需要裝 Python |
| MCP | **官方 `mcp` 套件**（stdio） | 兼容 1.x `FastMCP` 同 2.x `MCPServer` |
| PDF 解析 | **pymupdf4llm** | 表格保真、頁碼準確、掃描版偵測 |
| EPUB 解析 | **stdlib zipfile + bs4 + lxml** | 零新增依賴 |
| MOBI 解析 | Calibre `ebook-convert`（外部，可選） | 冇裝就出白話提示 |

**唔需要**：torch、transformers、langchain、llama-index、chromadb、lancedb、
ollama、docker、node、Rust、**FastAPI / uvicorn / python-multipart**。

### 為何唔用向量資料庫

| 規模 | 記憶體 | matmul 時間 |
|---|---|---|
| 26,000 × 512 維 | 53 MB | 十幾毫秒 |
| 100,000 × 512 維 | 205 MB | ~50 ms |

呢個規模加 LanceDB / Qdrant / Milvus 係純粹增加依賴，冇任何好處。
升級臨界點約 **20 萬條 chunk**。

---

## MCP 工具（11 個）

| # | 工具 | 用途 | 有冇生成 |
|---|---|---|---|
| 1 | `list_books` | 書庫清單 | 冇 |
| 2 | `search_book` | 混合檢索（核心） | 冇 |
| 3 | `list_sections` | 一本書嘅目錄（附頁碼） | 冇 |
| 4 | `list_chapters` | **章節清單**（~57 章，唔使讀 PDF） | 冇 |
| 5 | `chapter_sections` | **一章之內嘅所有節** | 冇 |
| 6 | `read_section` | 讀整節原文（**總結／翻譯用**） | 冇 |
| 7 | `high_yield` | 高頻考點分析（純計算，**必附 caveat**） | 冇 |
| 8 | `question_sources` | **出題素材**（回傳原文，AI 助手出題） | 冇 |
| 9 | `answer_key` | **批改依據**（回傳原文，AI 助手批改） | 冇 |
| 10 | `record_progress` | 記錄弱項（SM-2） | 冇 |
| 11 | `due_review` | 今日要温咩 | 冇 |

`list_chapters` / `chapter_sections` 係 2026-10-16 加嘅（陷阱 31）。
有咗佢，AI 助手答「本書有幾章」「每章講咩」**唔使再自己讀 PDF**。

每個工具嘅 description 都帶住呢句：

> 只可以根據回傳內容作答。回傳 `found=false` 就同用戶講「書入面搵唔到」，
> 唔准用自己嘅知識補。藥名、劑量、數字、分期必須逐字引用原文。
> 每個事實都要附 citation。

### 相關度門檻（防止「亂答」）

向量路永遠都會回結果（cosine 對任何文字都有值）。冇門檻嘅話，
「今日天氣點呀」都會回一堆書本內容，AI 助手就會以為搵到嘢。

2026-10-16 用 `paraphrase-multilingual-MiniLM-L12-v2` 實測兩個語料庫：

| 語料庫 | 相關 top-1 | 無關 top-1 |
|---|---|---|
| 真書（14k 英文 chunk，**中文**查詢） | 0.656 – 0.817（10/10 命中正確章節） | 0.186 – 0.370 |
| 中文温習筆記（13 chunk） | 最低 0.449 | 0.014 – 0.190 |

→ `MIN_VEC_SCORE = 0.42`（喺 `config.py`，換模型或換語系要重新校準）。

⚠️ 0.42 係一個**窄窗**：高於無關最高 0.370（margin 0.05），低於正確最低 0.449。
呢個係「擋得住無關」同「撈得返正確」之間嘅取捨，唔可以亂改。

### 關鍵字路嘅雜訊（陷阱 34）

多詞查詢而家要求**至少命中 2 個詞**，或者命中詞長度 ≥ 6（`Framingham`、`apixaban`、
`CHA2DS2-VASc` 呢類一個就夠）。冇呢個規則嘅話，
「點樣用 Python 寫一個 web scraper」會因為書入面有 `web` 字就當成搵到。

---

## 驗收結果（2026-10-16 實測）

| 項目 | 結果 |
|---|---|
| 單元 + 整合測試 | **108 passed** |
| 端到端（e2e.sh） | **23/23 通過** |
| 20 條 query 測試集 | **正確答案全部喺 top 8** |
| 無關查詢 | **正確回 `found: false`** |
| `chunk 數 == FTS 數 == 向量數` | ✓ |
| MCP stdio handshake | ✓ 9 個工具齊全、description 有防幻覺規則 |
| 桌面窗口 | ✓ 開得到、唔 crash |
| 前端零 build step / 零 CDN | ✓ 冇 `package.json`、冇任何外部連結 |
| 前端冇技術詞 | ✓ grep 掃過「索引 / 向量 / chunk / embedding / API」= 0 命中 |
| **打包後嘅 .app（2026-10-16）** | ✓ 見下表 |

### 打包版（frozen）實測 —— macOS `dist/BookRAG.app`

**測試方法**：由 dmg 掛載點複製 `.app` 去新位置，用**最小 PATH**（`/usr/bin:/bin`，冇 Python）
加**全新空 HOME** 跑，模擬一部新電腦。

| 情境 | 結果 |
|---|---|
| `BookRAG init` | ✓ 建 DB、`journal_mode = wal` |
| `BookRAG index <書>` | ✓ 自動下載模型（11 秒）+ 索引完成，13 塊，一致性 ✓ |
| `BookRAG search` | ✓ top 1 命中，兩路都中 |
| `BookRAG mcp`（真 stdio JSON-RPC） | ✓ initialize / tools/list（9 個）/ tools/call 全通，stderr 乾淨 |
| 無關查詢防幻覺 | ✓ 正確回 `found: false` |
| GUI 直接跑 | ✓ 窗口開得到，stderr 乾淨 |
| `open BookRAG.app`（Finder 雙擊等效） | ✓ 開得到 |
| 離線（複製模型 cache） | ✓ 冇任何網絡請求，索引由 17 秒 → 0.4 秒 |
| `codesign --verify --deep` | ✓ valid on disk |

> ⚠️ `--windowed` 之後 `Contents/MacOS/BookRAG mcp` 嘅 stdio **照樣正常** —— 呢點係特登驗過嘅，
> 因為好多 GUI 打包會靜靜地搞爛 stdio，令 MCP 完全冇反應。

### 大書實測（5M 字，TASKS 2.4 驗收）

| 指標 | 結果 | 要求 |
|---|---|---|
| 書本 | 惊悚乐园（1523 節） | — |
| 字數 | **5,082,566 字** | ~5M |
| 塊數 | 9,370 | — |
| 耗時 | **125 秒** | 規格估 ~110 秒 |
| **峰值記憶體（max RSS）** | **636 MB** | **< 1GB ✓** |
| 資料庫 | 117 MB | — |
| 一致性 | chunks=fts=vectors=9370，orphans=0 | ✓ |

> 關鍵係 `EMBED_BATCH_SIZE = 16`。默認 256 會令峰值衝到 7GB 被 OOM kill（陷阱 1）。

### 真書驗證（本機 12 本藏書）

| 格式 | 書 | 結果 |
|---|---|---|
| EPUB | Quick Start Guide | 13 節 / 29,442 字 ✓ |
| EPUB | 販罪 | 371 節 / 1,141,719 字 ✓ |
| EPUB | 惊悚乐园 | 1,524 節 / 5,079,514 字 ✓ |
| EPUB | 逆思維 | 16 節 / 136,473 字 ✓ |
| EPUB | 烙印戰士 卷19（漫畫） | ✓ 正確判定「純圖片書」並出白話錯誤 |
| MOBI | 健康零食 | ✓ 經 Calibre 轉換，12 節 / 10 個表格 |
| PDF | FlexiLoan Agreement | 75 節 / 104,152 字 / **36 個表格** / 35 頁 ✓ |
| MD | 心臟內科温習筆記（測試集） | 9 節 / 13 塊 ✓ |

### 準確度測試集（三類）

| 類別 | 例子 | 結果 |
|---|---|---|
| 概念題 | 「心衰竭嘅診斷準則係咩」 | ✓ top 1 |
| 精確字串題 | 「CHA2DS2-VASc 幾多分要抗凝」 | ✓ top 1–2，兩路都中 |
| 表格題 | 「肺癌 TNM 分期表」 | ✓ top 1，`has_table=true` |

---

## 已實測陷阱（一定要保留修正）

完整 22 個喺 `LOCAL_PLAN.md` §14。以下係本實作額外發現嘅：

| # | 陷阱 | 修正 |
|---|---|---|
| **23** | **FTS5 `DELETE ... WHERE chunk_id LIKE '書#%'` 對中文完全唔 work** —— 移除書本之後 `chunks` 清咗但 FTS 索引殘留孤兒（檢索會撈到死資料） | 先由 `chunks` 拎出 `id`，再用 `chunk_id IN (...)` 精確刪除（見 `db.fts_delete`）。實測：`=` / `IN` 對中文冇問題，`LIKE` 一律 0 命中 |
| **24** | **pip 26.x 解 sdist 會 `EEXIST: file already exists, mkdir`**（實測 `proxy_tools` 必中，pywebview 嘅依賴） | 先由 sdist 手工砌一個 wheel 再裝，或者 `pip install proxy_tools` 後再 `pip install -e .`（`install.sh` 已自動 fallback） |
| **25** | **bash `$VAR` 後面緊接全形字元（`：`、`（`）會被當成變數名一部分** → `unbound variable` | 一律寫 `${VAR}：「…」`。中文 shell script 必踩 |
| **26** | **MCP 2.x 將 `FastMCP` 改名做 `MCPServer`**，`from mcp.server.fastmcp import FastMCP` 會 raise | `mcp/compat.py` 做兼容層，兩個版本都跑得（唔使釘版本） |
| **27** | **合成測試 PDF 用拉丁字型會令中文變 `·`** | pymupdf 一定要用內建 CJK 字型：`insert_text(..., fontname="china-s")` |
| **28** | **PyMuPDF ≥1.28 自帶 layout 模型，PyInstaller 預設唔收** —— 模型放喺 `pymupdf/layout/resources/onnx/`（實測 50 MB）。`pymupdf4llm/__init__.py` 係「import 得到就強制 `use_layout(True)`」，所以打包後 `.so` 在、resources 唔在 → 一解析 PDF 即 `FileNotFoundError: .../layout_rf2.4.1+imf1.yaml`。**2026-10-16 實測：加任何 PDF 都 100% 死**（`convert` 同 GUI 都死） | `build_app.py` 加 `--collect-data pymupdf` + `--copy-metadata pymupdf`；`parse/pdf.py` 加 `_layout_resources_available()` 主動檢查資源檔（唔可以只靠 ImportError）+ `use_layout(False)` 降級重試。副作用：app 218 MB → **269 MB** |
| **29** | **`pymupdf4llm` 完全冇進度回呼** —— `helpers/progress.py` 只係一條寫 stdout 嘅文字進度條，`document_layout.py:1425` 個 parse loop 又係單進程 serial。結果：一本 2009 頁 PDF 解析要 **11 分鐘**，而 `builder.add_book` 只報一次 `progress("parsing", 0, 1)` → **UI 全程 0%**，用戶以為死機 | 喺 `parse/pdf.py` 自己切批（`config.PARSE_BATCH_PAGES = 100`），每批完報 `progress(已讀頁, 總頁)`，批次之間檢查取消。實測 2009 頁 → 21 次進度更新。⚠️ 分批**唔會**搞亂頁碼（`metadata.page_number` 係真頁碼，實測 `pages=[500,501,502]` → 501/502/503）。代價：每批重新載入 layout 模型約 +0.3 秒 |
| **30** | **「取消」係假嘅，而且會講反話** —— ① 取消檢查只喺 `app/api.py` 每個檔案**開始前**做一次 → 解析中途撳「取消」**根本冇停**；② `jobs.runner` 收工後見到 cancel flag 就標 `failed` + 「用戶取消咗。」。**2026-10-16 實測：一本 2009 頁 PDF 明明完整入咗庫（2360 節 / 14017 塊 / ready），job 卻標 failed，UI 彈「加入唔到」—— 用戶以為失敗，其實成功** | ① 引入 `bookrag/cancel.py` 嘅 `Cancelled` + `CancelFn`，喺解析每批、嵌入每節設檢查點；② `index_book_dir` 取消時 **rollback**（清 chunks + FTS + sections + books rows），唔可以留低「有節冇塊」嘅爛書；③ `jobs.runner` 改成「work 正常回傳 = done」，取消由 `Cancelled` 表達 → 新增中性嘅 `cancelled` 狀態；④ UI 取消後唔即刻返主頁，等 job 真係停咗先 |
| **31** | **DB 完全冇章節結構** —— `sections.chapter` 由 markdown 標題層級推導（`parse.assign_chapters`），但 pymupdf4llm 對複雜排版嘅教科書會出錯：實測 2,360 節只有 **4 個** distinct `chapter` 值，`level` 有 2,356 節都係 6。結果 citation 變成「開頭 · REFERENCES」，而且 agent 想知「本書有幾章、每章幾頁」**冇工具**，唯有 fallback 去讀 PDF | 新增 `bookrag/outline.py`：**錨點** = PDF 書籤 level-1 頁碼 ∪ 每章開頭 `SUMMARY OF KEY POINTS` 節頁碼（實測 54 + 3 = **57 章**）；**標題** = 頁面 running header `CHAPTER N <Title>`，搵唔到先退回書籤標題。存落 `book_chapters` / `book_toc` 兩張新表，加 `list_chapters` / `chapter_sections` 兩個 MCP 工具。⚠️ 只可以**向前**搵 header（章首頁冇 header，往前搵會攞到上一章），而且章號必須遞增 |
| **32** | **空殼節污染檢索** —— `REFERENCES` / `CHAPTER OUTLINE` 冇實質內容，但長度夠長會佔好多 chunk。實測：中文查詢「甲狀腺結節惡性」嘅 top-3 有 2 條係 `~~REFERENCES~~`；全書 110 個空殼節佔咗 **3,141 個 chunk**（14,017 → 10,876） | `taxonomy.is_shell_section()` + `builder.index_book_dir` 索引時跳過（唔切塊）。⚠️ `sections` row 照寫 —— `read_section` 仲用得到 |
| **33** | **中文查唔到英文書**（🔴 香港用戶致命）—— 舊預設模型 `bge-small-zh-v1.5` 係**純中文**模型，跨語言對齊極差。實測 3 條中文查詢，正確章節分數只 0.41 / 0.47 / 0.49，**全部低於門檻 0.55** → 永遠回「搵唔到」。而 FTS 關鍵字路對英文文本亦唔會 match 中文詞 → 兩條路都死 | 換 `paraphrase-multilingual-MiniLM-L12-v2`（384 維，中英跨語言）。實測 4 個候選模型（全書 14,017 條）：舊模型正確章節 #4/#3/#3；jina-v2-base-zh #1/#2/#1 但 5 倍慢；Qwen3-Embedding-0.6B #1/#1/#1 但慢 30 倍（73 分鐘）；paraphrase-multilingual **#1/#1/#1 而且同舊模型一樣快（9.3ms/條）**。決定性驗證：10 條相關查詢全部命中正確章節。⚠️ 換模型要**全部重新嵌入**（兩個 process 分開做會令矩陣維度唔一致 → `np.vstack` 爆） |
| **34** | **單詞命中令無關查詢「搵到嘢」** —— FTS 關鍵字路逐詞 OR，任何**一個**詞命中就當搵到。實測「點樣用 Python 寫一個 web scraper」五個詞只有 `web` 命中（書入面嘅網址）就回 3 條無關結果 | `keyword_search` 加規則：多詞查詢要求**命中 ≥ 2 個詞**，或者命中詞長度 ≥ 6（`Framingham`、`apixaban`、`CHA2DS2-VASc` 一個就夠）。⚠️ 唔可以簡單要求「≥2 詞」—— 會誤殺 `Framingham 準則係咩` 呢類（中文部分 match 唔到，但英文詞好獨特） |
| **35** | **`JobManager` 讀取冇鎖 → 間歇讀到錯 row** —— 寫入有 `self._lock` 但 `get()` 冇。`check_same_thread=False` 之下，輪詢執行緒同 runner 執行緒同時用同一個連線，隱式 cursor 交錯。實測全套測試**每 6 次跑就有 1 次** `test_cancel.py` 隨機掛（`status` 讀成空字串，或者 `sqlite3.IntegrityError`） | `get()` / `recent()` 都拎鎖。⚠️ `update()` 係喺 `with` 區塊**外面**呼叫 `get()`，所以唔會死鎖。修完連跑 10 次全綠 |

---

## 已知限制

1. **「預測考題」唔可以當真。** 冇 past papers 嘅話，`high_yield` 只係基於教科書
   內部信號嘅推算（`caveat` 欄位一定會回）。最有效嘅升級係攞到官方 syllabus /
   blueprint 同任何 past papers。
2. **一次只可以處理一節。** 一本 3,000 頁嘅書，單節可能 10 萬字，要分段餵
   （`read_section` 會自動分 part）。全書翻譯要逐章跑。
3. **掃描版 PDF 要 OCR。** 系統會偵測到並報白話錯誤，但唔會自動 OCR
   （要另外裝 PaddleOCR / MinerU）。
4. **MOBI 要 Calibre。** 冇裝會出白話提示，唔會 traceback。
5. **呢個係温習工具，唔係臨床決策工具。** 所有答案附出處，用家要抽查得返。
6. **macOS 未簽名會被 Gatekeeper 攔。** 要 Apple Developer 帳號（US$99/年）做
   簽名 + 公證。未簽名嘅替代方案：用 USB / `scp` / `cp` 複製（檔案冇 quarantine
   屬性，雙擊即開）；由瀏覽器下載就會被攔。
7. **Windows 舊機可能冇 WebView2 Runtime。** 程式會偵測並彈白話提示；
   Inno Setup 安裝時亦會檢查。
8. **目前嘅 macOS 包係 arm64（Apple Silicon）only。** 喺 M 系 Mac 上面 build 只會出
   arm64 binary。Intel Mac 要喺 Intel 機上面 build，或者做 universal2（前提係
   onnxruntime / pymupdf / pyobjc 全部有 universal wheel）。
9. **Windows 安裝包未 build 過。** `installer/bookrag.iss` 同 GitHub Actions workflow
   已經寫好，但未喺真 Windows 跑過。要留意 `--noconsole` 下 MCP 嘅 stdio
   （如果冇反應，用 `python scripts/build_app.py --console` 重 build）。

---

## 授權

Proprietary — 只供個人温習使用。
