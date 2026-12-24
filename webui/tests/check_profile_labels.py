"""Per-discipline keep-label and term-fix settings: parser, API, isolation, UI contract.

Uses an isolated temporary data directory; no live preferences or translations.
"""
import json
import os
from pathlib import Path
import sys
import tempfile

WEB = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(WEB), str(WEB / "web_lib"), str(WEB / "word_lib")]
TMP = tempfile.TemporaryDirectory()
os.environ["PADDLE_WORKBENCH_DATA"] = TMP.name
os.environ["PAPERMT_LLAMA_DIR"] = str(Path(TMP.name) / "llama")

import app
import disciplines as ds
import glossary as gl
import library as lib
import settings_store as prefs
import task_stats
import translate_client as tc
import translations as tr
from fastapi.testclient import TestClient

assert lib.DATA == Path(TMP.name).resolve() == prefs.DATA
lib.init()
tr.init()
task_stats.init()

# 1. Safe literal parsers. No user-supplied regex or Markdown/code injection.
for key, profile in ds.PROFILES.items():
    labels = ds.parse_keep_labels(profile.keep_labels)
    fixes = ds.parse_term_fixes(profile.term_fixes)
    assert isinstance(labels, tuple) and isinstance(fixes, tuple)
    assert len(labels) == len(set(x.casefold() for x in labels))
assert len(ds.parse_keep_labels(ds.PROFILES["electrical"].keep_labels)) == 8
assert len(ds.parse_term_fixes(ds.PROFILES["electrical"].term_fixes)) >= 15
assert tc._keep_metadata_or_name_line("IEEE 123-bus", ds.parse_keep_labels(ds.PROFILES["electrical"].keep_labels))
assert not tc._keep_metadata_or_name_line("IEEE 123-bus", ds.parse_keep_labels(ds.PROFILES["computer"].keep_labels))
assert not tc._keep_metadata_or_name_line("II. MODELING OF THREE-TERMINAL SOP WITH EVA",
                                          ds.parse_keep_labels(ds.PROFILES["electrical"].keep_labels))
for bad in ("IEEE 123-bus\nIEEE 123-bus", "Bad.*Label", "<script>", "", "x" * 121):
    if bad == "":
        assert ds.parse_keep_labels(bad) == ()
        continue
    try:
        ds.parse_keep_labels(bad)
    except ValueError:
        pass
    else:
        raise AssertionError(("invalid keep_labels accepted", bad))
for bad in ("only | two", "droop | 下垂 | 下垂", "droop | droop | 下垂\ndroop | droop | 下垂",
            r"droop | \d+ | 下垂", "droop | droop | " + "长" * 121):
    try:
        ds.parse_term_fixes(bad)
    except ValueError:
        pass
    else:
        raise AssertionError(("invalid term_fixes accepted", bad))
assert ds.parse_term_fixes("   \n\n") == ()

elec = ds.parse_term_fixes(ds.PROFILES["electrical"].term_fixes)
assert ds.apply_term_fixes("droop gain", "不同 droop 增益", elec) == "不同下垂增益"
assert ds.apply_term_fixes("10 kV SiC MOSFET", "采用10 kV硅 carbide MOSFET", elec) == "采用10 kV碳化硅 MOSFET"
assert ds.apply_term_fixes("**B. FACTS**", "**B. FACTS**", elec) == "**B. 柔性交流输电系统（FACTS）**"
assert ds.apply_term_fixes("some unrelated text", "不同 droop 增益", elec) == "不同 droop 增益"
assert ds.apply_term_fixes("", "不同 droop 增益", elec, require_source=False) == "不同下垂增益"
# No electrical hardcoding leaks into another discipline with empty/custom rules.
comp = ds.parse_term_fixes(ds.PROFILES["computer"].term_fixes)
assert ds.apply_term_fixes("droop gain", "不同 droop 增益", comp) == "不同 droop 增益"
assert gl.refine_translation("droop gain", "不同 droop 增益", [], electrical=False, term_fixes=comp) == "不同 droop 增益"
assert gl.refine_translation("droop gain", "不同 droop 增益", [], electrical=False, term_fixes=elec) == "不同下垂增益"
assert gl.finish_translation_terms("文本中的 droop 保持", elec) == "文本中的 droop 保持"
print("PASS literal label/term-fix parsers, safe validation and electrical-default corrections")

# 2. Live API contract on isolated settings.
client = TestClient(app.app, base_url="http://127.0.0.1:8918", headers={"X-Workbench": "1"})

def get():
    return client.get("/api/settings").raise_for_status().json()

prior = get()
for key, p in ds.PROFILES.items():
    view = prior["profiles"][key]
    assert view["default_keep_labels"] == p.keep_labels and view["keep_labels"] == p.keep_labels
    assert view["default_term_fixes"] == p.term_fixes and view["term_fixes"] == p.term_fixes
assert prior["discipline"] == "electrical"
assert "IEEE 123-bus" in prior["profiles"]["electrical"]["keep_labels"]
assert "ResNet-50" in prior["profiles"]["computer"]["keep_labels"]
assert prior["profiles"]["mechanical"]["keep_labels"] == "Ti-6Al-4V\nAlSi10Mg\n304 stainless steel"
assert "S&amp;P" not in prior["profiles"]["economics"]["keep_labels"] and "S&P 500" in prior["profiles"]["economics"]["keep_labels"]

electrical_labels = "IEEE 123-bus\nMyBus-99"
electrical_fixes = "droop | droop | 下垂\nflux | flux | 磁通"
computer_labels = "ResNet-50\nCustomNet-42"
computer_fixes = "tensor | tensor | 张量"
edits = {
    "electrical": {**prior["profiles"]["electrical"], "prompt": prior["profiles"]["electrical"]["prompt"],
                   "rules": prior["profiles"]["electrical"]["rules"], "enabled": True,
                   "keep_labels": electrical_labels, "term_fixes": electrical_fixes},
    "computer": {**prior["profiles"]["computer"], "prompt": prior["profiles"]["computer"]["prompt"],
                 "rules": prior["profiles"]["computer"]["rules"], "enabled": True,
                 "keep_labels": computer_labels, "term_fixes": computer_fixes},
}
edited_response = client.put("/api/settings", json={**prior, "profile_edits": edits})
assert edited_response.is_success, edited_response.text
edited = edited_response.json()
assert edited["profiles"]["electrical"]["keep_labels"] == electrical_labels
assert edited["profiles"]["electrical"]["term_fixes"] == electrical_fixes
assert edited["profiles"]["computer"]["keep_labels"] == computer_labels
assert edited["profiles"]["computer"]["term_fixes"] == computer_fixes
# Untouched discipline remains default; persisted JSON actually owns overrides.
assert edited["profiles"]["mechanical"]["keep_labels"] == ds.PROFILES["mechanical"].keep_labels
on_disk = json.loads(prefs.FILE.read_text("utf-8"))
assert on_disk["profiles"]["electrical"]["keep_labels"] == electrical_labels
assert on_disk["profiles"]["computer"]["term_fixes"] == computer_fixes

frozen = tc.TranslationSession()
assert frozen.discipline == "electrical"
assert "MyBus-99" in frozen.keep_labels and "CustomNet-42" not in frozen.keep_labels
assert gl.refine_translation("flux density", "磁 flux 密度", [], electrical=False,
                             term_fixes=frozen.term_fixes) == "磁磁通密度"
assert gl.refine_translation("tensor field", "tensor场", [], electrical=False,
                             term_fixes=frozen.term_fixes) == "tensor场"
assert tc._keep_metadata_or_name_line("MyBus-99", frozen.keep_labels)
assert not tc._keep_metadata_or_name_line("CustomNet-42", frozen.keep_labels)

switched = client.put("/api/settings/quick", json={
    "revision": edited["revision"], "discipline": "computer"}).raise_for_status().json()
computer_session = tc.TranslationSession()
assert computer_session.discipline == "computer"
assert "CustomNet-42" in computer_session.keep_labels and "MyBus-99" not in computer_session.keep_labels
assert gl.refine_translation("tensor field", "tensor场", [], electrical=False,
                             term_fixes=computer_session.term_fixes) == "张量场"
assert gl.refine_translation("flux density", "磁 flux 密度", [], electrical=False,
                             term_fixes=computer_session.term_fixes) == "磁 flux 密度"
# Existing job snapshot stays frozen after another discipline is selected.
assert gl.refine_translation("flux density", "磁 flux 密度", [], electrical=False,
                             term_fixes=frozen.term_fixes) == "磁磁通密度"

# 3. Invalid updates roll back atomically and leave settings byte-equivalent.
before_bad = get()
for bad_edit in (
    {"keep_labels": "Bad.*Label"},
    {"term_fixes": r"droop | \d+ | 下垂"},
    {"term_fixes": "droop | 下垂 | 下垂"},
):
    bad = {"electrical": {**before_bad["profiles"]["electrical"],
                          "prompt": before_bad["profiles"]["electrical"]["prompt"],
                          "rules": before_bad["profiles"]["electrical"]["rules"],
                          "enabled": True, **bad_edit}}
    response = client.put("/api/settings", json={**before_bad, "profile_edits": bad})
    assert not response.is_success, (bad_edit, response.text)
assert get() == before_bad

# 4. Explicit empty override is a real clear; restoring defaults works and can be persisted.
def save_electrical(labels, fixes):
    current = get()
    edit = {**current["profiles"]["electrical"],
            "prompt": current["profiles"]["electrical"]["prompt"],
            "rules": current["profiles"]["electrical"]["rules"], "enabled": True,
            "keep_labels": labels, "term_fixes": fixes}
    return client.put("/api/settings", json={**current, "profile_edits": {"electrical": edit}}).raise_for_status().json()

cleared = save_electrical("", "")
assert cleared["profiles"]["electrical"]["keep_labels"] == "" and cleared["profiles"]["electrical"]["term_fixes"] == ""
selected = client.put("/api/settings/quick", json={"revision": cleared["revision"], "discipline": "electrical"}).raise_for_status().json()
cleared_session = tc.TranslationSession()
assert cleared_session.keep_labels == () and cleared_session.term_fixes == ()
assert gl.refine_translation("droop gain", "不同 droop 增益", [], electrical=False,
                             term_fixes=cleared_session.term_fixes) == "不同 droop 增益"
restored = save_electrical(ds.PROFILES["electrical"].keep_labels, ds.PROFILES["electrical"].term_fixes)
assert restored["profiles"]["electrical"]["keep_labels"] == ds.PROFILES["electrical"].keep_labels
assert restored["profiles"]["electrical"]["term_fixes"] == ds.PROFILES["electrical"].term_fixes
restored_session = tc.TranslationSession()
assert gl.refine_translation("droop gain", "不同 droop 增益", [], electrical=False,
                             term_fixes=restored_session.term_fixes) == "不同下垂增益"
# Old-style API clients omit new optional fields: existing overrides are preserved.
legacy_edit = {"electrical": {"prompt": restored["profiles"]["electrical"]["prompt"],
                             "rules": restored["profiles"]["electrical"]["rules"], "enabled": True}}
legacy_saved = client.put("/api/settings", json={**restored, "profile_edits": legacy_edit}).raise_for_status().json()
assert legacy_saved["profiles"]["electrical"]["keep_labels"] == ds.PROFILES["electrical"].keep_labels
assert legacy_saved["profiles"]["electrical"]["term_fixes"] == ds.PROFILES["electrical"].term_fixes
print("PASS API save/rollback/clear/reset, legacy payload compatibility, persistence and per-discipline isolation")

# 5. UI contract: editable panels exist, drafts include new fields in save, reset uses defaults.
html = (WEB / "static" / "index.html").read_text("utf-8")
js = (WEB / "static" / "papermt.js").read_text("utf-8")
for marker in ('id="editLabels"', 'id="editTerms"', 'id="labelsPanel"', 'id="termsPanel"',
               'id="labelText"', 'id="termText"', '保留原文标签', '术语补全'):
    assert marker in html, marker
assert "{prompt,rules,enabled,keep_labels,term_fixes}" in js
assert "$('labelText').value=draft.keep_labels" in js
assert "$('termText').value=draft.term_fixes" in js
assert "profileDrafts[$('prefSubject').value]" in js and "keep_labels=$('labelText').value" in js
assert "draft().keep_labels=profile.default_keep_labels" in js
assert "draft().term_fixes=profile.default_term_fixes" in js
assert "editPanel('labels')" in js and "editPanel('terms')" in js
print("PASS settings UI exposes editable keep-label and term-fix panels with reset/save wiring")

client.close()
TMP.cleanup()
