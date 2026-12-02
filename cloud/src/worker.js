import { check, review, writing } from "./assist.js";

// 雲端版：登入、搜尋（第 10 章）。搜尋流程和 nursing_rag/search.py 一樣：
// 改寫問題 → 向量（Vectorize）＋關鍵字（D1 FTS5）→ RRF 合併 → reranker 精排前 20 篇

const OPENROUTER = "https://openrouter.ai/api/v1";
const EMBED_MODEL = "qwen/qwen3-embedding-8b";
const EMBED_DIM = 1024;
const REWRITE_MODEL = "anthropic/claude-haiku-5.5";
const RERANK_MODEL = "voyageai/rerank-3";
const RERANK_POOL = 20;
const KEYWORD_WEIGHT = 0.3;
const RRF_K = 60;
// Vectorize 預設回傳「壓縮過的近似分數」，排名會和精確計算有出入；加 returnValues 才是精確分數，
// 但一次最多只能取 50 段（不加可以取 100 段）。三種做法用考卷比過，見第 10 章
const VECTOR_MODE = "exact";

export async function vectorQuery(env, v, mode = VECTOR_MODE) {
  const exact = () => env.VECTORS.query(v, { topK: 50, returnValues: true });
  const approx = () => env.VECTORS.query(v, { topK: 100 });
  const pick = (r) => r.matches.map((m) => ({ id: Number(m.id), score: m.score }));
  if (mode === "exact") return pick(await exact());
  if (mode === "approx") return pick(await approx());
  const [e, a] = await Promise.all([exact(), approx()]);       // 精確的 50 段在前，近似多抓到的接在後面
  const seen = new Set(e.matches.map((m) => m.id));
  return pick(e).concat(pick({ matches: a.matches.filter((m) => !seen.has(m.id)) }));
}
const KEYWORD_TOPK = 500;
export const QUERY_INSTRUCT = "Instruct: 根據護理相關問題，從護理個案報告中找出相關段落\nQuery: ";
const REWRITE_PROMPT = "把下面這句搜尋問句，改寫成台灣護理個案報告會用的專業用語" +
  "（疾病名稱、護理診斷、照護措施），只輸出改寫後的一句話，" +
  "不要加入原句沒有的病情或情境。\n\n問句：";

const SESSION_DAYS = 30;
const MAX_FAILS = 5;            // 同一個 IP 15 分鐘內輸錯 5 次就先擋
const FAIL_WINDOW = 15 * 60;
const API = { "/api/search": search, "/api/writing": writing, "/api/check": check, "/api/review": review };
const PUBLIC_PATHS = new Set(["/login", "/login.html", "/login.css", "/api/login", "/style.css", "/favicon.svg"]);

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    try {
      if (url.pathname === "/api/login" && request.method === "POST") return await login(request, env);
      if (!PUBLIC_PATHS.has(url.pathname) && !(await loggedIn(request, env))) {
        if (url.pathname.startsWith("/api/")) return json({ error: "請先登入" }, 401);
        return Response.redirect(`${url.origin}/login`, 302);
      }
      if (url.pathname === "/api/logout" && request.method === "POST") return await logout(request, env);
      if (request.method === "POST" && API[url.pathname]) return json(await API[url.pathname](await request.json(), env));
      if (url.pathname.startsWith("/api/")) return json({ error: "沒有這個功能" }, 404);
      return env.ASSETS.fetch(request);
    } catch (e) {
      return json({ error: String(e.message || e) }, 500);
    }
  },
};

function json(data, status = 200, headers = {}) {
  return new Response(JSON.stringify(data), {
    status, headers: { "content-type": "application/json; charset=utf-8", ...headers },
  });
}

// ---------- 登入 ----------

const enc = new TextEncoder();
const b64 = (buf) => btoa(String.fromCharCode(...new Uint8Array(buf)));
const unb64 = (s) => Uint8Array.from(atob(s), (c) => c.charCodeAt(0));
const hex = (buf) => [...new Uint8Array(buf)].map((x) => x.toString(16).padStart(2, "0")).join("");
const sha256 = async (s) => hex(await crypto.subtle.digest("SHA-256", enc.encode(s)));

function sameBytes(a, b) {
  if (a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a[i] ^ b[i];
  return diff === 0;
}

// LOGIN_PASS_HASH 格式：pbkdf2$次數$鹽(base64)$雜湊(base64)，用 cloud/make_password.py 產生
async function checkPassword(pass, stored) {
  const [algo, iter, salt, hash] = (stored || "").split("$");
  if (algo !== "pbkdf2") throw new Error("伺服器的 LOGIN_PASS_HASH 沒設定好");
  const key = await crypto.subtle.importKey("raw", enc.encode(pass), "PBKDF2", false, ["deriveBits"]);
  const bits = await crypto.subtle.deriveBits(
    { name: "PBKDF2", hash: "SHA-256", salt: unb64(salt), iterations: Number(iter) }, key, 256);
  return sameBytes(new Uint8Array(bits), unb64(hash));
}

async function login(request, env) {
  const ip = request.headers.get("cf-connecting-ip") || "unknown";
  const now = Math.floor(Date.now() / 1000);
  const fail = await env.DB.prepare("SELECT count, first_at FROM login_fails WHERE ip = ?").bind(ip).first();
  if (fail && now - fail.first_at < FAIL_WINDOW && fail.count >= MAX_FAILS) {
    return json({ error: "輸錯太多次，請 15 分鐘後再試" }, 429);
  }
  const { user = "", pass = "" } = await request.json();
  const okUser = sameBytes(enc.encode(user), enc.encode(env.LOGIN_USER || ""));
  const okPass = await checkPassword(pass, env.LOGIN_PASS_HASH);   // 帳號錯也照算一次，回應時間才不會洩漏帳號對不對
  if (!(okUser && okPass)) {
    if (!fail || now - fail.first_at >= FAIL_WINDOW) {
      await env.DB.prepare("INSERT OR REPLACE INTO login_fails VALUES (?, 1, ?)").bind(ip, now).run();
    } else {
      await env.DB.prepare("UPDATE login_fails SET count = count + 1 WHERE ip = ?").bind(ip).run();
    }
    return json({ error: "帳號或密碼不對" }, 401);
  }
  await env.DB.prepare("DELETE FROM login_fails WHERE ip = ?").bind(ip).run();
  await env.DB.prepare("DELETE FROM sessions WHERE expires < ?").bind(now).run();
  const token = hex(crypto.getRandomValues(new Uint8Array(32)));
  const maxAge = SESSION_DAYS * 86400;
  await env.DB.prepare("INSERT INTO sessions VALUES (?, ?)").bind(await sha256(token), now + maxAge).run();
  return json({ ok: true }, 200, {
    "set-cookie": `sid=${token}; HttpOnly; Secure; SameSite=Strict; Path=/; Max-Age=${maxAge}`,
  });
}

function sessionToken(request) {
  const m = (request.headers.get("cookie") || "").match(/(?:^|;\s*)sid=([0-9a-f]{64})/);
  return m ? m[1] : null;
}

async function loggedIn(request, env) {
  const token = sessionToken(request);
  if (!token) return false;
  const row = await env.DB.prepare("SELECT expires FROM sessions WHERE token_hash = ?").bind(await sha256(token)).first();
  return !!row && row.expires > Date.now() / 1000;
}

async function logout(request, env) {
  const token = sessionToken(request);
  if (token) await env.DB.prepare("DELETE FROM sessions WHERE token_hash = ?").bind(await sha256(token)).run();
  return json({ ok: true }, 200, { "set-cookie": "sid=; HttpOnly; Secure; SameSite=Strict; Path=/; Max-Age=0" });
}

// ---------- 搜尋 ----------

export async function openrouter(env, path, payload) {
  const r = await fetch(`${OPENROUTER}/${path}`, {
    method: "POST",
    headers: { authorization: `Bearer ${env.OPENROUTER_API_KEY}`, "content-type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (r.status === 402) throw new Error("OpenRouter 帳戶餘額不足（402），請先儲值");
  if (!r.ok) throw new Error(`OpenRouter ${path} 失敗（${r.status}）：${(await r.text()).slice(0, 300)}`);
  return r.json();
}

async function rewriteQuery(env, query) {
  const d = await openrouter(env, "chat/completions", {
    model: REWRITE_MODEL, temperature: 0, max_tokens: 600, reasoning: { enabled: false },
    messages: [{ role: "user", content: REWRITE_PROMPT + query }],
  });
  const text = (d.choices[0].message.content || "").trim();
  if (!text) throw new Error("改寫問題的模型沒有回內容，可以先關掉「改寫」再搜");
  return text;
}

export async function embedTexts(env, texts) {
  const d = await openrouter(env, "embeddings", { model: EMBED_MODEL, input: texts });
  return d.data.sort((a, b) => a.index - b.index).map((x) => {
    const v = x.embedding.slice(0, EMBED_DIM);
    const norm = Math.hypot(...v);
    return v.map((y) => y / norm);
  });
}

async function embedQuery(env, text) {
  return (await embedTexts(env, [text]))[0];
}

// 和 Python 版 grams() 一樣：相容漢字換回標準字，中文切兩字詞，英數保留整個詞
export function grams(text) {
  const t = text.replace(/[⺀-⿟豈-﫿]/g, (c) => c.normalize("NFKC")).toLowerCase();
  const zh = t.match(/[一-鿿]/g) || [];
  const out = [];
  for (let i = 0; i + 1 < zh.length; i++) out.push(zh[i] + zh[i + 1]);
  return out.concat(t.match(/[a-z0-9]{2,}/g) || []);
}

async function chunkInfo(env, ids) {
  if (!ids.length) return new Map();
  const { results } = await env.DB.prepare(
    "SELECT id, doc FROM chunks WHERE id IN (SELECT value FROM json_each(?))").bind(JSON.stringify(ids)).all();
  return new Map(results.map((r) => [r.id, r.doc]));
}

// 段落分數 → 每篇取最高分那段，依分數排序：[{doc, chunk}]
function bestPerDoc(scored, docOf) {
  const seen = new Map();
  for (const { id } of scored) {
    const doc = docOf.get(id);
    if (doc !== undefined && !seen.has(doc)) seen.set(doc, id);
  }
  return [...seen].map(([doc, chunk]) => ({ doc, chunk }));
}

export async function search(body, env) {
  const original = String(body.q || "").trim();
  if (!original) throw new Error("請輸入要搜尋的內容");
  const top = Math.min(Number(body.top) || 10, 50);
  let query = original, rewritten = null;
  if (body.rewrite !== false) {
    rewritten = await rewriteQuery(env, original);
    query = `${original}\n${rewritten}`;      // 原句也留著，改寫跑偏時還有原句撐著
  }

  const terms = [...new Set(grams(query))];
  const [vec, kw] = await Promise.all([
    embedQuery(env, QUERY_INSTRUCT + query).then((v) => vectorQuery(env, v, body.vectorMode || VECTOR_MODE)),
    terms.length
      ? env.DB.prepare(`SELECT rowid AS id, bm25(chunk_fts) AS s FROM chunk_fts WHERE chunk_fts MATCH ?
                        ORDER BY s LIMIT ${KEYWORD_TOPK}`).bind(terms.map((g) => `"${g}"`).join(" OR ")).all()
      : { results: [] },
  ]);
  const vecScored = vec;
  const kwScored = kw.results.map((r) => ({ id: r.id, score: -r.s }));
  const docOf = await chunkInfo(env, [...new Set([...vecScored, ...kwScored].map((x) => x.id))]);
  const vecDocs = bestPerDoc(vecScored, docOf);
  const kwDocs = bestPerDoc(kwScored, docOf);

  const fused = new Map();
  for (const [weight, list] of [[1, vecDocs], [KEYWORD_WEIGHT, kwDocs]]) {
    list.forEach(({ doc }, pos) => fused.set(doc, (fused.get(doc) || 0) + weight / (RRF_K + pos + 1)));
  }
  let ranked = [...fused.keys()].sort((a, b) => fused.get(b) - fused.get(a));
  if (Array.isArray(body.types) && body.types.length) {      // 例如寫法建議只用個案報告（排除實證文章）
    const { results } = await env.DB.prepare("SELECT id, type FROM docs WHERE id IN (SELECT value FROM json_each(?))")
      .bind(JSON.stringify(ranked)).all();
    const type = new Map(results.map((r) => [r.id, r.type]));
    ranked = ranked.filter((d) => body.types.includes(type.get(d)));
  }
  const vecChunk = new Map(vecDocs.map((x) => [x.doc, x.chunk]));
  const kwChunk = new Map(kwDocs.map((x) => [x.doc, x.chunk]));

  const need = ranked.slice(0, Math.max(top, body.rerank === false ? 0 : RERANK_POOL));
  const chunkIds = [...new Set(need.flatMap((d) => [vecChunk.get(d), kwChunk.get(d)]).filter((x) => x !== undefined))];
  const [chunkRows, docRows] = await Promise.all([
    env.DB.prepare("SELECT id, text, section FROM chunks WHERE id IN (SELECT value FROM json_each(?))")
      .bind(JSON.stringify(chunkIds)).all(),
    env.DB.prepare("SELECT id, title, journal, year, url, type FROM docs WHERE id IN (SELECT value FROM json_each(?))")
      .bind(JSON.stringify(need)).all(),
  ]);
  const chunk = new Map(chunkRows.results.map((r) => [r.id, r]));
  const doc = new Map(docRows.results.map((r) => [r.id, r]));

  if (body.rerank !== false) {
    const cands = ranked.slice(0, RERANK_POOL);
    const texts = cands.map((d) => {
      const main = vecChunk.get(d) ?? kwChunk.get(d), k = kwChunk.get(d);
      const parts = [`題目：${doc.get(d).title}`, chunk.get(main).text];
      if (k !== undefined && k !== main) parts.push(chunk.get(k).text);   // 關鍵字最像的另一段
      return parts.join("\n");
    });
    const d = await openrouter(env, "rerank", { model: RERANK_MODEL, query, documents: texts });
    const order = d.results.sort((a, b) => (b.relevance_score || 0) - (a.relevance_score || 0)).map((x) => cands[x.index]);
    ranked = order.concat(ranked.slice(RERANK_POOL));
  }

  return {
    rewritten,
    hits: ranked.slice(0, top).map((d) => {
      const c = chunk.get(vecChunk.get(d) ?? kwChunk.get(d));
      return { ...doc.get(d), score: fused.get(d), snippet: c.text, section: c.section || "" };
    }),
  };
}
