const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

// ---------- 深淺色：兩段式切換（跟系統、或跟系統相反），見 style.css ----------
const meta = document.querySelector('meta[name="color-scheme"]');
const systemDark = matchMedia("(prefers-color-scheme: dark)");
function applyScheme(stored) { meta.content = stored ?? "light dark"; }
$(".theme-toggle").addEventListener("click", () => {
  const shown = meta.content === "light dark" ? (systemDark.matches ? "dark" : "light") : meta.content;
  const target = shown === "dark" ? "light" : "dark";
  const system = systemDark.matches ? "dark" : "light";
  try {
    if (target === system) localStorage.removeItem("color-scheme");
    else localStorage.setItem("color-scheme", target);
  } catch {}
  applyScheme(target === system ? null : target);
});
addEventListener("storage", (e) => { if (e.key === "color-scheme") applyScheme(e.newValue); });

// ---------- 分頁 ----------
const titles = { search: "搜尋個案", writing: "寫法建議", check: "送審檢查" };
function route() {
  const page = titles[location.hash.slice(1)] ? location.hash.slice(1) : "search";
  document.querySelectorAll("section[data-page]").forEach((s) => (s.hidden = s.dataset.page !== page));
  document.querySelectorAll(".nav a").forEach((a) =>
    a.dataset.page === page ? a.setAttribute("aria-current", "page") : a.removeAttribute("aria-current"));
  $("#page-title").textContent = titles[page];
  document.title = `${titles[page]}｜個案寫作助手`;
}
addEventListener("hashchange", route);
route();

async function api(path, body) {
  const r = await fetch(path, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
  if (r.status === 401) { location.href = "/login"; throw new Error("請重新登入"); }
  const data = await r.json();
  if (!r.ok) throw new Error(data.error || `錯誤 ${r.status}`);
  return data;
}

$("#logout").addEventListener("click", async () => { await api("/api/logout", {}); location.href = "/login"; });

// ---------- 搜尋 ----------
$("#search-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const out = $("#search-out"), btn = $("#search-btn");
  btn.disabled = true;
  out.innerHTML = `<div class="loading">搜尋中</div>`;
  const t0 = performance.now();
  try {
    const d = await api("/api/search", { q: $("#q").value, top: 10, rewrite: $("#opt-rewrite").checked, rerank: $("#opt-rerank").checked });
    const secs = ((performance.now() - t0) / 1000).toFixed(1);
    out.innerHTML =
      (d.rewritten ? `<div class="rewrite-note">改寫為：<b>${esc(d.rewritten)}</b></div>` : "") +
      `<div class="result-meta"><span>前 ${d.hits.length} 篇</span><span>${secs} 秒</span></div>` +
      (d.hits.length ? `<ol class="results">${d.hits.map((h, i) => `
        <li class="result">
          <span class="rank">${i + 1}</span>
          <h2>${h.url ? `<a href="${esc(h.url)}" target="_blank" rel="noopener">${esc(h.title)}</a>` : esc(h.title)}</h2>
          <div class="meta">${h.type === "ebn" ? `<span class="tag">實證文章</span>` : ""}<span>${esc(h.journal)}</span><span>${esc(h.year ?? "")}</span>${h.section ? `<span>出自「${esc(h.section)}」</span>` : ""}</div>
          <p class="snippet">${esc(h.snippet)}</p>
          <button class="more" type="button">展開段落</button>
        </li>`).join("")}</ol>` : `<div class="empty">找不到相關個案</div>`);
  } catch (err) {
    out.innerHTML = `<div class="error">${esc(err.message)}</div>`;
  } finally {
    btn.disabled = false;
  }
});
$("#search-out").addEventListener("click", (e) => {
  if (!e.target.matches(".more")) return;
  const li = e.target.closest(".result");
  e.target.textContent = li.classList.toggle("open") ? "收起" : "展開段落";
});

// ---------- 寫法建議 ----------
$("#writing-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const out = $("#writing-out"), btn = $("#writing-btn");
  btn.disabled = true;
  out.innerHTML = `<div class="loading">讀相似個案、歸納中，約 1 分鐘</div>`;
  try {
    const d = await api("/api/writing", { topic: $("#topic").value });
    const caseLink = (n) => `<a href="#case-${n}" class="case-ref">#${n}</a>`;
    out.innerHTML =
      (d.rewritten ? `<div class="rewrite-note">用這句搜尋相似個案：<b>${esc(d.rewritten)}</b></div>` : "") +
      Object.entries(d.points).map(([cat, pts]) => `
        <section class="panel"><h2 class="panel-title">${esc(cat)}</h2><ul class="points">
          ${pts.map((p) => `<li class="${p.verified ? "" : "unverified"}">
            <span>${esc(p.text)}</span>
            <span class="point-meta">${p.cases.map(caseLink).join(" ")}${p.verified ? "" : `<span class="status-warn">引述對不上原文，未驗證</span>`}</span>
          </li>`).join("")}
        </ul></section>`).join("") +
      `<section class="panel"><h2 class="panel-title">參考的個案</h2><ol class="ref-list">
        ${d.cases.map((c) => `<li id="case-${c.n}"><span class="rank">#${c.n}</span>${c.url ? `<a href="${esc(c.url)}" target="_blank" rel="noopener">${esc(c.title)}</a>` : esc(c.title)}<span class="hint">　${esc(c.journal)} ${esc(c.year ?? "")}</span></li>`).join("")}
      </ol></section>` +
      `<section class="panel"><h2 class="panel-title">相似的 ${d.refPool.length} 篇最常共同引用的文獻</h2>
        ${d.refs.length ? `<ol class="ref-list">${d.refs.map((r) => `<li><span class="tag">${r.citedBy.length} 篇</span><span>${esc(r.text)}</span></li>`).join("")}</ol>`
          : `<p class="hint">沒有被 2 篇以上共同引用的文獻</p>`}
      </section>` +
      `<p class="hint footnote">這些是已刊登個案的共同寫法，請寫出你的個案自己的獨特性；學會禁止仿照他人護理過程。</p>`;
  } catch (err) {
    out.innerHTML = `<div class="error">${esc(err.message)}</div>`;
  } finally {
    btn.disabled = false;
  }
});

// ---------- 送審檢查 ----------
let draftFile = null;
const dz = $("#dropzone");
$("#draft-file").addEventListener("change", (e) => setFile(e.target.files[0]));
dz.addEventListener("dragover", (e) => { e.preventDefault(); dz.classList.add("over"); });
dz.addEventListener("dragleave", () => dz.classList.remove("over"));
dz.addEventListener("drop", (e) => { e.preventDefault(); dz.classList.remove("over"); setFile(e.dataTransfer.files[0]); });
function setFile(f) {
  if (!f) return;
  if (!/\.(docx|txt)$/i.test(f.name)) { $("#file-name").textContent = "只支援 .docx 或 .txt"; draftFile = null; return; }
  draftFile = f;
  $("#file-name").textContent = f.name;
}

async function readDraftInput() {
  if (draftFile) {
    if (/\.docx$/i.test(draftFile.name)) return readDocx(draftFile);
    const text = await draftFile.text();
    return { text, paragraphs: null };
  }
  const text = $("#draft-text").value;
  if (!text.trim()) throw new Error("請先選擇草稿檔，或貼上全文");
  return { text, paragraphs: null };
}

const mark = (ok) => ok ? `<span class="status-ok" aria-label="通過">✓</span>` : `<span class="status-bad" aria-label="要注意">✗</span>`;

$("#check-btn").addEventListener("click", async () => {
  const out = $("#check-out"), btn = $("#check-btn");
  btn.disabled = true;
  out.innerHTML = `<div class="loading">檢查中</div>`;
  try {
    const d = await api("/api/check", await readDraftInput());
    const bad = d.findings.filter((f) => !f.ok).length;
    out.innerHTML = `<div class="result-meta"><span>${d.findings.length} 項檢查，${bad} 項要注意</span></div>
      <ul class="findings">${d.findings.map((f) => `
        <li class="${f.ok ? "ok" : "bad"}">
          ${mark(f.ok)}
          <div><div><b>${esc(f.check)}</b>　${esc(f.message)}${f.section && d.points[f.section] ? `<span class="hint">（評分表「${esc(f.section)}」${d.points[f.section]} 分）</span>` : ""}</div>
          ${f.detail.length ? `<details><summary>${f.detail.length} 筆細節</summary><ul>${f.detail.map((x) => `<li>${esc(x)}</li>`).join("")}</ul></details>` : ""}</div>
        </li>`).join("")}</ul>
      <p class="hint footnote">這是送審前的自我檢查，不代表審查結果；通過與否由委員依整篇是否凸顯護理過程判斷。</p>`;
  } catch (err) {
    out.innerHTML = `<div class="error">${esc(err.message)}</div>`;
  } finally {
    btn.disabled = false;
  }
});

$("#review-btn").addEventListener("click", async () => {
  const out = $("#review-out"), btn = $("#review-btn");
  btn.disabled = true;
  out.innerHTML = `<div class="loading">模型逐項閱讀中，約 1～2 分鐘</div>`;
  try {
    const d = await api("/api/review", await readDraftInput());
    const sym = { "有寫到": ["✓", "status-ok"], "部分": ["△", "status-warn"], "沒寫到": ["✗", "status-bad"] };
    const groups = Map.groupBy ? Map.groupBy(d.items, (x) => x.section) : d.items.reduce((m, x) => m.set(x.section, [...(m.get(x.section) || []), x]), new Map());
    out.innerHTML = `<h2 class="section-heading">逐段評語</h2>` + [...groups].map(([sec, items]) => `
      <section class="panel"><h3 class="panel-title">${esc(sec)}</h3><ul class="review">
        ${items.map((r) => { const [s, cls] = sym[r.status] || ["?", ""]; return `<li>
          <span class="${cls}">${s}</span>
          <div><div>${esc(r.item)}<span class="hint">（${r.points} 分）</span></div>
          ${r.comment ? `<p class="comment">${esc(r.comment)}</p>` : ""}
          ${r.problem ? `<p class="status-warn">${esc(r.problem)}</p>` : ""}</div></li>`; }).join("")}
      </ul></section>`).join("") +
      `<p class="hint footnote">只指出缺什麼，不代寫、不打分數、不預測審查結果。</p>`;
  } catch (err) {
    out.innerHTML = `<div class="error">${esc(err.message)}</div>`;
  } finally {
    btn.disabled = false;
  }
});
