// 在瀏覽器裡讀 Word（.docx）：.docx 其實是 zip，裡面的 word/document.xml 是內文。
// 抽出段落、表格文字，以及小於規定的字型（內文 14 號、表格 12 號），和 Python 版 load_draft 一樣。
const W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main";

async function unzipEntries(buf, wanted) {
  const view = new DataView(buf);
  let eocd = -1;
  for (let i = buf.byteLength - 22; i >= Math.max(0, buf.byteLength - 65557); i--) {
    if (view.getUint32(i, true) === 0x06054b50) { eocd = i; break; }
  }
  if (eocd < 0) throw new Error("這不是有效的 .docx 檔");
  const count = view.getUint16(eocd + 10, true);
  let p = view.getUint32(eocd + 16, true);
  const out = {};
  const dec = new TextDecoder();
  for (let n = 0; n < count; n++) {
    const method = view.getUint16(p + 10, true);
    const size = view.getUint32(p + 20, true);
    const nameLen = view.getUint16(p + 28, true), extraLen = view.getUint16(p + 30, true), commentLen = view.getUint16(p + 32, true);
    const local = view.getUint32(p + 42, true);
    const name = dec.decode(new Uint8Array(buf, p + 46, nameLen));
    if (wanted.includes(name)) {
      const start = local + 30 + view.getUint16(local + 26, true) + view.getUint16(local + 28, true);
      const data = new Uint8Array(buf, start, size);
      if (method === 0) out[name] = dec.decode(data);
      else if (method === 8) out[name] = await new Response(new Blob([data]).stream().pipeThrough(new DecompressionStream("deflate-raw"))).text();
      else throw new Error("這個 .docx 用了不支援的壓縮方式");
    }
    p += 46 + nameLen + extraLen + commentLen;
  }
  return out;
}

const kids = (el, tag) => [...el.children].filter((c) => c.namespaceURI === W && c.localName === tag);
const kid = (el, tag) => kids(el, tag)[0];
const attr = (el, name) => el?.getAttributeNS(W, name) ?? null;

function runText(r) {
  let t = "";
  for (const c of r.children) {
    if (c.localName === "t") t += c.textContent;
    else if (c.localName === "tab") t += "\t";
    else if (c.localName === "br" || c.localName === "cr") t += "\n";
  }
  return t;
}

function paraRuns(p) {
  // 段落裡的文字片段，包含超連結、追蹤修訂插入的文字
  return [...p.getElementsByTagNameNS(W, "r")].filter((r) => r.closest("del") === null);
}

window.readDocx = async function (file) {
  const files = await unzipEntries(await file.arrayBuffer(), ["word/document.xml", "word/styles.xml"]);
  if (!files["word/document.xml"]) throw new Error("讀不到 Word 內文（word/document.xml）");
  const parser = new DOMParser();
  const doc = parser.parseFromString(files["word/document.xml"], "application/xml");
  const styles = files["word/styles.xml"] ? parser.parseFromString(files["word/styles.xml"], "application/xml") : null;

  // 樣式本身設定的字型大小（python-docx 的 p.style.font.size 只看樣式自己那層）
  const styleSize = {};
  let defaultStyle = null;
  if (styles) {
    for (const st of styles.getElementsByTagNameNS(W, "style")) {
      if (attr(st, "type") !== "paragraph") continue;
      const id = attr(st, "styleId");
      const sz = st.getElementsByTagNameNS(W, "rPr")[0]?.getElementsByTagNameNS(W, "sz")[0];
      styleSize[id] = sz ? Number(attr(sz, "val")) / 2 : null;
      if (attr(st, "default") === "1") defaultStyle = id;
    }
  }
  const pSize = (p) => {
    const ps = kid(p, "pPr") && kid(kid(p, "pPr"), "pStyle");
    return styleSize[ps ? attr(ps, "val") : defaultStyle] ?? null;
  };
  const rSize = (r) => {
    const sz = kid(r, "rPr") && kid(kid(r, "rPr"), "sz");
    return sz ? Number(attr(sz, "val")) / 2 : null;
  };

  const body = doc.getElementsByTagNameNS(W, "body")[0];
  const paragraphs = [], cells = [], smallFonts = [];
  const scan = (p, min, prefix) => {
    for (const r of paraRuns(p)) {
      const size = rSize(r) ?? pSize(p);
      const t = runText(r).trim();
      if (size && size < min && t) smallFonts.push(`${prefix}${size} 號：${[...t].slice(0, 20).join("")}`);
    }
  };
  for (const p of kids(body, "p")) {
    paragraphs.push(paraRuns(p).map(runText).join(""));
    scan(p, 14, "");
  }
  for (const tbl of kids(body, "tbl")) {
    for (const tc of tbl.getElementsByTagNameNS(W, "tc")) {
      const ps = kids(tc, "p");
      cells.push(ps.map((p) => paraRuns(p).map(runText).join("")).join("\n"));
      for (const p of ps) scan(p, 12, "表格內 ");
    }
  }
  const tableText = cells.join("\n");
  return { text: paragraphs.join("\n") + "\n" + tableText, paragraphs, tableText, smallFonts };
};
