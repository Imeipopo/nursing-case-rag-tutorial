// 送審前檢查中「不用呼叫模型」的部分，照 nursing_rag/checks.py、refs.py 移植（第 8、10 章）。
// tests/test_cloud_parity.py 會用同一份草稿比對兩邊結果。

import RUBRIC from "../../nursing_rag/n3_rubric.json" with { type: "json" };

export { RUBRIC };
export const POINTS = Object.fromEntries(RUBRIC.sections.map((s) => [s.name, s.points]));
const RULES = RUBRIC.hard_rules;

export const SECTION_PATTERNS = {
  "摘要": /摘\s*要/,
  "前言": /前\s*言|緒\s*論/,
  "文獻查證": /文\s*獻\s*(查\s*證|探\s*討|回\s*顧)/,
  "護理評估": /護理評估|個案簡介|個案介紹|個案資料/,
  "問題確立": /問題確立|護理問題|健康問題|護理診斷/,
  "護理措施": /護理措施|護理計畫|護理過程/,
  "結果評值": /評\s*值/,
  "討論與結論": /討\s*論|結\s*論/,
  "參考資料": /參\s*考\s*(文\s*獻|資\s*料)/,
};
const INSTITUTION = /[一-鿿]{2,12}(?:醫院|醫學中心|分院|院區|診所|護理之家|大學|科技大學|護理學院|醫專)/g;
const THANKS = /^\s*(致\s*謝|謝\s*辭)|感謝[一-鿿]{0,10}(醫師|護理長|督導|主任|老師|教授|學姊|學長)/;
const DATE = /(?:((?:19|20)\d{2})|民國\s*(\d{2,3}))\s*[年/.\-]\s*(\d{1,2})\s*[月/.\-]\s*(\d{1,2})/g;

export function fixCompat(text) {
  return text.replace(/[⺀-⿟豈-﫿]/g, (c) => c.normalize("NFKC"));
}
const noSpace = (s) => s.replace(/\s/g, "");
// 和 Python 的 str.splitlines() 一樣：換頁符號 \f 等也算換行（PDF 轉出來的文字常有）
export const splitLines = (s) => s.split(/\r\n|[\n\r\v\f\x1c\x1d\x1e\x85\u2028\u2029]/);
const finding = (check, ok, message, section = null, detail = []) => ({ check, ok, message, section, detail });

// ---------- 切段 ----------

export function findSections(lines) {
  const found = {};
  lines.forEach((ln, i) => {
    const s = ln.trim();
    if (!s || [...s].length > 30) return;
    for (const [name, pat] of Object.entries(SECTION_PATTERNS)) {
      if (!(name in found) && pat.test(s)) found[name] = i;
    }
  });
  return found;
}

export function sectionText(lines, found, name) {
  if (!(name in found)) return "";
  const start = found[name];
  const later = Object.values(found).filter((i) => i > start);
  const end = later.length ? Math.min(...later) : lines.length;
  return lines.slice(start + 1, end).filter((ln) => !/^\s*關\s*鍵\s*(詞|字)/.test(ln)).join("\n").trim();
}

export function bodyWithoutRefs(lines, found) {
  return lines.slice(found["前言"] ?? 0, found["參考資料"] ?? lines.length).join("\n");
}

// ---------- 重複度用的切片 ----------

export const SHINGLE = 8;
const clean = (s) => s.toLowerCase().replace(/[^\p{L}\p{N}_一-鿿]/gu, "");
export function shingles(s) {
  const c = [...clean(s)];
  const out = new Set();
  for (let i = 0; i + SHINGLE <= c.length; i++) out.add(c.slice(i, i + SHINGLE).join(""));
  return out;
}

export function windows(text, size = 200) {
  const sents = text.split(/(?<=[。！？；\n])/).filter((s) => s.trim());
  const out = [];
  let cur = "";
  for (const s of sents) {
    cur += s;
    if ([...cur].length >= size) { out.push(cur.trim()); cur = ""; }
  }
  if ([...cur.trim()].length >= 40) out.push(cur.trim());
  return out;
}

// ---------- 日期 ----------

const ymd = (y, m, d) => `${y}-${String(m).padStart(2, "0")}-${String(d).padStart(2, "0")}`;

export function parseDates(text) {
  const out = [];
  for (const m of text.matchAll(DATE)) {
    const y = m[1] ? Number(m[1]) : Number(m[2]) + 1911;
    const mo = Number(m[3]), d = Number(m[4]);
    const dt = new Date(Date.UTC(y, mo - 1, d));
    if (dt.getUTCFullYear() === y && dt.getUTCMonth() === mo - 1 && dt.getUTCDate() === d) out.push(ymd(y, mo, d));
  }
  return out;
}

export function nextDeadline(today) {        // today: "YYYY-MM-DD"
  const y = Number(today.slice(0, 4));
  return [ymd(y, 1, 31), ymd(y, 7, 31), ymd(y + 1, 1, 31)].find((d) => d >= today);
}

// ---------- 參考文獻（refs.py） ----------

const YEAR = String.raw`[（(]\s*(?:(?:19|20)\d{2}|n\.d\.)`;
const EN_START = new RegExp(String.raw`^[A-Z][A-Za-z'’\-]+(?:\s[A-Z][A-Za-z'’\-]+)?,\s*[A-Z]\.|^[A-Z][A-Za-z.,&'’\- ]{1,80}` + YEAR);
const ZH_START = new RegExp(String.raw`^[一-鿿][一-鿿、，,．・·\s]{0,80}` + YEAR);
const STOP = /^(?:Abstract|ABSTRACT|Key ?[Ww]ords?)\b|^中華民國.{0,12}－\d+－/;
const ZH_AUTHOR_LINE = /^[一-鿿]{2,4}(?:\s*、\s*[一-鿿]{1,4})+\s*、?$/;
const YEAR_RE = new RegExp(YEAR);

function joinLines(lines) {
  let out = "";
  for (const ln of lines) {
    if (out.endsWith("-") && /^[a-z]/.test(ln)) out = out.slice(0, -1) + ln;
    else if (/[A-Za-z,.;:)]$/.test(out) && /^[A-Za-z(]/.test(ln)) out += " " + ln;
    else out += ln;
  }
  return out.replace(/\s+/g, " ").trim();
}

const isZh = (e) => /^[一-鿿]/.test(e);

function mergeTranslations(entries) {
  const out = [];
  entries.forEach((e, i) => {
    const initials = /^[A-Z]\.\s?(?:[A-Z]\.)?[,\s(]/.test(e);
    const betweenZh = !isZh(e) && out.length && isZh(out[out.length - 1]) && i + 1 < entries.length && isZh(entries[i + 1]);
    if (out.length && (initials || betweenZh)) out[out.length - 1] += " " + e;
    else out.push(e);
  });
  return out;
}

export function splitRefs(raw) {
  const entries = [];
  const lines = splitLines(raw).map((l) => l.trim()).filter(Boolean);
  for (let k = 0; k < lines.length; k++) {
    let ln = lines[k];
    if (STOP.test(ln)) break;
    const orgLine = /^[一-鿿]{4,30}$/.test(ln) && k + 1 < lines.length && new RegExp("^" + YEAR).test(lines[k + 1]);
    const starts = EN_START.test(ln) || ZH_START.test(ln) || ZH_AUTHOR_LINE.test(ln) || orgLine;
    if (starts && (!entries.length || YEAR_RE.test(joinLines(entries[entries.length - 1])))) {
      if (entries.length && ZH_START.test(ln)) {
        const last = entries[entries.length - 1];
        const tail = last[last.length - 1].match(/(?<=[。.])\s*([一-鿿]{1,3})$/);
        if (tail) {
          const name = tail[1];
          last[last.length - 1] = last[last.length - 1].slice(0, last[last.length - 1].length - name.length);
          ln = name + ln;
        }
      }
      entries.push([ln]);
    } else if (entries.length) {
      entries[entries.length - 1].push(ln);
    }
  }
  const joined = entries.map(joinLines).filter((e) => YEAR_RE.test(e) && [...e].length > 25);
  return mergeTranslations(joined);
}

// ---------- 結構與格式 ----------

function citePairs(text) {
  const pairs = new Set();
  for (const [, grp] of text.matchAll(/[（(]([^（）()]*?(?:19|20)\d{2}[a-z]?[^（）()]*)[）)]/g)) {
    for (const part of grp.split(/[；;]/)) {
      const y = part.match(/(?:19|20)\d{2}/);
      if (!y) continue;
      const name = part.trim().split(/[、，,&]|\s+et al|等/)[0].trim();
      if (name && !/^[\d\s]+$/.test(name)) pairs.add(`${name.toLowerCase()}\t${y[0]}`);
    }
  }
  return pairs;
}

function refPairs(refsText) {
  const pairs = new Set();
  for (const r of splitRefs(refsText)) {
    const y = r.match(/(?:19|20)\d{2}/);
    const name = r.split(/[、，,（(]/)[0].trim();
    if (y) pairs.add(`${name.toLowerCase()}\t${y[0]}`);
  }
  return pairs;
}

const sameAuthor = (a, b) => a === b || (/^[一-鿿]/.test(a) && a[0] === b.slice(0, 1));
const sortPairs = (set) => [...set].map((p) => p.split("\t")).sort((x, y) => (x[0] + "\t" + x[1] < y[0] + "\t" + y[1] ? -1 : 1));

// draft: { text, paragraphs, tableText, smallFonts }
export function structureCheck(draft, today, deadline = null) {
  const lines = draft.paragraphs;
  const found = findSections(lines);
  const out = [];

  for (const [name, pat] of Object.entries(SECTION_PATTERNS)) {
    if (name in found) continue;
    const inBody = pat.test(draft.text);
    out.push(finding("結構", false, `找不到「${name}」段落標題` + (inBody ? "（內文有提到，但沒有獨立成段）" : ""), name));
  }
  if (Object.keys(SECTION_PATTERNS).every((n) => n in found)) out.push(finding("結構", true, "九個段落標題都有"));

  const abstract = sectionText(lines, found, "摘要");
  if (abstract) {
    const n = [...noSpace(abstract)].length;
    out.push(finding("摘要字數", n <= RULES.abstract_max_chars, `摘要 ${n} 字（含標點，上限 ${RULES.abstract_max_chars} 字）`, "摘要"));
    const dates = parseDates(abstract);
    if (dates.length < 2) {
      out.push(finding("收案期間", false, "摘要裡找不到收案護理起訖日期（送審規定必須註明年月日）", "摘要"));
    } else {
      deadline = deadline || nextDeadline(today);
      const start = dates.sort()[0];
      const limit = `${Number(deadline.slice(0, 4)) - RULES.care_period_within_years}${deadline.slice(4)}`;
      const ok = start >= limit;
      const msg = `收案起始 ${start}，下次受稿截止 ${deadline}，須在 ${limit} 之後`;
      out.push(finding("收案期間", ok, msg + (ok ? "" : "：已超過兩年，不予通過"), "摘要"));
    }
  }

  const body = bodyWithoutRefs(lines, found);
  const bodyChars = [...noSpace(body)].length;
  const tableChars = [...noSpace(draft.tableText || "")].length;
  const pages = bodyChars ? Math.ceil((bodyChars - tableChars) / RULES.chars_per_page_max) : 0;
  out.push(finding("頁數", pages <= RULES.body_max_pages,
    `內文非表格約 ${bodyChars - tableChars} 字，以每頁 600 字估算約 ${pages} 頁` +
    `（上限 ${RULES.body_max_pages} 頁，不含摘要與參考資料；表格另計，實際以排版為準）`));

  if (draft.smallFonts?.length) {
    out.push(finding("字型大小", false, `${draft.smallFonts.length} 處字型太小（內文至少 14 號、表格至少 12 號）`, null, draft.smallFonts.slice(0, 10)));
  }

  const inst = [...new Set([...draft.text.matchAll(INSTITUTION)].map((m) => m[0]))].sort();
  const thanks = lines.filter((ln) => THANKS.test(ln)).map((ln) => [...ln.trim()].slice(0, 30).join(""));
  if (inst.length || thanks.length) {
    out.push(finding("匿名", false, "疑似出現機構名稱或致謝，請逐一確認（全文不得出現，不符者不予通過）", null,
      inst.slice(0, 10).concat(thanks.slice(0, 5))));
  } else {
    out.push(finding("匿名", true, "沒有偵測到機構名稱或致謝"));
  }

  const refsText = sectionText(lines, found, "參考資料");
  if (refsText) {
    const cited = sortPairs(citePairs(body));
    const listed = sortPairs(refPairs(refsText));
    const missing = cited.filter(([a, y]) => !listed.some(([la, ly]) => y === ly && sameAuthor(a, la))).map(([a, y]) => `${a}（${y}）`);
    const unused = listed.filter(([a, y]) => !cited.some(([ca, cy]) => y === cy && sameAuthor(ca, a))).map(([a, y]) => `${a}（${y}）`);
    out.push(finding("引用一致", !missing.length && !unused.length, `內文引用 ${cited.length} 筆、參考資料 ${listed.length} 筆`, "參考資料",
      missing.map((m) => `內文有引用但參考資料沒列：${m}`).concat(unused.map((u) => `參考資料有列但內文沒引用：${u}`))));
  }
  return out;
}

// ---------- 參考文獻年份 ----------

const RECENT_YEARS = 5;
const RECENT_MIN_SHARE = 0.44;

export function recencyCheck(refsText, year) {
  const years = [];
  let zh = 0, en = 0;
  for (const r of splitRefs(refsText)) {
    const y = r.match(/(?:19|20)\d{2}/);
    if (!y) continue;
    years.push(Number(y[0]));
    if (/^[一-鿿]/.test(r)) zh++; else en++;
  }
  const recent = years.filter((y) => year - y <= RECENT_YEARS).length;
  const detail = [];
  if (years.length && recent / years.length < RECENT_MIN_SHARE) detail.push(`${RECENT_YEARS} 年內文獻不到 44%（已刊登個案中位數約 60%）`);
  if (!zh) detail.push("沒有中文文獻");
  if (!en) detail.push("沒有英文文獻");
  const old = years.filter((y) => year - y > 10).sort((a, b) => a - b);
  if (old.length) detail.push(`超過 10 年的有 ${old.length} 筆（${old.slice(0, 8).join(", ")}），經典文獻可保留，其餘可找新版`);
  const msg = `參考資料 ${years.length} 筆：${RECENT_YEARS} 年內 ${recent}/${years.length}、中文 ${zh}、英文 ${en}`;
  const ok = years.length > 0 && recent / years.length >= RECENT_MIN_SHARE && zh > 0 && en > 0;
  return finding("文獻年份", ok, msg, "文獻查證", detail);
}

// ---------- 同主題常被引用的文獻（refs.py 的 ref_keys／popular_refs） ----------

const DOI = /10\.\d{4,9}\/[A-Za-z0-9._()\-:;/]+?(?=\.?(?:[A-Z][a-z]|[^A-Za-z0-9._()\-:;/]|$))/;

export function refKeys(text) {
  const year = text.match(/(?:19|20)\d{2}/);
  const y = year ? year[0] : null;
  const keys = [];
  const author = text.split(/[,，、（(]/)[0].replace(/\s+/g, "").toLowerCase();
  const m = new RegExp(YEAR + String.raw`[^)）]*[)）]\s*[.．‧・·•]?`).exec(text);
  if (m) {
    const after = text.slice(m.index + m[0].length);
    let title = after.trim().split(/[．‧・·•。]|\.\s/)[0];
    title = [...title.toLowerCase().replace(/[^\p{L}\p{N}_一-鿿]/gu, "")].slice(0, 24).join("");
    const n = [...title].length;
    const ys = y ?? "None";      // 和 Python 版的鍵一致
    if (n >= 8) keys.push(`${ys}|${title}`);
    else if (n >= 4) keys.push(`${author}|${ys}|${title}`);
  }
  const d = DOI.exec(text.replace(/\s+/g, ""));
  if (d && !keys.length) keys.push("doi:" + d[0].replace(/\.+$/, "").toLowerCase());
  return [keys.length ? keys : [`raw:${[...text].slice(0, 40).join("")}`], y];
}

function trimRef(text) {
  const m = DOI.exec(text);
  return m ? text.slice(0, m.index + m[0].length) : [...text].slice(0, 300).join("");
}

// docs: [{id, refs}]，回傳 [{text, year, citedBy: [id...]}]，至少 2 篇共同引用
export function popularRefs(docs, top = 10) {
  const citedBy = new Map(), sample = new Map();
  for (const { id, refs } of docs) {
    for (const t of splitRefs(refs || "")) {
      const [keys, year] = refKeys(t);
      const g = keys[0];
      if (!citedBy.has(g)) citedBy.set(g, new Set());
      citedBy.get(g).add(id);
      const r = { text: trimRef(t), year };
      if (!sample.has(g) || (isZh(r.text) && !isZh(sample.get(g).text))) sample.set(g, r);
    }
  }
  const ranked = [...citedBy.keys()].sort((a, b) =>
    citedBy.get(b).size - citedBy.get(a).size || Number(sample.get(b).year || 0) - Number(sample.get(a).year || 0));
  return ranked.slice(0, top).filter((g) => citedBy.get(g).size >= 2)
    .map((g) => ({ ...sample.get(g), citedBy: [...citedBy.get(g)].sort((a, b) => a - b) }));
}
