# Embase API setup / Embase API 設定

The repository is public. Never commit keys, tokens, actual API responses or restricted research outputs.
This integration calls the official Embase endpoint rather than labeling a Scopus search as Embase.

## 1. 確認使用授權

先向 Elsevier 或機構圖書館確認 Embase API 存取權、機構 IP 或 Institutional Token，以及下游用途（包括 AI、MCP、公開網站、Zotero、第三方 API 與資料保存）。本程式預設不啟用 Embase 文獻管線，金鑰建立不代表已取得資料授權。現有管線可能將文獻送至外部服務、輸出檔或發布網站；若未確認授權，不要開啟管線或發布其輸出。

- [Embase API guide (June 2024)](https://supportcontent.elsevier.com/Support%20Hub/DaaS/Embase%20API%20Guide.pdf)
- [API Service Agreement (2026)](https://dev.elsevier.com/policy/API-service-agreement-2026.pdf)

## 2. 私密環境設定 (Windows PowerShell)

進入專案目錄並安裝：`python -m pip install -e ".[dev]"`。

只在符合授權的私人終端，使用以下命令輸入金鑰（不回顯，僅目前 PowerShell 工作階段有效）：

```powershell
$secret = Read-Host "Embase API key" -AsSecureString
$env:EMBASE_API_KEY = [System.Net.NetworkCredential]::new("", $secret).Password
Remove-Variable secret
```

若 Elsevier 提供 Institutional Token，可用同一種方式設定 `EMBASE_INST_TOKEN`。沒有 Token 就留空；使用機構授權網路。不要將真實金鑰貼到聊天、公開 repo、URL、工作流程 logs 或前端。

另一種方法是在本機私密環境以 `.env.example` 為範本建立未追蹤的 `.env`（不覆蓋現有檔案），並設定 `EMBASE_API_KEY`。先確認 `git check-ignore .env` 顯示被忽略。GitHub Actions Secrets 只適用經批准的工作流程/執行環境；本次不新增任何含真實金鑰的 Secret 或工作流程。

## 3. 連線測試

```shell
lit-review check-config
lit-review check-embase
```

`check-embase` 僅請求一筆記錄並顯示成功/錯誤與記錄數，不印出金鑰或文獻內容。HTTP 401/403 請確認金鑰、授權 IP 與 API 訂閱；429 表示需降低頻率或查詢額度。

## 4. 啟用文獻搜尋

僅在授權涵蓋現有管線的所有下游服務、儲存和輸出，且環境合規時，才設定 `EMBASE_ENABLE_PIPELINE=true`。勿將受限制的輸出上傳到公開 GitHub 或 GitHub Pages。管線本身並非授權控制或資料防外洩系統。

`EmbaseClient` 直接呼叫官方 endpoint，支援原生 Embase Boolean/Emtree 查詢與出版年份篩選。共用管線目前仍使用一般 Boolean 關鍵字，不會自動把 MeSH 轉成 Emtree。分頁從 1 開始，每次至多 200 筆；上限由現有 max-results 設定控制。期刊品質指標由現有篩選/補充模組處理，不從 Embase 回應推測。

本更新使用模擬 XML 測試，並未用真實金鑰或正式授權回應驗證。
