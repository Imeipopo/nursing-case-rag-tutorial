// 寫法建議、送審檢查、逐段評語（第 7、8、9 章的雲端版）。
// 規則和 Python 版一樣：只歸納、不代寫；引述要逐字對得上原文，對不上就標出來或擋下。

import { QUERY_INSTRUCT, embedTexts, openrouter, search, vectorQuery } from "./worker.js";
import {
  RUBRIC, SHINGLE, bodyWithoutRefs, findSections, fixCompat, popularRefs, recencyCheck, sectionText,
  shingles, splitLines, structureCheck, windows,
} from "./checks.js";

const CHAT_MODEL = "anthropic/claude-opus-5.5";
const norm = (s) => fixCompat(s).replace(/[\s　]+/g, "");
const todayTaipei = () => new Date(Date.now() + 8 * 3600e3).toISOString().slice(0, 10);

async function askJson(env, model, name, schema, system, user) {
  const d = await openrouter(env, "chat/completions", {
    model, temperature: 0.2, max_tokens: 16000,
    response_format: { type: "json_schema", json_schema: { name, strict: true, schema } },
    messages: [{ role: "system", content: system }, { role: "user", content: user }],
  });
  const choice = d.choices[0];
  if (choice.finish_reason === "length") throw new Error("模型輸出被截斷（max_tokens 不夠）");
  try {
    return { data: JSON.parse(choice.message.content), usage: d.usage || {} };
  } catch {
    throw new Error(`模型回傳的不是合法 JSON：${String(choice.message.content).slice(0, 300)}`);
  }
}

// ---------- 寫法建議（writing.py） ----------

const CATEGORIES = ["評估架構", "常見健康問題", "常用護理措施", "寫作提醒"];
const POINTS_SCHEMA = { type: "array", items: {
  type: "object", additionalProperties: false, required: ["point", "evidence"],
  properties: { point: { type: "string" }, evidence: { type: "array", items: {
    type: "object", additionalProperties: false, required: ["case", "quote"],
    properties: { case: { type: "integer" }, quote: { type: "string" } } } } } } };
const WRITING_SCHEMA = { type: "object", additionalProperties: false, required: CATEGORIES,
  properties: Object.fromEntries(CATEGORIES.map((c) => [c, POINTS_SCHEMA])) };

const WRITING_SYSTEM = `你是協助護理師準備台灣護理學會 N3 個案報告的寫作顧問。
你會拿到幾篇已刊登的相似個案（編號、題目、摘要、最相關的一段原文）。
任務：歸納這類個案「大家通常怎麼寫」，讓使用者參考方向，再寫出自己個案的個別性。

嚴格規則：
1. 只能根據提供的資料歸納，不可加入資料裡沒有的內容。
2. 每一點都要列出依據的個案編號，以及一句從該篇資料「逐字複製」的引述（10～40 字，不可改字、不可拼接）。
3. 不可替使用者寫任何段落草稿，只給方向與觀察。
4. 「寫作提醒」要提醒避免仿照、要寫出個案的獨特性；台灣護理學會禁止抄襲他人護理過程。

只輸出 JSON，格式：
{"評估架構": [{"point": "...", "evidence": [{"case": 編號, "quote": "..."}]}],
 "常見健康問題": [...], "常用護理措施": [...], "寫作提醒": [...]}
每類 2～5 點。"寫作提醒" 的 evidence 可以是空陣列。`;

async function docDetails(env, ids) {
  const [docs, metas] = await Promise.all([
    env.DB.prepare("SELECT id, extra FROM docs WHERE id IN (SELECT value FROM json_each(?))").bind(JSON.stringify(ids)).all(),
    env.DB.prepare("SELECT doc, text FROM chunks WHERE i = -1 AND doc IN (SELECT value FROM json_each(?))").bind(JSON.stringify(ids)).all(),
  ]);
  const meta = new Map(metas.results.map((r) => [r.doc, r.text]));
  return new Map(docs.results.map((r) => {
    const extra = JSON.parse(r.extra || "{}");
    // 摘要：教學範例的 head（全文開頭 800 字），或「題目＋關鍵詞＋摘要」那一段
    return [r.id, { abstract: extra.head || meta.get(r.id) || "", refs: extra.refs || "" }];
  }));
}

export async function writing(body, env) {
  const topic = String(body.topic || "").trim();
  if (!topic) throw new Error("請輸入主題");
  const cases = Math.min(Number(body.cases) || 8, 15);
  const { hits, rewritten } = await search({ q: topic, top: 30, types: ["case"] }, env);
  const details = await docDetails(env, hits.map((h) => h.id));
  const material = hits.slice(0, cases).map((h, i) => ({ n: i + 1, hit: h, abstract: details.get(h.id).abstract }));

  const blocks = material.map((m) => `【個案${m.n}】${m.hit.title}（${m.hit.journal} ${m.hit.year}）\n摘要：${m.abstract}\n相關段落：${m.hit.snippet}`);
  const { data, usage } = await askJson(env, body.model || CHAT_MODEL, "writing_patterns", WRITING_SCHEMA, WRITING_SYSTEM,
    `主題：${topic}\n\n` + blocks.join("\n\n"));

  const source = new Map(material.map((m) => [m.n, norm(m.abstract + m.hit.snippet + m.hit.title)]));
  const points = Object.fromEntries(CATEGORIES.map((cat) => [cat, (data[cat] || []).map((p) => {
    const ev = p.evidence || [];
    const bad = ev.filter((e) => !(source.get(e.case) || "").includes(norm(e.quote || ""))).map((e) => e.quote);
    const cited = [...new Set(ev.map((e) => e.case).filter((c) => source.has(c)))].sort((a, b) => a - b);
    const verified = !bad.length && (cited.length > 0 || cat === "寫作提醒");
    return { text: p.point, cases: cited, verified, badQuotes: bad };
  })]));

  const refs = popularRefs(hits.map((h) => ({ id: h.id, refs: details.get(h.id).refs })), 10)
    .map((r) => ({ ...r, citedBy: r.citedBy.map((id) => hits.findIndex((h) => h.id === id) + 1).sort((a, b) => a - b) }));
  return {
    rewritten, points, usage,
    cases: material.map((m) => ({ n: m.n, title: m.hit.title, journal: m.hit.journal, year: m.hit.year, url: m.hit.url })),
    refs, refPool: hits.map((h, i) => ({ n: i + 1, title: h.title, url: h.url })),
  };
}

// ---------- 送審檢查（checks.py） ----------

const FLAG_CONTAINMENT = 0.3;
const TOO_CLOSE = 0.82;
const CLOSE = 0.785;

async function chunkTexts(env, ids) {
  const { results } = await env.DB.prepare(
    "SELECT c.id, c.doc, c.text, d.title, d.journal, d.year FROM chunks c JOIN docs d ON d.id = c.doc WHERE c.id IN (SELECT value FROM json_each(?))")
    .bind(JSON.stringify(ids)).all();
  return new Map(results.map((r) => [r.id, r]));
}

async function inBatches(items, size, fn) {
  const out = [];
  for (let i = 0; i < items.length; i += size) out.push(...await Promise.all(items.slice(i, i + size).map(fn)));
  return out;
}

async function duplicateCheck(env, bodyText) {
  const wins = windows(bodyText);
  if (!wins.length) return { check: "重複度", ok: true, message: "沒有可比對的內文", section: null, detail: [] };
  const vecs = [];
  for (let i = 0; i < wins.length; i += 64) vecs.push(...await embedTexts(env, wins.slice(i, i + 64).map((w) => QUERY_INSTRUCT + w)));
  const cands = await inBatches(vecs, 10, (v) => env.VECTORS.query(v, { topK: 5, returnValues: true }).then((r) => r.matches.map((m) => Number(m.id))));
  const texts = await chunkTexts(env, [...new Set(cands.flat())]);
  let total = 0, matched = 0;
  const flagged = [];
  wins.forEach((w, k) => {
    const ws = shingles(w);
    if (!ws.size) return;
    const union = new Set();
    let bestRatio = 0, best = null;
    for (const ci of cands[k]) {
      const c = texts.get(ci);
      if (!c) continue;
      const cs = shingles(c.text);
      let hit = 0;
      for (const s of ws) if (cs.has(s)) { hit++; union.add(s); }
      if (hit / ws.size > bestRatio) { bestRatio = hit / ws.size; best = c; }
    }
    total += ws.size;
    matched += union.size;
    if (bestRatio >= FLAG_CONTAINMENT) {
      flagged.push(`${Math.round(bestRatio * 100)}% 相同｜「${[...w].slice(0, 30).join("")}…」 ↔ ${best.title}（${best.journal} ${best.year}）`);
    }
  });
  const rate = total ? matched / total : 0;
  let message = `整體重複率 ${(rate * 100).toFixed(1)}%；${flagged.length}/${wins.length} 段有大量連續相同文字`;
  if (flagged.length) message += "，請改寫成你自己的描述（學會禁止抄襲他人護理過程）";
  return { check: "重複度", ok: !flagged.length, message, section: null, detail: flagged };
}

async function rarityCheck(env, topic, year) {
  const [v] = await embedTexts(env, [QUERY_INSTRUCT + topic]);
  const matches = await vectorQuery(env, v, "exact");        // 門檻是用精確分數量的，這裡一定要精確
  const info = await chunkTexts(env, matches.map((m) => m.id));
  const best = new Map();       // 每篇取最像的那段
  for (const m of matches) {
    const c = info.get(m.id);
    if (c && !best.has(c.doc)) best.set(c.doc, { score: m.score, title: c.title, year: c.year });
  }
  const top = [...best.values()].slice(0, 20);
  const recent = top.filter((d) => (d.year || 0) >= year - 5).length;
  const first = top[0];
  let message = `最相近的 20 篇中，近 5 年有 ${recent} 篇。最像的是「${first.title}」（相似度 ${first.score.toFixed(3)}）`;
  if (first.score >= TOO_CLOSE) message += "：接近程度已經像在描述同一篇個案，請確認不是重複題材，並寫出明顯不同之處";
  else if (first.score >= CLOSE) message += "：比大多數已刊登個案和它們最像的那篇還接近，建議凸顯你的個案獨特的地方";
  else message += "：在一般範圍內（已刊登個案和最像的另一篇，中位數約 0.765）";
  return { check: "題材稀有度", ok: first.score < CLOSE, message, section: null,
           detail: top.slice(0, 10).map((d) => `${d.score.toFixed(3)}｜${d.title}（${d.year}）`) };
}

function readDraft(body) {
  const text = fixCompat(String(body.text || ""));
  if (text.replace(/\s/g, "").length < 50) throw new Error("草稿內容太少，請確認檔案有文字");
  return {
    text,
    paragraphs: Array.isArray(body.paragraphs) ? body.paragraphs.map((p) => fixCompat(String(p))) : splitLines(text),
    tableText: fixCompat(String(body.tableText || "")),
    smallFonts: Array.isArray(body.smallFonts) ? body.smallFonts.slice(0, 200).map(String) : [],
  };
}

export async function check(body, env) {
  const draft = readDraft(body);
  const today = todayTaipei();
  const found = findSections(draft.paragraphs);
  const bodyText = bodyWithoutRefs(draft.paragraphs, found);
  const topic = sectionText(draft.paragraphs, found, "摘要") || [...bodyText].slice(0, 500).join("");
  const [dup, rare] = await Promise.all([duplicateCheck(env, bodyText), rarityCheck(env, topic, Number(today.slice(0, 4)))]);
  const out = [dup, rare, ...structureCheck(draft, today, body.deadline || null)];
  const refsText = sectionText(draft.paragraphs, found, "參考資料");
  if (refsText) out.push(recencyCheck(refsText, Number(today.slice(0, 4))));
  return { findings: out, points: Object.fromEntries(RUBRIC.sections.map((s) => [s.name, s.points])), shingle: SHINGLE };
}

// ---------- 逐段評語（review.py） ----------

const STATUS = ["有寫到", "部分", "沒寫到"];
const REVIEW_SCHEMA = { type: "object", additionalProperties: false, required: ["items"], properties: {
  items: { type: "array", items: {
    type: "object", additionalProperties: false,
    required: ["section", "item", "status", "comment", "quote"],
    properties: { section: { type: "string" }, item: { type: "string" },
      status: { type: "string", enum: STATUS }, comment: { type: "string" }, quote: { type: "string" } } } } } };

const REVIEW_SYSTEM = `你是台灣護理學會 N3 個案報告的送審前檢查助手。你會拿到評分表每一項，以及使用者草稿各段原文。
請逐項判斷草稿「有寫到／部分／沒寫到」，並寫一句評語說明缺什麼、可以往哪個方向補。

嚴格規則（違反會被程式擋下）：
1. 絕對不可替使用者寫句子、段落或範例，不可提供「可以改成……」的改寫文字。只能描述缺什麼、要補哪一類資料。
2. 評語裡如果用「」引用文字，只能引用草稿原文。
3. status 是「有寫到」或「部分」時，quote 必須是從草稿逐字複製的一句（10～40 字）作為依據；「沒寫到」時 quote 給空字串。
4. 不打分數、不預測會不會通過。
5. 評分表的每一項都要回覆，section 和 item 照抄評分表的文字。`;

export async function review(body, env) {
  const draft = readDraft(body);
  const found = findSections(draft.paragraphs);
  const sections = Object.fromEntries(Object.keys(found).map((name) => [name, sectionText(draft.paragraphs, found, name)]));
  const rubric = RUBRIC.sections.map((s) => `【${s.name}】` + s.items.map(([i, p]) => `${i}（${p} 分）`).join("；")).join("\n");
  const text = Object.entries(sections).map(([k, v]) => `〈${k}〉\n${v || "（這一段是空的）"}`).join("\n\n");
  const missing = RUBRIC.sections.map((s) => s.name).filter((n) => !(n in sections) && n !== "文字敘述");
  const { data, usage } = await askJson(env, body.model || CHAT_MODEL, "rubric_review", REVIEW_SCHEMA, REVIEW_SYSTEM,
    `評分表：\n${rubric}\n\n草稿找不到的段落：${missing.join("、") || "無"}\n\n草稿各段：\n${text}`);

  const points = new Map(RUBRIC.sections.flatMap((s) => s.items.map(([i, p]) => [`${s.name}\t${i}`, p])));
  const src = norm(draft.text);
  const items = (data.items || []).map((it) => {
    const item = it.item.replace(/\s*[（(]\d+\s*分[）)]\s*$/, "");
    const rv = { section: it.section, item, points: points.get(`${it.section}\t${item}`) || 0,
                 status: it.status, comment: it.comment, quote: it.quote, problem: "" };
    if (rv.status !== "沒寫到" && !src.includes(norm(rv.quote))) rv.problem = "依據的引述在草稿裡找不到";
    const foreign = [...rv.comment.matchAll(/「([^」]{8,})」/g)].map((m) => m[1]).filter((q) => !src.includes(norm(q)));
    if (foreign.length) {
      rv.problem = "評語含有不是草稿原文的句子，疑似代寫，已隱藏";
      rv.comment = "";
    }
    return rv;
  });
  return { items, usage };
}
