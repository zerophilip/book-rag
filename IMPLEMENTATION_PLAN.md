# 醫療考試導師 RAG — 實作規格書

> 交俾 Coding Agent 執行嘅完整規格。讀完呢份文件應該唔需要再問任何背景問題。
>
> 版本：1.0 · 2026-10-16 · 目標平台：Cloudflare Workers

---

## 0. 一句話講清楚要起咩

一個**醫療考試温習系統**：上傳書本 markdown → 自動切塊索引 → 提供網頁介面管理同測試 → 同時開一個 **MCP endpoint** 俾 WorkBuddy 接入，令 WorkBuddy 可以扮演導師（問答、總結、出題、批改、追蹤弱項）。

**呢個系統唔會自己答問題。** 佢只負責「檢索 + 提供原文 + 記錄進度」，生成答案嘅係 WorkBuddy（LLM）。呢個分工係刻意嘅：本地/雲端唔需要跑 LLM，成本大減，而且答案質素由最強嘅模型負責。

---

## 1. 範圍

### 做（In scope）

- 上傳 `.md` / `.txt` / `.zip`（內含多個 .md）→ 解析成節 → 切塊 → 嵌入 → 索引
- 書庫管理介面（列表、狀態、刪除、重新索引）
- 檢索測試介面（人手打 query 睇命中結果同分數）— **QA 必需，唔可以省**
- REST API（俾介面同本地 CLI 用）
- MCP endpoint（Streamable HTTP + Bearer token）
- 導師層資料：弱項、複習排程、出題記錄

### 唔做（Out of scope）

- ❌ **唔喺 Worker 做 PDF/EPUB 解析**。理由：Worker 冇 native library，而且每次調用 CPU 限制（Free 10ms）根本做唔到。解析由本地 CLI 負責（見 §11）。
- ❌ 唔內建 LLM 生成答案（除咗 MCP 工具內部要 LLM 嘅 `make_questions` / `grade_answer`，見 §8.7、§8.8）
- ❌ 唔做多租戶（單一醫生使用；但 schema 要預留 `owner` 欄位）

---

## 2. 技術選型（已決定，唔使再揀）

| 層         | 選擇                                                                            | 理由                            |
| --------- | ----------------------------------------------------------------------------- | ----------------------------- |
| 運算        | Cloudflare Workers（**需要 Paid 方案 US$5/月**）                                     | 見 §3 前置條件                     |
| 前端        | Cloudflare Pages 或 Worker Static Assets（Vite + React 或純 HTML/JS）              | 同帳號、免費                        |
| 物件儲存      | R2（原始 markdown + 每節原文）                                                        | 免費 10GB、免 egress 費            |
| 關聯資料      | D1（書、節、chunk、進度、出題）                                                           | SQLite、支援 SQL、免費層夠用           |
| 向量庫       | Vectorize                                                                     | 同帳號、1024 維、支援 metadata filter |
| Embedding | Workers AI `@cf/baai/bge-m3`（1024 維）                                          | 中英兼備、免費層 10,000 Neurons/日     |
| 關鍵字檢索     | D1 `LIKE` 查詢（**唔靠 FTS5**，見 §7.3）                                              | 避開 FTS5 可用性嘅不確定性              |
| 重排序       | Reciprocal Rank Fusion（RRF，自寫 ~20 行）；reranker 模型列為 optional                   | 避免依賴未驗證嘅模型 id                 |
| 非同步索引     | Cloudflare Queues（Paid 方案包含）                                                  | 一本書幾萬 chunk，一定要分批             |
| MCP       | `agents` SDK（`McpAgent`，Streamable HTTP）                                      | Cloudflare 官方 remote MCP 方案   |
| 認證        | MCP：`Authorization: Bearer <TOKEN>`；介面：Cloudflare Access（Zero Trust 免費 50 用戶） | MCP 客戶端唔支援 Access 登入流程        |

---

## 3. 前置條件（開工前必須完成）

1. **Cloudflare Workers Paid 方案（US$5/月）** — 必要，唔係 optional。原因：
   - Vectorize 免費層只有 5M stored vector dimensions ≈ 4,880 條 chunk（1024 維）。醫療教科書 5 本 × 2,000 頁 ≈ **26,000 條 chunk**，免費層放唔落。
   - Free 方案每次調用只有 10ms CPU，做唔到切塊同批次嵌入。
   - Queues 需要 Paid。
2. `npx wrangler whoami` 確認已登入。
3. Node.js 20+、npm。
4. 建立資源：`npx wrangler r2 bucket create med-rag-books`、`npx wrangler d1 create med-rag`、`npx wrangler vectorize create med-rag-chunks --dimensions=1024 --metric=cosine`、`npx wrangler queues create med-rag-ingest`。
5. 產生一個長隨機 `MCP_TOKEN`（`openssl rand -hex 32`），用 `wrangler secret put MCP_TOKEN` 寫入。

---

## 4. Repo 結構

```
med-rag/
├── wrangler.toml
├── package.json
├── migrations/
│   └── 0001_init.sql              # D1 schema（見 §6.1）
├── src/
│   ├── index.ts                   # Worker entry：路由分派
│   ├── routes/
│   │   ├── books.ts               # 書庫 CRUD
│   │   ├── upload.ts              # 上傳（md/txt/zip）
│   │   ├── search.ts              # 檢索測試 API
│   │   └── progress.ts            # 進度 API
│   ├── ingest/
│   │   ├── producer.ts            # 上傳後：解析節、寫 D1、投 Queue
│   │   ├── consumer.ts            # Queue consumer：切塊、嵌入、寫 Vectorize/D1
│   │   ├── chunker.ts             # 切塊邏輯（§7.2）
│   │   └── embedder.ts            # Workers AI 批次嵌入（§7.4）
│   ├── retrieval/
│   │   ├── vector.ts              # Vectorize 查詢
│   │   ├── keyword.ts             # D1 LIKE 關鍵字查詢
│   │   ├── fuse.ts                # RRF 融合
│   │   └── expand.ts              # parent 展開（讀 R2）
│   ├── mcp/
│   │   ├── agent.ts               # McpAgent 定義 + 9 個工具（§8）
│   │   └── auth.ts                # Bearer token 驗證
│   └── lib/
│       ├── citation.ts            # 統一引用格式（§9）
│       └── markdown.ts            # markdown 解析（標題、表格）
├── web/                           # 前端（Vite）
│   ├── index.html
│   └── src/
│       ├── Upload.tsx
│       ├── Library.tsx
│       ├── BookDetail.tsx
│       └── SearchTester.tsx
├── cli/
│   ├── convert_epub.py            # 已存在，見 §11
│   ├── convert_pdf.py             # 已存在，見 §11
│   └── push.py                    # 轉換 + 上傳一條龍
└── tests/
    ├── chunker.test.ts
    ├── fuse.test.ts
    └── e2e.sh
```

---

## 5. 系統架構

```
[本地 CLI]  書本 → markdown（convert_epub.py / convert_pdf.py）
     │  push.py 上傳
     ▼
[Worker] POST /api/books ──► R2（原文）+ D1（books/sections）
     │                         │
     │                         └──► Queue（每節一條訊息）
     ▼
[Queue Consumer] 切塊 → Workers AI 嵌入 → Vectorize + D1(chunks)
     │
     ▼
[檢索] 向量路（Vectorize） + 關鍵字路（D1 LIKE） → RRF 融合 → parent 展開（R2）
     │
     ├──► REST /api/search（介面測試用）
     └──► MCP /mcp（WorkBuddy 接入，9 個工具）
                    │
                    ▼
            [WorkBuddy] 生成答案、出題、批改、總結
```

---

## 6. 資料模型

### 6.1 D1 Schema（`migrations/0001_init.sql`）

```sql
-- 書
CREATE TABLE books (
  id            TEXT PRIMARY KEY,        -- slug，例如 harrisons-21e
  title         TEXT NOT NULL,
  subject       TEXT,                    -- 科目，見 §10
  author        TEXT,
  source_format TEXT,                    -- md | txt | zip
  page_count    INTEGER,
  section_count INTEGER DEFAULT 0,
  chunk_count   INTEGER DEFAULT 0,
  status        TEXT NOT NULL DEFAULT 'uploaded',
                                         -- uploaded|chunking|embedding|ready|failed
  error         TEXT,
  owner         TEXT,                    -- 預留多用戶
  created_at    INTEGER NOT NULL,
  indexed_at    INTEGER
);

-- 節（parent，檢索命中後展開嘅單位）
CREATE TABLE sections (
  id            TEXT PRIMARY KEY,        -- <book_id>#<ordinal>
  book_id       TEXT NOT NULL,
  ordinal       INTEGER NOT NULL,
  title         TEXT NOT NULL,
  level         INTEGER,                 -- markdown 標題層級
  chapter       TEXT,                    -- 所屬章（上層標題）
  page_start    INTEGER,
  page_end      INTEGER,
  content_type  TEXT,                    -- 見 §10
  r2_key        TEXT NOT NULL,           -- 原文 markdown 喺 R2 嘅位置
  char_count    INTEGER,
  table_count   INTEGER
);
CREATE INDEX idx_sections_book ON sections(book_id, ordinal);

-- chunk（child，檢索單位）
CREATE TABLE chunks (
  id            TEXT PRIMARY KEY,        -- <section_id>#<ordinal>
  section_id    TEXT NOT NULL,
  book_id       TEXT NOT NULL,
  ordinal       INTEGER NOT NULL,
  text          TEXT NOT NULL,           -- 已加 section 前綴（見 §7.2）
  tokens        INTEGER,
  has_table     INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX idx_chunks_book ON chunks(book_id);
CREATE INDEX idx_chunks_section ON chunks(section_id);

-- 導師層：進度（SM-2 間隔重複）
CREATE TABLE progress (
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
CREATE INDEX idx_progress_due ON progress(due_at);

-- 導師層：出題記錄
CREATE TABLE questions (
  id         INTEGER PRIMARY KEY,        -- 唔用 AUTOINCREMENT（省一行寫入）
  topic      TEXT,
  subject    TEXT,
  qtype      TEXT,                       -- mcq|saq|viva
  question   TEXT NOT NULL,
  answer     TEXT NOT NULL,
  citations  TEXT,                       -- JSON
  created_at INTEGER NOT NULL
);

-- 索引任務
CREATE TABLE jobs (
  id         TEXT PRIMARY KEY,
  book_id    TEXT NOT NULL,
  kind       TEXT NOT NULL,              -- index|reindex|delete
  total      INTEGER DEFAULT 0,
  done       INTEGER DEFAULT 0,
  status     TEXT NOT NULL,              -- running|done|failed
  error      TEXT,
  created_at INTEGER,
  updated_at INTEGER
);
CREATE INDEX idx_jobs_book ON jobs(book_id, created_at DESC);
```

> ⚠️ **唔好用 `AUTOINCREMENT`**：D1 每次寫入都計行數額度，索引同 `sqlite_sequence` 都會各加一行。加索引前想清楚係咪真係需要。

### 6.2 Vectorize metadata（每個 vector 帶）

```json
{
  "chunk_id": "harrisons-21e#12#3",
  "section_id": "harrisons-21e#12",
  "book_id": "harrisons-21e",
  "subject": "cardiology",
  "chapter": "Chapter 252",
  "section_title": "Heart Failure: Diagnosis",
  "page_start": 1234,
  "content_type": "diagnosis",
  "has_table": true
}
```

> Vectorize metadata 只支援 string / number / boolean，唔可以嵌套 object。`has_table` 用 0/1。

### 6.3 R2 key 規範

```
books/<book_id>/_source.md            # 上傳嘅原始 markdown（或合併後）
books/<book_id>/sections/<ordinal>.md # 每節原文（parent 展開用）
books/<book_id>/meta.json             # 書本 metadata
```

---

## 7. 索引流程

### 7.1 上傳 → 節（producer）

1. 接收 `multipart/form-data`，欄位 `file`（.md/.txt/.zip）同 `subject`、`title`（可選）。
2. 檢查：檔案 ≤ 50MB；`.zip` 內只接受 `.md` / `.txt`。
3. 解析 markdown 標題層級（`^#{1,6}\s`）切成節。**第一層 `#` 視為章，第二層 `##` 視為節**；若全書只有 `#`，就以 `#` 為節。
4. 太短嘅節（< 200 字）併入上一節（封面、版權頁）。
5. 每節寫入 R2 `books/<book_id>/sections/<ordinal>.md`。
6. 寫入 D1 `books` / `sections`。
7. 每節投一條 Queue 訊息 `{ book_id, section_id, ordinal }`。
8. 回傳 `{ book_id, job_id }`，介面開始 poll `GET /api/jobs/<job_id>`。

### 7.2 切塊（chunker）— **呢個係最影響準確度嘅部分**

**Parent-child 策略**：

- **Parent = 節**（完整原文，存 R2）→ 檢索命中後餵俾 LLM 做 context
- **Child = chunk**（約 400–600 token）→ 真正做檢索嘅單位

參數：

| 參數   | 值                                    | 理由               |
| ---- | ------------------------------------ | ---------------- |
| 目標大小 | 400–600 tokens                       | 醫療內容精細，太大會撈到無關段落 |
| 重疊   | 約 80 tokens                          | 避免答案被切斷          |
| 表格   | **整個表格必須完整落喺同一個 chunk，唔可以切開**        | 分期表／準則表切斷就廢      |
| 前綴   | 每個 chunk 文字前面加 `[<書名> > <章> > <節>] ` | 大幅提升檢索命中率，成本近乎零  |

**唔可以切喺表格中間**：偵測連續以 `|` 開頭嘅行視為表格區塊，遇到表格就強制整個區塊放入同一個 chunk（即使超標）。

輸出：`{ chunk_id, section_id, text, tokens, has_table }`

### 7.3 關鍵字檢索（**唔用 FTS5**）

因為 FTS5 喺 D1 嘅可用性未經確認，**唔好依賴佢**。改用最直接嘅做法：

```sql
SELECT id, section_id, book_id, text
FROM chunks
WHERE book_id = ?1
  AND text LIKE '%' || ?2 || '%'
LIMIT 50;
```

- 呢條路嘅唯一目的係**補捉精確字串**（藥名 `vancomycin`、評分 `CHA2DS2-VASc`、數字 `1.5 mg/kg`、分期 `T3N1M0`），語意檢索做唔到。
- 若 query 有多個詞，逐個詞查再合併（OR），按命中詞數排序。
- 若之後發現掃描太慢（> 1s），**升級路徑**（唔好一開始就做）：
  1. 先驗證 D1 是否支援 FTS5：`CREATE VIRTUAL TABLE t USING fts5(x);` 試跑。
  2. 若支援 → 建 FTS5 表，改用 `MATCH`。
  3. 若唔支援 → 自建倒排索引表 `terms(term, chunk_id, book_id, tf)`，英文按詞切、中文用 bigram。

### 7.4 嵌入（embedder）

```ts
const res = await env.AI.run('@cf/baai/bge-m3', { text: batch }); // batch ≤ 100
// res.data → number[][]，每條 1024 維
await env.VECTORIZE.upsert(vectors); // 每批 ≤ 1000
```

- Queue consumer 每次處理**一個節**（一個節通常 5–40 個 chunk），唔會撞 CPU 限制。
- 寫入 Vectorize + D1 `chunks` + 更新 `jobs.done`。
- 全部節完成 → `books.status = 'ready'`、`indexed_at`。

### 7.5 檢索流程（`/api/search` 同 MCP 共用）

```
1. query 正規化（trim、全形轉半形）
2. 並行兩路：
   a. 向量路：嵌入 query → Vectorize.query(topK=30, filter, returnMetadata='all')
   b. 關鍵字路：D1 LIKE（§7.3），top 50
3. RRF 融合：
   score(d) = Σ 1 / (60 + rank_i(d))       # 常數 60 係標準值
   兩路都有 → 分數相加（天然提升）
4. 取前 8 個 chunk
5. 按 section_id 分組，最多取 3 個 section
6. 由 R2 讀返呢 3 個 section 嘅完整原文（parent 展開）
7. 回傳：命中 chunk（附分數）+ 所屬 section 原文 + 引用資訊
```


**可選升級**：步驟 3 之後加 reranker。**開工前必須先驗證** Workers AI 有咩 reranker 模型可用（`@cf/baai/bge-reranker-base` 未經確認）；若冇，就跳過，RRF 已經夠用。**唔准估模型 id。**

---

## 8. MCP 工具規格（9 個）

全部工具**必須**遵守：

1. 每個事實性回傳都要附引用（見 §9）
2. 搵唔到就回 `found: false` + 建議，**唔准編**
3. 工具描述（description）要寫明：「只可根據回傳內容作答；回傳 `found: false` 就同用戶講書入面搵唔到」

| #   | 工具                | 用途                     |
| --- | ----------------- | ---------------------- |
| 8.1 | `list_books`      | 書庫清單                   |
| 8.2 | `search_book`     | 語意 + 關鍵字檢索（核心）         |
| 8.3 | `list_sections`   | 一本書嘅目錄（附頁碼）            |
| 8.4 | `read_section`    | 讀整節原文（**總結／翻譯用，唔靠檢索**） |
| 8.5 | `high_yield`      | 高頻考點分析                 |
| 8.6 | `make_questions`  | 生成練習題                  |
| 8.7 | `grade_answer`    | 批改答案                   |
| 8.8 | `record_progress` | 記錄弱項                   |
| 8.9 | `due_review`      | 今日要温咩                  |

### 8.1 `list_books`

```json
// input
{ "subject": "cardiology" }   // 可選
// output
{ "books": [ { "book_id": "...", "title": "...", "subject": "...",
               "sections": 42, "chunks": 380, "pages": 1200,
               "status": "ready", "indexed_at": 1760000000 } ] }
```

### 8.2 `search_book`

```json
// input
{ "query": "心衰竭嘅診斷準則", "book_id": null, "subject": "cardiology", "k": 8 }
// output
{
  "found": true,
  "hits": [
    { "chunk_id": "...", "score": 0.032,
      "text": "...", "citation": "《Harrison's 21e》第 252 章 · Heart Failure: Diagnosis · p.1234" }
  ],
  "sections": [
    { "section_id": "...", "title": "Heart Failure: Diagnosis",
      "citation": "...", "text": "<整節原文>" }
  ],
  "note": null
}
```

若無命中：`{ "found": false, "hits": [], "sections": [], "note": "書庫入面搵唔到相關內容。可以試下換關鍵字，或者用 list_sections 睇下書嘅結構。" }`

### 8.3 `list_sections`

```json
// input
{ "book_id": "harrisons-21e" }
// output
{ "book_id": "...", "title": "...",
  "sections": [ { "section_id": "...", "ordinal": 12, "title": "...",
                  "chapter": "...", "page_start": 1234, "page_end": 1240,
                  "content_type": "diagnosis", "chars": 8200, "tables": 3 } ] }
```

### 8.4 `read_section`

**呢個工具係「總結 / 翻譯」用例嘅核心，唔經檢索，直接讀原文，所以最可靠。**

```json
// input
{ "book_id": "harrisons-21e", "section_id": "harrisons-21e#12" }
// 或者用 ordinal / 標題關鍵字定位：
{ "book_id": "harrisons-21e", "match": "Heart Failure" }
// output
{ "section_id": "...", "title": "...", "citation": "...",
  "text": "<完整 markdown 原文>", "chars": 8200,
  "truncated": false, "parts": 1 }
```

- 若節太長（> 60,000 字），分 part 回傳並設 `truncated: true` + `parts: N`，提供 `part` 參數讀下一段。

### 8.5 `high_yield`

**用途**：冇題庫時嘅替代方案。基於書本內部信號推算高頻考點。

```json
// input
{ "subject": "cardiology", "book_id": null, "top_n": 20 }
// output
{
  "topics": [
    { "topic": "Heart Failure", "signals": {
        "sections": 6,              // 幾多節講呢個 topic
        "books": 3,                 // 幾多本書都講（跨書共識）
        "chars": 48000,             // 總篇幅
        "table_count": 9,           // 幾多個表格（考題最愛）
        "markers": ["high-yield", "clinical pearl", "key point"]  // 書入面嘅強調標記
      },
      "citations": ["《Harrison's》Ch.252", "《Davidson's》Ch.16"] }
  ],
  "method": "按節標題聚類 + 篇幅 + 表格數 + 強調標記加權",
  "caveat": "⚠️ 冇 past papers，呢個係教科書內部信號嘅推算，唔係真實考試分佈。"
}
```

實作：對所有 `sections.title` 做正規化聚類（小寫、去標點、bigram 相似度 > 0.6 視為同一 topic），再按上述信號加權排序。**`caveat` 欄位一定要回，唔可以省。**

### 8.6 `make_questions`

```json
// input
{ "topic": "Heart Failure", "qtype": "mcq", "n": 5,
  "book_id": null, "subject": "cardiology" }
// output
{ "questions": [
    { "qtype": "mcq", "stem": "...", "options": ["A...","B...","C...","D..."],
      "answer": "B", "explanation": "...",
      "citations": ["《Harrison's》Ch.252 · p.1234"] } ],
  "source_note": "全部題目由以下原文生成：..." }
```

實作：先用 `search_book` 撈相關段落 → 呼叫 LLM（Workers AI 或外部 API）生成 → **強制每題附 citations**，冇引用嘅題目丟棄。

### 8.7 `grade_answer`

```json
// input
{ "topic": "Heart Failure", "question": "...", "user_answer": "..." }
// output
{ "verdict": "partial", "score": 0.6,
  "missing_points": ["冇提到 BNP 嘅 cut-off"],
  "citations": ["《Harrison's》Ch.252 · p.1235"],
  "follow_up": "BNP 幾多以上算異常？" }
```

### 8.8 `record_progress`

```json
// input
{ "topic": "Heart Failure", "subject": "cardiology", "correct": true }
// output
{ "topic": "...", "attempts": 4, "accuracy": 0.75,
  "next_review": "2026-10-19", "interval_days": 3 }
```

實作：SM-2 演算法。`correct` → `ease` 微調、`interval` 乘大；錯 → `interval` 重設為 1 日。

### 8.9 `due_review`

```json
// input
{ "subject": "cardiology", "limit": 10 }
// output
{ "due": [ { "topic": "...", "due_at": 1760000000, "accuracy": 0.5, "attempts": 4 } ],
  "summary": "今日有 7 個 topic 到期，最弱係 Heart Failure（50%）" }
```

---

## 9. 引用格式（強制）

所有工具回傳事實性內容時，引用**必須**用以下格式：

```
《<書名>》<章> · <節標題> · p.<頁碼>
```

例：`《Harrison's Principles of Internal Medicine 21e》Ch.252 · Heart Failure: Diagnosis · p.1234`

實作放喺 `src/lib/citation.ts`，**所有** MCP 工具統一呼叫，唔准各自砌字串。

**防幻覺規則（寫入每個工具嘅 description）**：

- 只可以根據工具回傳嘅內容作答
- 回傳 `found: false` → 必須同用戶講「書入面搵唔到」，**唔准用自己嘅知識補**
- 藥名、劑量、數字、分期**必須逐字引用**原文，唔准改寫

---

## 10. 分類字典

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
| dosage, dose, 劑量, administration         | `dosage`          |
| complication, 併發症                        | `complications`   |
| prognosis, 預後                            | `prognosis`       |
| prevention, screening, 預防                | `prevention`      |

推斷唔到就填 `null`。**`content_type` 對「只搵治療」呢類查詢好有用，唔好省。**

---

## 11. 本地解析（Worker 之外，已存在）

Worker **唔做** PDF/EPUB 解析。呢步由本地 CLI 負責，兩個工具已經寫好同實測過：

| 工具                | 位置                                              | 功能                       | 實測結果                                                      |
| ----------------- | ----------------------------------------------- | ------------------------ | --------------------------------------------------------- |
| `convert_epub.py` | `~/Documents/projects/book-rag/convert_epub.py` | EPUB/MOBI → 逐章 markdown  | 10 本書，8 EPUB 全部成功；MOBI 要先經 calibre `ebook-convert` 轉 epub |
| `convert_pdf.py`  | `~/Documents/projects/book-rag/convert_pdf.py`  | 數碼版 PDF → markdown（表格保真） | 實測 24 個表格完整抽出、頁碼準確、內建掃描版偵測                                |

**輸出格式要求**（上傳去系統之前必須符合，因為切塊靠標題層級）：

- 用 `#` 做章、`##` 做節
- 每節一個檔案，或者一個合併檔（`_全書.md`）
- 表格用標準 markdown pipe table
- 頁碼資訊用 HTML 註解：\`\`（可選，有就更好）

`cli/push.py` 要做嘅事：讀本地書 → 呼叫對應 converter → 打包 → `POST /api/books` → 印出進度。

---

## 12. UI 要求

四個頁面，**唔需要花巧，功能齊全最重要**。

### 12.1 上傳（`/`）

- 拖放區：接受 `.md` / `.txt` / `.zip`
- 欄位：書名、科目（下拉，見 §10）、作者
- 上傳後顯示進度條（poll `GET /api/jobs/<id>`，每 2 秒）
- 顯示：已處理節數 / 總節數、chunk 數、錯誤訊息

### 12.2 書庫（`/library`）

- 表格：書名、科目、節數、chunk 數、狀態、索引時間
- 操作：檢視、重新索引、刪除
- 頂部統計：總書數、總 chunk 數、**已用 Vectorize 維度估算 + 剩餘額度**（重要，因為會撞上限）

### 12.3 書本詳情（`/library/:book_id`）

- 節清單（標題、頁碼、字數、表格數、content_type）
- 點擊可預覽該節 markdown
- 顯示該節嘅 chunk 清單（睇切塊質素有冇問題）

### 12.4 檢索測試（`/search`）— **QA 必需**

- 輸入 query → 顯示：
  - 向量路命中（chunk id、分數、文字）
  - 關鍵字路命中
  - RRF 融合後排序
  - 最終回傳嘅 section
- 用途：**驗證檢索準確度**。呢個頁面係整個系統質素嘅唯一量尺，唔可以省。

---

## 13. 分階段任務（每個階段有驗收標準）

### Phase 0 — Spike（先驗證唔確定嘅事，1 小時）

| 任務                                              | 驗收                                                          |
| ----------------------------------------------- | ----------------------------------------------------------- |
| 0.1 驗證 D1 支唔支援 FTS5                             | 跑 `CREATE VIRTUAL TABLE t USING fts5(x);` 睇成功定報錯，記錄結果       |
| 0.2 驗證 Workers AI 可用嘅 reranker 模型               | 列出帳號可用模型，確認有冇 reranker；冇就跳過 reranking                       |
| 0.3 驗證 `@cf/baai/bge-m3` 回傳 1024 維              | 打一次 API，print 向量長度                                          |
| 0.4 驗證 `agents` SDK 出嘅 `/mcp` 可以被 MCP client 連上 | 用 `npx @modelcontextprotocol/inspector` 連到本地 `wrangler dev` |

**呢四個未驗證完，唔好開始寫業務邏輯。** 呢啲係整份規格唯一有風險嘅假設。

### Phase 1 — 資料層（核心）

- 1.1 建 wrangler.toml、D1 migration、R2 bucket、Vectorize index、Queue
- 1.2 寫 `chunker.ts` + 單元測試（含「表格唔可以被切開」嘅測試）
- 1.3 寫 `embedder.ts`（批次 ≤ 100）
- 1.4 寫 producer（上傳 → 解析節 → R2 → D1 → Queue）
- 1.5 寫 consumer（切塊 → 嵌入 → Vectorize + D1）
- **驗收**：用一本真書（≥ 500 chunk）跑完，`books.status = 'ready'`，Vectorize 向量數 = D1 chunk 數

### Phase 2 — 檢索

- 2.1 `vector.ts`（Vectorize 查詢 + metadata filter）
- 2.2 `keyword.ts`（D1 LIKE）
- 2.3 `fuse.ts`（RRF）+ 單元測試
- 2.4 `expand.ts`（parent 展開）
- 2.5 `POST /api/search`
- **驗收**：測試集 20 條 query（含 5 條純關鍵字類：藥名、數字、分期），  
  **每條嘅正確答案必須出現喺回傳嘅 top 8**；達唔到就要調 chunk 大小或 RRF 權重

### Phase 3 — MCP 導師層

- 3.1 `mcp/auth.ts`（Bearer 驗證，**唔通過就 401，唔准 fallback 放行**）
- 3.2 `mcp/agent.ts` + 8.1–8.4（list/search/read 類）
- 3.3 8.5–8.9（high_yield / make_questions / grade_answer / progress / due_review）
- 3.4 寫入 WorkBuddy 嘅 `~/.workbuddy-ai/mcp.json`：
  ```json
  { "mcpServers": { "med-rag": {
      "url": "https://<worker>/mcp",
      "headers": { "Authorization": "Bearer <MCP_TOKEN>" } } } }
  ```
  然後去 WorkBuddy 連接器頁面右上角撳「信任」
- **驗收**：喺 WorkBuddy 入面問「心衰竭嘅診斷準則係咩」，答案**必須附《書名》章節頁碼**

### Phase 4 — UI

- 4.1 上傳頁 + 進度輪詢
- 4.2 書庫頁 + 額度估算
- 4.3 書本詳情
- 4.4 檢索測試頁
- **驗收**：上傳一本新書 → 索引完成 → 檢索測試頁撈得到正確段落

---

## 14. 已知陷阱（實測踩過，唔好重蹈）

1. **PDF 內嵌 title 係垃圾**：macOS Quartz 會塞 `' .pdf'` 之類。用 metadata title 之前要驗證（長度 ≥ 3、唔似檔名、唔以 `.` 開頭），否則用檔名。
2. **`pymupdf4llm` 用 `metadata.page_number`**，唔係 `page`。
3. **標題會殘留 `**` 同 `<u>`**：要正則清走。
4. **`pages` 參數超出 PDF 頁數會直接拋錯**：要 clamp。
5. **KV 唔適合放狀態**：同一 key 每秒只可寫一次、而且係最終一致（去重會失效）。狀態一律用 D1。
6. **D1 每次寫入都計行數**：索引同 `AUTOINCREMENT` 各加一行；免費層每日只有 100,000 行寫入。
7. **唔好喺 Worker 做重 CPU 工作**：Free 方案 10ms CPU 限制。切塊、批次嵌入要拆開做（Queue / 多次調用）。
8. **上游 fetch 一定要加逾時**：`signal: AbortSignal.timeout(ms)`，否則 `waitUntil` 會被硬砍，用戶收唔到任何回應。
9. **HTTP header 唔可以放非 ASCII**：書名有中文就唔可以直接塞入 header。
10. **Vectorize metadata 唔可以嵌套**：只支援 string / number / boolean。
11. **`*.workers.dev` 喺沙箱環境會被代理改寫**：`curl` 要加 `--noproxy '*'`。
12. **`.workbuddy-ai` 資料夾唔可以刪**。

---

## 15. 測試計劃

| 層       | 測試                 | 方法                                                     |
| ------- | ------------------ | ------------------------------------------------------ |
| 單元      | chunker：表格唔可以被切開   | 餵含表格嘅 markdown，斷言表格完整喺同一 chunk                         |
| 單元      | chunker：重疊正確       | 檢查相鄰 chunk 尾部/頭部有 80 token 重疊                          |
| 單元      | fuse：RRF 排序正確      | 固定輸入，斷言輸出順序                                            |
| 單元      | citation 格式統一      | 所有工具呼叫同一函數                                             |
| 整合      | 上傳 → 索引 → 檢索 全流程   | `tests/e2e.sh`：上傳測試書 → poll 到 ready → search 驗證        |
| 整合      | MCP 認證             | 冇 token → 401；錯 token → 401；正確 → 200                   |
| **準確度** | **20 條 query 測試集** | 每條標註正確答案喺邊個 section；斷言正確 section 喺 top 8。**呢個係最重要嘅測試** |
| 安全      | 刪書要真係清乾淨           | R2 物件 + D1 記錄 + Vectorize 向量（`deleteByIds`）都要清         |

**準確度測試集**要包含三類（缺一不可）：

1. 概念題：「心衰竭嘅診斷準則」
2. **精確字串題**：「CHA2DS2-VASc 幾多分要抗凝」（考驗關鍵字路）
3. 表格題：「TNM 分期 T3N1M0 係第幾期」（考驗表格保真）

---

## 16. 安全同私隱

- **MCP endpoint 必須驗證 Bearer token**，冇 token 直接 401，唔准有任何 fallback 放行。
- 上傳介面用 Cloudflare Access 保護（Zero Trust 免費 50 用戶）。
- R2 bucket **唔開公開存取**。
- 刪書要清 R2 + D1 + Vectorize 三處，唔可以留低孤兒向量。
- **私隱提示要寫入 README**：上雲代表全書文字同向量都離開本機。醫療教科書同題庫有版權，自用同公開分享係兩件事。

---

## 17. 成本

| 項目            | 費用                                                                                |
| ------------- | --------------------------------------------------------------------------------- |
| Workers Paid  | **US$5/月**（必要）                                                                    |
| Vectorize 儲存  | 10M 維度內含（≈ 9,700 chunk）；超出每 100M 維度 US$0.05 → 26,000 chunk 約 **US$0.01\*\*        |
| Vectorize 查詢  | 每月 50M 維度內含。⚠️ 官方計法係 `(查詢次數 + 索引向量數) × 維度`，索引越大額度消耗越快 → **上線後要喺書庫頁面顯示實際用量**，唔好靠估算 |
| Workers AI 嵌入 | 10,000 Neurons/日 ≈ 930 萬 token/日。全書庫一次索引約 21M token → **約 2–3 日免費額度內完成**（可以分批過夜跑） |
| R2            | 10GB 免費，書庫用唔到 1GB                                                                 |
| D1            | 免費層 5M 行讀/日、100k 行寫/日（索引期間可能要用 Paid 額度）                                           |
| **合計**        | **約 US$5/月**                                                                      |

---

## 18. 附錄：上傳 markdown 格式範例

```markdown
# Chapter 252: Heart Failure



## Definition

Heart failure (HF) is a complex clinical syndrome...

## Classification

| Class | Symptoms | Example |
|---|---|---|
| I | No limitation | ... |
| II | Slight limitation | ... |

## Diagnosis

### Clinical Manifestations

...

### Investigations

...
```

**要求**：

- `#` = 章，`##` = 節（切塊單位）
- 表格用標準 pipe table，**唔好拆開表格**
- \`\` 註解標頁碼（有就更好，用嚟生成引用）
- 唔需要 front-matter，metadata 喺上傳表單填
