# 實作任務清單

> 配合 `LOCAL_PLAN.md` 使用。每個任務都有**驗收標準**，做完要自己驗證先報完成。
>
> **唔好跳 Phase。** Phase 4（MCP）同 Phase 5（介面）係用戶最重視嘅部分，
> 但兩者都依賴 Phase 1–3 嘅資料層，跳做會返工。

---

## 給 Coding Agent 嘅開場指令（可直接複製）

```
讀 ~/Documents/projects/book-rag/LOCAL_PLAN.md（完整規格）同 TASKS.md（任務清單），
然後由 Phase 0 開始逐個任務做。

規則：
1. 每個任務做完要自己跑驗收標準，通過先報完成，唔好口頭話做完
2. LOCAL_PLAN.md §14 有 12 個實測陷阱，全部要保留修正，唔准「優化」掉
3. §4.1 列出四個已有嘅可用檔案，移植佢哋，唔好由零重寫
4. 遇到規格冇寫嘅決定，揀最簡單嘅方案，並喺 PR 描述講明你揀咗咩同點解
5. 唔准加規格冇要求嘅依賴（特別係 torch / langchain / 任何向量資料庫）
```

---

## Phase 0 — 骨架

| # | 任務 | 驗收標準 |
|---|---|---|
| 0.1 | 建立 `pyproject.toml`，依賴照 `LOCAL_PLAN.md` §2 抄 | `.venv/bin/pip install -e .` 成功 |
| 0.2 | `src/bookrag/config.py`：資料目錄（`~/.bookrag`，可用 `BOOKRAG_HOME` 覆蓋）、模型名、切塊參數 | `python -c "from bookrag import config; print(config.HOME)"` 印出正確路徑 |
| 0.3 | `src/bookrag/db.py`：建 schema（照 §5.2 抄）、開 **WAL mode**、提供 `get_conn()` | `bookrag init` 後 `~/.bookrag/bookrag.db` 存在；`PRAGMA journal_mode` 回 `wal` |
| 0.4 | `src/bookrag/cli.py`：argparse 入口，子命令 `init` / `serve` / `mcp` / `index` / `convert` / `mcp-config` | 每個子命令 `--help` 都印得出 |
| 0.5 | `install.sh`（照 §13.1 抄）+ `install.ps1` | 喺乾淨環境跑得完，最後印出 mcp-config |

---

## Phase 1 — 解析層

> **直接移植 `convert_epub.py` 同 `convert_pdf.py`**（已經實測過，唔好重寫邏輯）。
> 移植時保留 §14 陷阱 4、5、6、7、11 嘅修正。

| # | 任務 | 驗收標準 |
|---|---|---|
| 1.1 | `parse/epub.py`：EPUB → 逐章 markdown | 攞 `~/Calibre Library` 入面任一 EPUB 跑，出到逐節 .md + `00-目錄.md`，章節標題正確 |
| 1.2 | `parse/pdf.py`：PDF → markdown（表格保真、掃描版偵測） | 攞一個有表格嘅 PDF 跑，**表格以 markdown pipe table 完整保留**；頁碼正確；掃描版會警告 |
| 1.3 | `parse/mobi.py`：MOBI → 經 Calibre 轉 epub → 1.1 流程 | 有 Calibre 就成功；冇 Calibre 要報**友善**錯誤（提示裝 Calibre），唔好 traceback |
| 1.4 | `parse/text.py`：TXT / MD → markdown | TXT 用正則偵測 `第X章` / `Chapter N` 切節；MD 按標題層級切節 |
| 1.5 | `parse/archive.py`：ZIP → 逐個檔分派 | 含多個 .md 嘅 zip 要全部處理；含唔支援格式要跳過並記錄 |
| 1.6 | `parse/__init__.py`：按副檔名分派 | 六種格式都行得通 |
| 1.7 | **`parse/pdf.py` 嘅 title 驗證** | 攞一個 macOS 產生嘅 PDF（內嵌 title 係 `' .pdf'`），書名要攞**檔名**而唔係垃圾 |

---

## Phase 2 — 索引層

| # | 任務 | 驗收標準 |
|---|---|---|
| 2.1 | `index/chunker.py`：parent-child 切塊 | 單元測試：**含表格嘅 markdown，表格必須完整落喺同一個 chunk**（斷言表格冇被切開） |
| 2.2 | `chunker.py` 重疊邏輯 | 相鄰 chunk 頭尾有約 120 字重疊 |
| 2.3 | `chunker.py` 前綴 | 每個 chunk 文字開頭係 `[書名 > 節名] ` |
| 2.4 | `index/embedder.py`：fastembed 封裝 | ⚠️ **必須 `batch_size=16`**。測試：索引一本 5M 字嘅書，**峰值記憶體 < 1GB**（用 `/usr/bin/time -l` 驗） |
| 2.5 | `index/builder.py`：解析 → 切塊 → 嵌入 → 寫 DB，**分批 flush + commit** | 索引 5M 字嘅書唔會被 kill；完成後 `books.status='ready'` |
| 2.6 | `builder.py`：寫入 `chunks_fts`（**trigram tokenizer**） | 索引後 `SELECT count(*) FROM chunks` == `SELECT count(*) FROM chunks_fts` |
| 2.7 | `builder.py`：增量索引（已索引嘅書跳過） | 第二次跑只處理新書 |
| 2.8 | `builder.py`：`_全書.md` fallback | 只有 `_全書.md` 嘅書（純 TXT 來源）要索引得到，唔可以被跳過 |
| 2.9 | `bookrag index --list-models` | 列出 41 個模型（名、維度、大細） |

**Phase 2 整體驗收**：跑全庫索引，`chunk 數 == FTS 數 == 向量數`（三者一致，冇孤兒）。

---

## Phase 3 — 檢索層

| # | 任務 | 驗收標準 |
|---|---|---|
| 3.1 | `retrieve/vector.py`：numpy 暴力 cosine | 26,000 條向量下，單次查詢 < 100ms |
| 3.2 | `retrieve/keyword.py`：FTS5 trigram，**逐詞 OR** | 單元測試：搜「診斷準則」要命中（用默認 tokenizer 會 0 命中）；搜三個唔相鄰嘅詞都要命中 |
| 3.3 | `keyword.py`：短詞（<3 字）退回 LIKE | 搜 2 字詞唔會拋錯 |
| 3.4 | `retrieve/fuse.py`：RRF（k=60） | 單元測試：固定輸入斷言排序；兩路都命中嘅分數高過單路 |
| 3.5 | `retrieve/expand.py`：parent 展開（讀 section 檔案） | 回傳最多 3 個 section 嘅完整原文 |
| 3.6 | `bookrag search "query"` CLI | 印出命中 chunk（附分數、兩路標記）+ section 清單 |

**Phase 3 整體驗收**：測試集 20 條 query（見 `LOCAL_PLAN.md` §15），
**正確答案必須出現喺 top 8**。達唔到就要調 chunk 大細或 RRF 權重。

---

## Phase 4 — MCP Server ⭐ 用戶最重視

| # | 任務 | 驗收標準 |
|---|---|---|
| 4.1 | `mcp/server.py`：`FastMCP("smart-library")`，`run(transport="stdio")` | `npx @modelcontextprotocol/inspector` 連得到，見到工具清單 |
| 4.2 | 9.1 `list_books` | 回傳書庫清單，含 section/chunk 數 |
| 4.3 | 9.2 `search_book` | 回傳 hits + sections，**每個 hit 有 citation**；搵唔到回 `found: false` + note |
| 4.4 | 9.3 `list_sections` | 回傳節清單，含頁碼、表格數、content_type |
| 4.5 | 9.4 `read_section` | 用 `section_id` 或 `match` 關鍵字都定位得到；>60,000 字要分 part |
| 4.6 | 9.5 `high_yield` | 回傳 topics + signals + citations，**`caveat` 欄位一定要有** |
| 4.7 | 9.6 `question_sources` | 回傳原文素材 + `hint`，**唔可以自己出題** |
| 4.8 | 9.7 `answer_key` | 回傳原文 + `hint`，**唔可以自己判斷對錯** |
| 4.9 | 9.8 `record_progress` | SM-2 計算正確；`next_review` 日期合理 |
| 4.10 | 9.9 `due_review` | 回傳到期 topic + 最弱項摘要 |
| 4.11 | 每個工具嘅 `description` | 照 `LOCAL_PLAN.md` §17 抄，**必須包含防幻覺規則** |
| 4.12 | `bookrag mcp-config` | 印出可直接貼入 `~/.workbuddy-ai/mcp.json` 嘅 JSON，路徑係絕對路徑 |

**Phase 4 整體驗收**（最重要）：
1. 將 mcp-config 輸出合併入 `~/.workbuddy-ai/mcp.json`
2. 去 WorkBuddy 連接器頁面撳「**信任**」
3. 喺 WorkBuddy 問「心衰竭嘅診斷準則係咩」
4. **答案必須附《書名》章節頁碼**，而且係由書本原文得出

---

## Phase 5 — 桌面介面（pywebview）⭐ 用戶最重視

> 分兩小段：**5A 係 Python 邏輯層**（可以獨立測試，唔需要開窗口），
> 5B 係窗口同前端。

### 5A Python 邏輯層（`js_api` 方法）

| # | 任務 | 驗收標準 |
|---|---|---|
| 5.1 | `app/api.py`：`Api` 類別，實作 `LOCAL_PLAN.md` §10.8 全部方法 | 每個方法都可以喺 CLI 直接呼叫並回傳正確資料 |
| 5.2 | `app/jobs.py`：背景執行緒 + 進度寫入 `jobs` 表 | 加入大檔期間 UI **唔會凍結**（其他方法照樣回應） |
| 5.3 | `pick_and_add_books()`：開原生檔案選擇器 | `create_file_dialog(FileDialog.OPEN, allow_multiple=True, file_types=...)`；**用戶取消要安全返回**（唔好拋錯） |
| 5.4 | 進度推送 | Python 用 `window.evaluate_js("onProgress({...})")` 推去前端，**唔需要 poll** |
| 5.5 | `get_mcp_guide()`：產生「教任何 AI 助手點接」嘅文字 + JSON | 用 `sys.executable` 填絕對路徑；**唔會寫入任何 AI 嘅設定檔**；彈窗可一鍵複製（`copy_to_clipboard`） |
| 5.6 | `remove_book()` 清乾淨 | markdown 檔 + DB 記錄 + FTS 索引**三處都清** |

### 5B 窗口 + 前端

| # | 任務 | 驗收標準 |
|---|---|---|
| 5.7 | `app/window.py`：`create_window(js_api=Api(), confirm_close=True)` | 窗口開得到，載入到本地 HTML |
| 5.8 | **Windows 強制用 Edge Chromium** | `webview.start(gui='edgechromium')`；失敗要彈**白話提示**叫用戶裝 WebView2 Runtime（唔好靜靜地回退去 MSHTML） |
| 5.9 | 中文化原生對話框 | `start(localization={...})`，原生檔案選擇器嘅按鈕係中文 |
| 5.10 | 主畫面：**「加入書本」大按鈕** + 兩個大按鈕 | 撳按鈕開原生選擇器，揀一個 PDF 成功加入 |
| 5.11 | 進度視圖：大進度條 + **白話階段文字** | 顯示「正在整理書本…（第 42 節，共 61 節）」，**唔可以出現「chunk」「embedding」** |
| 5.12 | 完成對話框 | 「已加入《XXX》，可以開始問書了」 |
| 5.13 | 書庫頁：**卡片式**（唔用密密麻麻嘅表格） | 每本書一張卡 + 兩個按鈕；移除要二次確認 |
| 5.14 | 書本詳情頁 | 節清單可摺疊；**chunk 清單收喺「進階」入面** |
| 5.15 | 檢索測試頁（收喺「進階」） | 分開顯示向量路、關鍵字路、RRF 融合排序 |
| 5.16 | 長者可用性檢查 | 內文 17px / 按鈕 19px / 標題 26px；對比度 ≥ 4.5:1 |
| 5.17 | **唔准有技術詞** | grep 掃前端程式碼同字串，唔可以出現「索引」「向量」「chunk」「embedding」「API」 |
| 5.18 | 零 build step + **零 CDN** | 冇 `package.json`；冇任何外部 CDN 連結（下載完模型後要完全離線可用） |

**Phase 5 整體驗收**（最重要）：
1. `python -m bookrag` 開得到窗口
2. 撳「加入書本」→ 揀一個 PDF → 睇住進度跑到完成
3. 撳「連接 AI 助手」→ 複製完整說明 → 貼去 AI 助手
4. 喺 WorkBuddy 問書 → **答案附《書名》章節頁碼**

---

## Phase 6 — 打包、簽名、發佈

| # | 任務 | 驗收標準 |
|---|---|---|
| 6.1 | `scripts/build_app.py`：PyInstaller（**onedir**） | 產出 `dist/BookRAG/`；**喺冇裝 Python 嘅機跑得**；Windows 用 `--noconsole`（冇黑色視窗） |
| 6.2 | 打包 pywebview 平台後端 | macOS 有 pyobjc；Windows 有 pythonnet。**要喺乾淨機驗證**（自己部機冇事唔代表冇事） |
| 6.3 | 模型 cache 指去 `~/.bookrag/models` | 用 `TextEmbedding(model, cache_dir=...)`；打包後第一次跑成功下載模型 |
| 6.4 | `scripts/make_installer.sh` + `installer/bookrag.iss` | macOS 出 `.dmg`、Windows 出 `setup.exe` |
| 6.5 | `.github/workflows/release.yml`（`macos-latest` + `windows-latest` matrix，各自跑 PyInstaller + 安裝器） | push tag 自動產出兩個平台嘅安裝包 |
| 6.6 | **免簽名安裝流程**（照 `LOCAL_PLAN.md` §13.4 方案 A） | 由 USB / `scp` / `cp` 複製到另一部機 → **雙擊即開，完全冇 Gatekeeper 警告**（因為冇 quarantine 屬性） |
| 6.7 | macOS 簽名 + 公證（**只有買咗 Apple Developer 帳號先做**） | 喺**另一部機**由瀏覽器下載後雙擊開得到，唔會出警告 |
| 6.8 | `README.md`（俾人睇）：安裝三步 + 接 WorkBuddy | 跟住做一次成功 |
| 6.8 | 私隱聲明寫入 README | 講清楚：書本完全留喺本機；首次要上網下載嵌入模型（之後可離線） |
| 6.9 | `tests/e2e.sh`：加入 → 索引 → 檢索 | 一鍵跑完，全部通過 |
| 6.10 | 錯誤處理：缺 Calibre / 掃描版 PDF / 損壞檔 / 冇 WorkBuddy | 全部報**白話中文**錯誤 + 解決方法，唔好 traceback |
| 6.11 | 大檔預計時間 | 加入書本時顯示「預計還要 N 分鐘」（實測：5M 字約 110 秒） |

---

## 完成定義（Definition of Done）

全部滿足先算做完：

- [ ] 喺**冇裝 Python** 嘅機裝安裝包，開得到 app（macOS + Windows 各驗一次）
- [ ] 用「加入書本」按鈕上傳 PDF / EPUB / TXT / MD / ZIP 五種格式都成功
- [ ] 5M 字嘅書索引期間**峰值記憶體 < 1GB**
- [ ] `chunk 數 == FTS 數 == 向量數`
- [ ] 「連接 AI 助手」產生嘅 JSON 路徑正確（絕對路徑、**唔跟 symlink**），且唔會寫入任何 AI 嘅設定檔
- [ ] WorkBuddy 接入後問書，答案**附《書名》章節頁碼**
- [ ] 介面**冇技術詞**（grep 掃過）、內文字級 ≥ 17px、對比度 ≥ 4.5:1
- [ ] 前端**零 build step**（冇 `package.json`）+ **零 CDN**（離線可用）
- [ ] 20 條 query 測試集全部正確答案喺 top 8
- [ ] 冇引入 torch / langchain / 向量資料庫 / node / Rust / FastAPI
- [ ] `LOCAL_PLAN.md` §14 嘅 **22 個陷阱**全部有對應修正

---

## 建議執行次序（如果你想分批交貨）

| 批次 | 包含 | 交貨後可以做咩 |
|---|---|---|
| 第 1 批 | Phase 0–3 | 用命令行索引同檢索書本 |
| **第 2 批** | **Phase 4** | **WorkBuddy 接得上，可以問書** ← 最關鍵嘅里程碑 |
| 第 3 批 | Phase 5A + 5B | 有桌面窗口同介面，可以自己試操作手感 |
| 第 4 批 | Phase 6 | 打包成安裝檔，可以交俾醫生 |

**第 2 批完成就已經有實用價值。**
第 3 批（5A+5B）已經係一個可以用嘅桌面 app，唔使等打包做好。
