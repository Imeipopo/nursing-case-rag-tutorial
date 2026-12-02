# 第 10 章　搬上雲端：手機也能用的個人網頁版

前九章的工具都在自己的 Mac 上跑，出門就用不到。這一章把搜尋、寫法建議、送審檢查做成一個網頁，放在 Cloudflare 上，用帳號密碼鎖住，**只有你自己登得進去**。手機、醫院電腦都能開，Mac 關機也沒關係。

先講結論：

- 雲端版和 Mac 版用同一份索引、同一套規則，作者用兩份考卷 800 題比過，**分數差不到 1 分**
- 費用：Cloudflare Workers 付費方案每月 5 美元；作者的資料量（1,411 篇）在方案內含額度裡，幾乎沒有額外費用
- 程式在 `cloud/` 資料夾，不需要另外寫

## 10.1 搬上雲端之前，三件事要想清楚

**1. 資料的版權。** 你的資料庫如果有從期刊資料庫下載的全文，那些文章的版權不是你的。放在自己 Mac 上自用，和放到網路上是兩回事：只要網址外流、又沒有鎖，就等於把全文公開。所以這一章的網頁**一定要登入才能用**，連網頁本身、資料 API 都擋（10.5）。不要把網址或帳號分享給別人。

**2. 病人資料。** 送審檢查要上傳草稿。草稿會傳到 Cloudflare 做檢查，「逐段評語」還會送到 OpenRouter 給模型讀。送出前請先刪掉病人姓名、病歷號、床號、醫院與單位名稱（網頁上也有提醒）。

**3. 金鑰。** OpenRouter 金鑰存在 Cloudflare 的「秘密變數」裡，網頁看不到、也不會出現在程式碼裡。但任何登得進去的人都能花你的額度，這也是為什麼一定要鎖。

## 10.2 雲端版長什麼樣

```
你的手機／電腦
   │  登入（帳號密碼）
   ▼
Cloudflare Worker（cloud/src/worker.js）── 登入檢查：沒登入什麼都拿不到
   │
   ├─ D1 資料庫：個案、段落全文、關鍵字索引（第 4 章的兩字詞）
   ├─ Vectorize：每段的向量（第 3 章）
   └─ OpenRouter：改寫問題、精排、寫法建議、逐段評語
```

對照 Mac 版：

| Mac 版 | 雲端版 |
|---|---|
| `vectors.npy` | Vectorize（Cloudflare 的向量資料庫） |
| `bm25.npz` | D1 的 FTS5 全文索引，存的是切好的兩字詞 |
| `chunks.json`、`docs.json` | D1 的 `chunks`、`docs` 兩張表 |
| `search.py` | `cloud/src/worker.js` |
| `checks.py`、`refs.py` | `cloud/src/checks.js`（照抄規則） |
| `writing.py`、`review.py` | `cloud/src/assist.js` |
| 讀 Word 的 python-docx | `cloud/public/docx.js`，在你的瀏覽器裡讀 |

## 10.3 作者踩到的坑：Vectorize 預設給的是「近似分數」

剛搬上去時，不改寫、不精排的搜尋，雲端平均比 Mac 低 2.5 分，口語問法最多差 5 分。查了很久，原因是：

**Vectorize 為了快，預設回傳的是向量「壓縮過」之後算的近似分數。** 作者拿一段文字查它自己（正確答案應該是 1.0 分、排第一）：

| 名次 | 預設（近似） | 加 `returnValues: true`（精確） | Mac 版（numpy） |
|---|---|---|---|
| 1 | 0.930（自己） | 1.000（自己） | 1.000（自己） |
| 2 | 0.828 | 0.884 | 0.884 |
| 6 | 0.784（**另一篇**） | 0.841 | 0.841 |

近似分數不只數字不同，**連排名都會換**。加上 `returnValues: true` 就和 Mac 版完全一樣，代價是一次最多只能取 50 段（近似可以取 100 段）。

作者三種做法都考過（不改寫、不精排，兩份考卷四組題目的第 1 名命中平均）：

| 做法 | 平均 | 和 Mac 第 1 名相同的比例 |
|---|---|---|
| Mac 版（全部 4 萬段精確計算） | 69.5 | — |
| 近似、取 100 段 | 67.0 | 89.5% |
| **精確、取 50 段（預設）** | **69.0** | **97.0%** |
| 精確 50 段＋近似補到 100 段 | 69.25 | 96.5% |

所以預設用「精確、取 50 段」，一次查詢、最簡單。送審檢查的「題材稀有度」更一定要精確：它的門檻 0.82／0.785 是在 Mac 上用精確分數量出來的（第 8 章），用近似分數會整個偏掉。

> 教訓：**換了底層工具，就要用同一份考卷重考。** 程式邏輯一樣，不代表結果一樣。

開了改寫＋精排之後（實際使用的設定），雲端和 Mac 的分數：

| | 摘要考卷 | 內文考卷 |
|---|---|---|
| Mac 版 | 86.0／98.0 | 82.5／94.5 |
| 雲端版（精確、取 50 段） | 86.0／97.5 | 83.0／95.0 |

（第 1 名命中％／前 5 名命中％。reranker 會把前 20 篇重新排序，第一輪那一點點差距到這裡就看不出來了。）

## 10.4 規則怎麼確定搬得一模一樣

送審檢查的規則（找段落、拆參考文獻、算收案期間、字型大小……）是從 Python 改寫成 JavaScript 的。改寫最怕「看起來一樣，其實有細節不同」。作者的做法：**拿同一批資料，兩邊各跑一次，結果要完全相同。**

- `tests/test_cloud_parity.py`：範例草稿的結構、文獻年份、拆參考文獻，兩邊比對
- 作者另外拿資料庫裡 1,375 篇的參考文獻段跑過：拆出來的 19,849 筆文獻完全相同

第一次比對時 1,375 篇有 1,344 篇不同，原因只有一個：Python 的 `splitlines()` 把「換頁符號」`\f` 也當成換行，JavaScript 的 `split("\n")` 不會。PDF 轉出來的文字到處都是換頁符號，所以幾乎每篇都中。改成一樣的切法後，全部相同。

讀 Word 檔也是同樣做法：同一份 .docx，瀏覽器讀出來的段落、表格文字、字太小的地方，和 python-docx 完全一樣。

## 10.5 登入怎麼做的

- **密碼不存原文**：存的是 PBKDF2 雜湊（10 萬次），Cloudflare 上也看不到你的密碼
- **整站都擋**：網頁、程式檔、資料 API 都要先登入（`run_worker_first = true`），沒登入只看得到登入頁
- **輸錯 5 次鎖 15 分鐘**（同一個 IP），鎖住時連正確的密碼也進不去
- **登入一次維持 30 天**，登入憑證存在瀏覽器的 HttpOnly cookie，網頁上的程式讀不到
- 換密碼：重跑 `python make_password.py 帳號` 即可；要讓所有裝置都登出，清空 D1 的 `sessions` 表

作者上線前逐項測過：沒登入開首頁會被轉到登入頁、API 回 401、偽造的登入憑證被擋、輸錯 5 次第 6 次回 429。

## 10.6 動手做

需要：Cloudflare 帳號（升級 Workers 付費方案，每月 5 美元）、[Node.js](https://nodejs.org)、你在第 2～3 章建好的索引。

```bash
cd cloud
npm install -g wrangler           # Cloudflare 的指令工具
wrangler login                    # 瀏覽器會跳出來請你授權

# 1. 建資料庫和向量庫
wrangler d1 create nursing-rag
wrangler vectorize create nursing-rag --dimensions=1024 --metric=cosine
cp wrangler.example.toml wrangler.toml     # 把上面拿到的 database_id 貼進去

# 2. 匯出索引、上傳（作者 1,411 篇：資料 1 分鐘、向量 3 分鐘，向量上傳後 Cloudflare 還要幾分鐘建索引）
cd .. && python -m nursing_rag.cloud_export --data rag-data && cd cloud
wrangler d1 execute nursing-rag --remote --file schema.sql
wrangler d1 execute nursing-rag --remote --file ../rag-data/cloud/data.sql
wrangler vectorize insert nursing-rag --file ../rag-data/cloud/vectors.ndjson --batch-size 500
wrangler vectorize info nursing-rag        # vectorCount 等於段數才算建好

# 3. 設定金鑰和帳號密碼，上線
echo "$OPENROUTER_API_KEY" | wrangler secret put OPENROUTER_API_KEY
python make_password.py 你的帳號
wrangler deploy
```

`wrangler deploy` 會給你一個 `https://nursing-rag.你的名字.workers.dev` 網址。有自己的網域的話，可以在 `wrangler.toml` 加 `routes = [{ pattern = "rag.你的網域", custom_domain = true }]`。

資料庫更新（加了新的 PDF、重建索引）後，重做第 2 步即可：`schema.sql` 會先清空舊資料。

## 10.7 費用

| 項目 | 方案內含 | 作者用量 |
|---|---|---|
| Workers 付費方案 | 月費 5 美元 | — |
| Vectorize 存放 | 1,000 萬維 | 41,624 段 × 1024 維 ≈ 4,260 萬維，超出部分每月約 0.02 美元 |
| Vectorize 查詢 | 每月 5,000 萬維 | 每次查詢約 1,000 維，自己用不會超過 |
| D1 存放 | 5 GB | 約 130 MB |
| OpenRouter | 儲值制 | 和 Mac 版一樣：搜尋每次不到 0.01 美元；寫法建議、逐段評語每次約 0.12～0.13 美元 |

（2026 年 12 月 Cloudflare 官方價目；最新價格以[官網](https://developers.cloudflare.com/vectorize/platform/pricing/)為準。）

## 10.8 已知限制

- D1 一次處理不了太多同時進來的查詢。自己一個人用沒問題；作者跑 800 題考卷時開 8 個同時查，被回「overloaded」，降到 3 個就好了
- 讀 Word 檔只看段落、表格和字型大小，文字方塊、頁首頁尾裡的字讀不到（和 Mac 版一樣）
- PDF 草稿不支援，請先存成 .docx

## 給 Claude Code 的指令

> 我已經照第 2～3 章建好索引。請照教學第 10 章，幫我把這套工具架到我的 Cloudflare 帳號上：建 D1 和 Vectorize、匯出並上傳索引、設定 OpenRouter 金鑰。帳號密碼我自己用 make_password.py 設，不要經過你。上線後請用無痕視窗確認沒登入時什麼都看不到，再用 examples/queries.tsv 在雲端跑一次搜尋，告訴我分數和 Mac 版差多少。
