# CS Learning Mentor OS

通用型 **Computer Science AI Learning Mentor** 個人終身學習平台，完整落地 14 條教學與長期記憶原則，並首發預載 **ARM CoreSight Stage 1（純硬體資料流與控制流 6 章 ＋ 4 份人工審核互動圖解 ＋ 4 題閉卷通關總檢核）**。

## 核心設計亮點

1. **沙盒隔離的零 API Key AI 後端（`agy acp`）**
   - 啟動參數強制 `--sandbox --include-default-customizations=false`，工作目錄鎖死於空沙盒目錄，**永不啟用 `--add-dir` 或 `--dangerously-skip-permissions`**。
   - 遇到任何 `session/request_permission` 一律自動拒絕（`deny_all`），模型僅做純文字推論。
2. **Teacher / Assessor 雙模型分離**
   - **Teacher**（預設 `gemini-4-neon-high`）：即時 SSE 串流教學、Mermaid 圖解、KaTeX 公式、程式碼高亮與按需沙盒互動視覺化。
   - **Assessor**（預設 `gemini-4-hydrogen-medium`，背景非阻塞執行）：嚴格 Pydantic JSON 驗證、強制逐字引用學習者原話證據、單次分數最多 ±1 限幅，寫入 SQLite 後回傳真實稽核回執，並支援**一鍵否決還原（Veto）**。
3. **確定性概念級 SRS 與 Long-term Retention**
   - `Long-term Retention (0–4)` 不由 LLM 猜測，純程式依概念級複習歷史計算。
   - 預設間隔 `[1, 3, 7, 14, 30]` 天（`≥3` 進階、`=2` 留原階、`≤1` 退回 D1）。
4. **SQLite 單一事實來源 ＋ 統一課程管線**
   - `courses/coresight_stage1.yaml`（含 4 份預審 HTML/SVG/JS 互動圖解）與「貼上任意 Markdown 大綱開課」共用同一條載入管線。
   - AI 自動生成的任意 CS 新主題知識樹均明確標示 `草稿・未驗證`，支援直接在介面編輯。
5. **雙語音引擎（本機 `faster-whisper` 優先 ＋ Web Speech 備援）**
   - 支援離線 `faster-whisper`（含 CS / ARM CoreSight 繁英專有名詞強化詞表），確保隱私與 Firefox/iOS 相容性。

## 快速啟動與維運

```bash
cd /home/shaofu/.gemini/antigravity/scratch/cs-learning-mentor

# 開發／手動啟動
.venv/bin/cs-learning-mentor --tailscale --port 8780

# 執行後端測試
.venv/bin/pytest -v

# 重新建置前端
cd frontend && npm run build

# 查看 systemd 常駐服務狀態與日誌
systemctl --user status cs-learning-mentor.service
journalctl --user -u cs-learning-mentor.service -f
```

## 掛載公網 HTTPS (`shao-mentor.duckdns.org`)

1. 先於 [duckdns.org](https://www.duckdns.org) 建立子網域 `shao-mentor`。
2. 執行一鍵掛載腳本（套用 5 分鐘 DuckDNS Timer 與 `/etc/caddy/sites-enabled/shao-mentor.caddy`）：
   ```bash
   ./deploy/setup_duckdns_and_caddy.sh <你的_DUCKDNS_TOKEN> shao-mentor
   ```
   > 注意：`deploy/shao-mentor.caddy` 的 `Permissions-Policy` 已特別放行麥克風（`camera=(), geolocation=()`），讓手機／電腦透過 HTTPS 可直接使用語音口述！
