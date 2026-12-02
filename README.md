# 護理個案報告 RAG 教學｜用 AI 幫你找相似個案、整理寫法、送審前自我檢查

給**沒寫過程式的護理同仁**：跟著 Claude Code 一步一步做，把你手邊合法取得的護理期刊 PDF 變成一個「會懂意思」的搜尋資料庫，再用它準備台灣護理學會 N3 個案報告。

做得到的事：

1. **搜尋相似個案**：打「獨居老人中風後晚上上廁所差點跌倒」也找得到寫「高危險性跌倒」的那篇
2. **統計常用文獻**：同主題的個案，大家最常引用哪幾篇
3. **歸納寫法**：AI 整理「這類個案通常用什麼評估架構、確立哪些問題、做哪些措施」，**每一點都附原文出處，並由程式逐字核對**
4. **送審前自我檢查**：和已刊登文章的重複度、題材相近度、九段結構、摘要字數、收案兩年、機構名稱、內文引用和參考資料是否一致、近期中英文獻比例
5. **逐段評語**：對照評分表每一項，告訴你「有寫到／部分／沒寫到」和缺什麼；評語裡若出現不是你草稿原文的句子，程式會整條擋下

> **這套工具不代寫。** 台灣護理學會規定個案報告不得抄襲他人護理過程、不得由他人代寫，違反者取消資格、通知機構主管、三年內不得送審。工具只給方向和檢查，內容必須來自你親自照護的個案。

## 目錄

| 章 | 主題 |
|---|---|
| [0](docs/zh-TW/00-start.md) | 開始之前：要準備什麼、怎麼請 Claude Code 帶你做、這套工具不能做什麼 |
| [1](docs/zh-TW/01-what-is-rag.md) | RAG 是什麼：為什麼關鍵字搜不到「步態不穩」那篇 |
| [2](docs/zh-TW/02-prepare-pdfs.md) | 準備你的 PDF：合法來源，以及中文 PDF 的三個坑 |
| [3](docs/zh-TW/03-embedding-models.md) | 選 embedding 模型：四個模型實測比賽 |
| [4](docs/zh-TW/04-search.md) | 搜尋：向量＋關鍵字，權重為什麼是 0.3 |
| [5](docs/zh-TW/05-evaluate.md) | 怎麼知道準不準：自己出考題 |
| [6](docs/zh-TW/06-references.md) | 參考文獻統計：為什麼不能用 DOI 合併 |
| [7](docs/zh-TW/07-writing-patterns.md) | AI 歸納寫法：逼 AI 附出處，再用程式核對 |
| [8](docs/zh-TW/08-pre-submission-checks.md) | 送審前檢查：重複度、題材、格式、文獻年份 |
| [9](docs/zh-TW/09-optimization.md) | 讓搜尋更準（reranker、改寫問題）與逐段評語：兩份考卷、哪些改法有用、哪些是假象 |
| [10](docs/zh-TW/10-cloud.md) | 搬上雲端：Cloudflare 個人網頁版（帳號密碼鎖住、手機也能用）、近似分數的坑、規則怎麼確認搬得一模一樣 |

英文版預留在 [docs/en](docs/en/)，尚未翻譯。

## 五分鐘試跑（用 repo 附的虛構範例）

```bash
git clone https://github.com/Imeipopo/nursing-case-rag-tutorial.git
cd nursing-case-rag-tutorial
brew install poppler                      # 讀 PDF 用
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export OPENROUTER_API_KEY=sk-or-...       # 第 0 章教你申請

python -m nursing_rag.index examples/cases                  # 建索引（約 5 秒）
python -m nursing_rag.search "中風後喝水會嗆到"              # 搜尋
python -m nursing_rag.writing "腦中風病人跌倒預防"           # AI 歸納寫法
python -m nursing_rag.checks examples/drafts/draft_bad.txt  # 送審前檢查（故意埋錯的草稿）
python -m nursing_rag.review examples/drafts/draft_bad.txt  # 逐段評語（只說缺什麼，不代寫）
```

`examples/` 裡的個案報告、草稿和參考文獻**全部是虛構的**，期刊名都標了「示範」，只用來練習。

## 實測數據從哪來

文中的模型比較與門檻，是作者用約 1,380 篇已刊登的台灣護理個案報告實測的結果（2026 年 12 月）。**那些期刊全文有著作權，不會也不能放在這個 repo**；你要用自己合法取得的 PDF 建自己的資料庫。

## 測試環境

macOS（Apple Silicon）、Python 3.12、poppler（pdftotext）、OpenRouter API。Windows 沒有測過。掃描檔 OCR 要另外 `pip install ocrmac`（只有 Mac 能用，選裝）。

```bash
pytest -q        # 沒設金鑰時跑 22 個離線測試；設了金鑰會多跑 6 個（花費約 0.07 美元，大部分是逐段評語）
```

## 授權

程式碼與文件採 [MIT](LICENSE)。評分表內容引自台灣護理學會公開文件（[n3_rubric.json](nursing_rag/n3_rubric.json) 內附來源網址），送審前請以學會最新公告為準。
