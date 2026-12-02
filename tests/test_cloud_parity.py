"""雲端版（cloud/src/checks.js）的送審檢查要和 Python 版結果一樣（第 10 章）。需要安裝 Node.js。"""

import json
import shutil
import subprocess
from datetime import date
from pathlib import Path

import pytest

from nursing_rag.checks import find_sections, load_draft, recency_check, section_text, structure_check, windows, body_without_refs
from nursing_rag.refs import split_refs

ROOT = Path(__file__).parent.parent
DRAFTS = sorted((ROOT / "examples/drafts").glob("*.txt"))
RUNNER = """
import fs from "node:fs";
const C = await import(process.argv[2]);
const out = {};
for (const f of process.argv.slice(3)) {
  const text = C.fixCompat(fs.readFileSync(f, "utf8"));
  const draft = { text, paragraphs: C.splitLines(text), tableText: "", smallFonts: [] };
  const found = C.findSections(draft.paragraphs);
  const refs = C.sectionText(draft.paragraphs, found, "參考資料");
  out[f] = { structure: C.structureCheck(draft, "2026-12-02"), recency: refs ? C.recencyCheck(refs, 2026) : null,
             refs: C.splitRefs(refs), windows: C.windows(C.bodyWithoutRefs(draft.paragraphs, found)) };
}
console.log(JSON.stringify(out));
"""


def as_dict(f):
    return {"check": f.check, "ok": f.ok, "message": f.message, "section": f.section, "detail": f.detail}


@pytest.mark.skipif(not shutil.which("node"), reason="沒有安裝 Node.js")
def test_checks_match_python(tmp_path):
    runner = tmp_path / "run.mjs"
    runner.write_text(RUNNER)
    js = json.loads(subprocess.run(["node", str(runner), str(ROOT / "cloud/src/checks.js"), *map(str, DRAFTS)],
                                   capture_output=True, text=True, check=True).stdout)
    for path in DRAFTS:
        draft = load_draft(path)
        found = find_sections(draft.paragraphs)
        refs = section_text(draft.paragraphs, found, "參考資料")
        got = js[str(path)]
        assert got["structure"] == [as_dict(f) for f in structure_check(draft, date(2026, 12, 2))], path.name
        assert got["recency"] == (as_dict(recency_check(refs, 2026)) if refs else None), path.name
        assert got["refs"] == split_refs(refs), path.name
        assert got["windows"] == windows(body_without_refs(draft.paragraphs, found)), path.name
