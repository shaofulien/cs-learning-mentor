# CS Learning Mentor OS — 專案交接與維運手冊（PROJECT_INFO.md）

> **專案目錄**：`/home/shaofu/.gemini/antigravity/scratch/cs-learning-mentor`  
> **公開 HTTPS**：`https://shao-mentor.duckdns.org`（經 Caddy 反代至 `127.0.0.1:8780`）  
> **本機 / Tailscale**：`http://127.0.0.1:8780` / `http://100.65.14.26:8780`  
> **登入帳號**：`shaofu`（密碼以 PBKDF2 雜湊存於 `data/auth.json`，權限 `600`，切勿印出或覆蓋）

---

## 1. 系統定位與核心不變量（不可破壞的架構紅線）

這是一個**通用型 Computer Science AI Learning Mentor 平台**（落地 14 條教學與長期記憶原則），首發預載課程為 **ARM CoreSight Stage 1（純硬體資料流與控制流，6 章 19 概念＋4 份人工審核互動圖解＋4 題閉卷通關檢測）**。

### 必須嚴守的 6 條紅線
1. **🔴 `agy acp` 嚴格沙盒隔離（`backend/cs_mentor/acp_client.py`）**
   - 啟動參數必須保留 `--sandbox --include-default-customizations=false`，工作目錄鎖定為空資料夾 `data/acp_empty_sandbox_*`。
   - **絕不可**加 `--add-dir`、**絕不可**加 `--dangerously-skip-permissions`、`session/request_permission` **一律自動拒絕（`deny_all`）**。
   - ⚠️ 實測（2026-12-19）：agy 沙盒內建的唯讀 `search_web` **不經權限請求**即可使用（Teacher 也一樣）；`run_command`/讀檔等仍被 deny_all 擋下。來源研究 Agent（`research.py`）即利用這點，沿用同一個 `SandboxedAcpWorker`（`data/acp_empty_sandbox_research_{0,1}`），**沒有放寬任何旗標**。
2. **🔴 Teacher / Assessor 雙模型分離（`backend/cs_mentor/mentor_engine.py`）**
   - Teacher（預設 `gemini-4-neon-high`）專責 SSE 串流教學；背景獨立 Assessor（預設 `gemini-4-hydrogen-medium`）輸出嚴格 JSON，經 Pydantic 校驗、強制逐字核對學習者原話證據、單次分數最多 **±1 限幅**，並保留 `previous_snapshot_json` 支援 1 鍵 **Veto 否決還原**。
3. **🔴 確定性 SRS 與 Retention（`backend/cs_mentor/srs.py`）**
   - `Long-term Retention (0–4)` **不可**交由 LLM 評估，純由概念級複習紀錄計算；間隔 `[1, 3, 7, 14, 30]` 天（`≥3` 進階、`=2` 留原階、`≤1` 退回 D1）。
4. **🟠 SQLite 是唯一事實來源（`data/mentor.db`）**
   - 每回合由 SQLite 組裝有界上下文（不依賴 ACP 長 session）；對既有資料庫加欄位必須透過 `_migrate_schema()` 做冪等 `ALTER TABLE`，絕不清空使用者學習紀錄。
5. **🟠 同構單元閉環 × 無限遞迴展開（`parent_concept_id` + `depth`）**
   - 所有單元（不論根單元 `L0` 或遞迴展開到 `L1 / L2 / L5...` 的子單元）結構與流程完全一致：統一跑 **3 拍閉環（`1 白話講解：約 15 分鐘模組化骨幹深度導讀（讀完分支：不懂開子單元 / 全懂進費曼） → 2 費曼學習：AI 依文章骨幹主動提問、學習者作答 → 3 理解驗收`）**，支援手動／反白名詞一鍵 `展開子單元` 與 Assessor 建議卡確認展開，沒有寫死層數上限。
6. **🟠 前端 SPA 防快取與沙盒安全**
   - `index.html` 必須帶 `Cache-Control: no-cache, no-store, must-revalidate`（避免舊分頁抓到已消失的舊 Vite chunk 404）；互動圖解必須在 `<iframe sandbox="allow-scripts">` + 嚴格 CSP `default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:;` 中渲染。

### 每單元來源筆記本（NotebookLM 模式，2026-12-19 上線）
- **觸發**：新增單元、展開子單元、AI 生成路線、建立主題時自動排入研究；右側欄「來源」可重新搜尋；主題總覽「補搜缺來源單元」。重啟服務會自動續跑未完成的 `research_jobs`。
- **流程**：研究 Agent 用 `search_web` 找候選網址 → 後端 `source_fetch.py` 抓原文切段（長文件以關鍵字保留最相關 90 段）→ 研究 Agent 只回傳段落編號與相關度（0 分自動停用）→ 存入 `unit_sources` / `source_chunks`。**存的是後端逐字複製的原文，模型無法改寫。**
- **教學**：`build_unit_source_context()` 把啟用來源的採用段落（上限 20000 字，依 relevance → tier 排序）注入 Teacher prompt，要求關鍵事實標 `[S1]`、來源外補充標「（模型補充）」。
- **純 Agent 決策（2026-12-19 晚）**：已移除所有手動加入來源（網址／貼文字／上傳）、勾選啟用與刪除 API／UI；來源採用與否完全由研究 Agent 相關度決定（0 分＝未採用，UI 收合顯示）。抓不到的頁面不再產生 `manual_needed` 提示，API 只回傳 `status='ready'` 的來源。
- **通用 NotebookLM 式全網搜尋與抓取（2026-12-19 晚，零網站特製化）**：已全面移除所有針對特定網站的規則與寫死網域名單（無 Arm API 特化、無 GitHub URL 改寫、無網域白名單）。`source_fetch.py` 以三層通用機制處理任何公開資源：1) 標準 HTTP GET（HTML／PDF／純文字，PDF 優先用 `pdftotext`、失敗退回 `pypdf`，40MB 快速失敗）；2) 標準文件連結探索（`<meta name="citation_pdf_url">`、`rel="alternate" type="application/pdf"`，以及薄型入口頁上與標題相符的下載／PDF 連結）；3) 針對 JS 動態頁／Web Components（含 W3C Shadow DOM）啟動 headless Chromium（Playwright），所有連線強制經本地 CONNECT-only `GuardProxy` 做公開 IP SSRF 防護。遇 401/403/429/451 或反機器人驗證頁直接略過、**絕不嘗試繞過**；若第一輪多數網域無法公開讀取，研究 Agent 自動補搜一輪其他公開來源。每單元上限 30 份啟用來源（每次最多 24 個候選、6 路並行抓取），來源可信度 `tier (1–4)` 與相關度 `relevance (0–3)` 全由研究 Agent 依實際內容判斷。
- **Shaodian（Obsidian）雙向即時同步（2026-12-19 晚，方案 A ＋ 遞迴樹狀資料夾結構）**：後端 `obsidian_sync.py` 在受控路徑 `/home/shaofu/.gemini/antigravity/scratch/obsidian-web/data/vault/CS-Mentor/<主題>/` 實作對應學習單元樹的**無限遞迴嵌套資料夾結構**（有子單元的母單元自動建立有序資料夾 `<NN>-<標題>/` 並將自身置頂為 `00-<標題>.md`、無子單元的葉單元直接為 `<NN>-<標題>.md`，主題根目錄含 `00-主題總覽.md`；展開子單元、移動層級、自動重排或改名時透過兩段式 `reconcile_topic_tree()` 先無損拉取既有內容與尾段自訂區、寫入新路徑並以集合差集安全清除舊重複檔與空資料夾）。筆記採純原生 YAML frontmatter（含 `aliases`）+ Callout + 摺疊規格書 + `## 白話講解` + `## 費曼白話筆記` + `## 參考來源筆記本` + `[[WikiLinks]]`，零 HTML comment、完整相容 Shaodian 區塊編輯器。原子寫入採同目錄 `csmentor_*.tmp` + `fsync` + `os.replace()`；`agy acp` 沙盒權限維持完全不變。前端每個學習單元拆分「📖 白話講義（固定筆記）」與「💬 費曼學習與對話」雙分頁，切回瀏覽器分頁或切換單元時自動比對 `st_mtime_ns` 雙向同步，並支援 `?topic=&unit=` 反向 Deep Link。
- **資料表**：`unit_sources`、`source_chunks`、`research_jobs`（皆 `CREATE TABLE IF NOT EXISTS`，隨單元刪除連動刪除）；`concepts` 新增冪等遷移欄位 `explain_article`、`explain_updated_at`、`obsidian_note_path`、`obsidian_mtime_ns`，`topics` 新增 `obsidian_folder`。測試時注入假 worker 會自動隔離 Vault；亦可設 `CS_MENTOR_OBSIDIAN_VAULT_DIR`。

---

## 2. 專案目錄與關鍵檔案

```text
/home/shaofu/.gemini/antigravity/scratch/cs-learning-mentor/
├── pyproject.toml                   # uv 管理：fastapi, uvicorn, pydantic, pyyaml, httpx, pypdf, playwright, pytest
├── backend/cs_mentor/
│   ├── __init__.py                  # CLI 入口（--host / --port 8780 / --tailscale）
│   ├── server.py                    # FastAPI REST/SSE API、Auth、SPA no-cache 掛載
│   ├── acp_client.py                # 沙盒化 agy acp JSON-RPC 2.0 封裝（deny_all）
│   ├── mentor_engine.py             # Teacher 串流、背景獨立 Assessor、AI 路線草稿生成、離線降級
│   ├── storage.py                   # SQLite Schema、自動遷移、原子寫入、Veto 回滾、遞迴子單元、MD 匯出
│   ├── srs.py                       # 確定性概念級 SRS、Retention 0-4、動態 6 維權重、證據比對與 ±1 限幅
│   ├── course_loader.py             # 統一課程包 YAML 與使用者 Markdown 大綱匯入管線
│   ├── research.py                  # NotebookLM 式「每單元來源筆記本」：研究 Agent 搜尋→後端抓取→挑選原文段落（背景佇列 2 workers）
│   ├── obsidian_sync.py             # Shaodian Vault（CS-Mentor/）雙向即時同步引擎：整合筆記渲染/解析、[[WikiLinks]]、MOC、原子寫檔與路徑防護
│   ├── source_fetch.py              # 通用 SSRF 防護抓取（靜態 HTTP + 標準 PDF 探索 + GuardProxy 無頭瀏覽器含 Shadow DOM）、HTML/PDF 轉文字、切段
│   ├── auth.py                      # PBKDF2、HttpOnly Cookie、per-IP + 全域暴力破解限流
│   ├── whisper_stt.py               # 呼叫本機 faster-whisper（~/.local/share/line-mausbot-bridge/whisper-venv）
│   ├── transcribe_worker.py         # ffmpeg 轉 16kHz PCM + CS/CoreSight 專有名詞強化 prompt
│   └── static/                      # Vite 建置輸出（勿手改，請改 frontend/ 再 npm run build）
├── courses/
│   ├── coresight_stage1.yaml        # 首發課程資料包（6 L0 章節單元＋19 L1 核心單元共 25 同構單元，全數含 4 欄規格書、4 對照文件、4 通關題）
│   └── widgets/coresight/*.html     # 4 份預審零外網互動硬體圖解（ATB / Formatter / TRBE / 生命週期與鎖）
├── frontend/src/
│   ├── App.tsx                      # 三欄響應式工作台、SSE /api/events 訂閱、主題切換
│   ├── api.ts & types.ts            # 型別定義與 REST/SSE API 客戶端
│   └── components/
│       ├── Sidebar.tsx              # 今日複習佇列、主題切換、無限遞迴知識樹
│       ├── MentorChat.tsx           # 3 拍同構單元閉環、麵包屑呼叫鏈、展開子單元、語音口述、SQLite 回執
│       ├── RichMarkdown.tsx         # Markdown + Mermaid + KaTeX + highlight.js + 沙盒 Widget 掛載
│       ├── SandboxedWidget.tsx      # 嚴格 CSP iframe srcdoc（inline 固定 height，展開時 flex-1）
│       ├── KnowledgeRecord.tsx      # 6 維雷達圖（精準 100%）、手動覆寫、誤區/問題帳本、SRS、閉卷口試、MD 匯出
│       ├── InspectorDrawer.tsx      # 右側概念卡、個人費曼筆記、4 欄單元規格、來源、子單元、SQLite 日誌、官方文件速查
│       ├── UnitBlueprintPanel.tsx   # 右側欄「單元規格」：4 欄規格檢視／內嵌微調／儲存並重搜來源／AI 重寫
│       ├── UnitSourcesPanel.tsx     # 右側欄「來源」：唯讀顯示 Agent 採用來源＋未採用收合＋重新搜尋
│       ├── SourceViewerModal.tsx    # 檢視來源原文段落（教學採用段落高亮）；聊天中 [S1] 引用點擊開啟
│       ├── DueReviewsView.tsx       # 跨主題到期複習佇列
│       ├── NewTopicModal.tsx        # Start learning [TOPIC] 與 Markdown 大綱匯入精靈
│       └── SettingsModal.tsx        # Teacher/Assessor 模型切換、語音引擎、改密碼、沙盒安全狀態
├── deploy/
│   ├── cs-learning-mentor.service   # systemd --user 常駐服務檔
│   ├── shao-mentor.caddy            # Caddy HTTPS 反代設定（含 flush_interval -1 與放行麥克風）
│   └── setup_duckdns_and_caddy.sh   # DuckDNS Timer 與 Caddy 掛載腳本
├── data/                            # 執行期資料（mentor.db, auth.json, acp_empty_sandbox_*）勿刪除或加進 Git
└── tests/test_backend.py            # 後端自動化測試套件（28 項全過）
```

---

## 3. 常用開發、測試與維運指令

```bash
cd /home/shaofu/.gemini/antigravity/scratch/cs-learning-mentor

# 1. 前端型別檢查與正式建置（輸出至 backend/cs_mentor/static/）
cd frontend && npm run build && cd ..

# 2. 後端全量測試（修改後端必跑）
.venv/bin/pytest -v

# 3. 重啟常駐服務並檢查狀態與即時日誌
systemctl --user restart cs-learning-mentor.service
systemctl --user status cs-learning-mentor.service --no-pager
journalctl --user -u cs-learning-mentor.service -n 50 --no-pager

# 4. 健康檢查（本機與公網 HTTPS）
curl -fsS http://127.0.0.1:8780/api/health
curl -fsS https://shao-mentor.duckdns.org/api/health

# 5. DuckDNS 同步計時器狀態
systemctl --user status cs-mentor-duckdns.timer --no-pager
```

### 系統服務與網路備忘
- **systemd user 服務**：`~/.config/systemd/user/cs-learning-mentor.service`、`cs-mentor-duckdns.timer`（每 5 分鐘更新 `shao-mentor.duckdns.org` IP，設定於 `~/.config/cs-learning-mentor/duckdns.env`）。
- **Caddy 設定**：`/etc/caddy/sites-enabled/shao-mentor.caddy`（注意驗證全站 Caddyfile 時需先載入 `/etc/shoas-note/caddy.env`，因既有 `shoas-note.caddy` 使用 `{$SHOAS_NOTE_DOMAIN}`）。
- **參考教材庫（唯讀參考）**：`/home/shaofu/.gemini/antigravity/scratch/coresight-study-guide`（含 EP1–EP7，未來若擴充 CoreSight Stage 2 課程包可參考）。
