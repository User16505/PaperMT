"""Regression checks for the core API, bibliography and export audit fixes.

No model or real user data is used: all state lives in a temporary directory.
"""
from pathlib import Path
import os
import sys
import tempfile
from types import SimpleNamespace
from unittest.mock import patch

WEB = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(WEB), str(WEB / "web_lib"), str(WEB / "word_lib")]
TMP = tempfile.TemporaryDirectory()
os.environ["PADDLE_WORKBENCH_DATA"] = TMP.name
os.environ["PAPERMT_LLAMA_DIR"] = str(Path(TMP.name) / "llama")

import app
import engine
import library as lib
import paper_sections as ps
import settings_store as prefs
import translation_api
import translations as tr


tmp = Path(TMP.name).resolve()
assert lib.DATA == tmp and prefs.DATA == tmp
assert engine.LOG == tmp / "logs" / "engine.log", engine.LOG
lib.init()
tr.init()

# ---------------------------------------------------------------------------
# 1) A valid engine-path change must be saved (the old loop shadowed `key`).
# ---------------------------------------------------------------------------
eng = tmp / "engine"
eng.mkdir()
exe = eng / "llama-server.exe"
exe.write_bytes(b"MZ")
model = eng / "model.gguf"
model.write_bytes(b"GGUF")

def current_body():
    view = app.preference_view(prefs.get())
    return view, app.Preferences(
        theme=view["theme"], prompt=view["prompt"],
        skip_references=view["skip_references"],
        formula_image_fallback=view["formula_image_fallback"],
        paths=dict(view["paths"]), revision=view["revision"],
        discipline=view["discipline"], profile_edits=None)

view, body = current_body()
body.paths["ocr_server"] = str(exe)
with patch.object(app.work, "_stop_engine") as stopped:
    saved = app.change_preferences(body)
assert saved["paths"]["ocr_server"] == str(exe), saved["paths"]
assert saved["discipline"] == view["discipline"]
assert prefs.get()["ocr_server"] == str(exe) and prefs.get()["revision"] == view["revision"] + 1
assert stopped.called

# Translation-engine changes hold the /v1 slot and actually reconfigure.
view, body = current_body()
body.paths["translation_server"] = str(exe)
reconfigured = []
def fake_reconfigure(values):
    assert translation_api._slot.locked(), "reconfigure must keep /v1 closed"
    reconfigured.append(dict(values))

with patch.object(app.translator, "_owned", return_value=True), \
     patch.object(app.translator, "reconfigure", side_effect=fake_reconfigure), \
     patch.object(app.work, "_stop_engine") as stopped:
    saved = app.change_preferences(body)
assert reconfigured and reconfigured[0]["translation_server"] == str(exe)
assert saved["paths"]["translation_server"] == str(exe)
assert not translation_api._slot.locked()
assert not stopped.called

# An independent service that is still loading must not be silently replaced.
view, body = current_body()
body.paths["translation_model"] = str(model)
with patch.object(app.translator, "_owned", return_value=False), \
     patch.object(app.translator, "info", return_value={"mode": "starting"}), \
     patch.object(app.translator, "reconfigure") as reconfigured_guard:
    try:
        app.change_preferences(body)
        raise AssertionError("starting external translator must be refused")
    except lib.Problem as exc:
        assert exc.code == 409 and "独立运行" in str(exc), str(exc)
assert not reconfigured_guard.called
assert not translation_api._slot.locked()
print("PASS settings: valid engine paths save, translation reconfig guarded and atomic")

# Markdown preferences are independent of model selection and old clients.
view, body = current_body()
assert view["auto_save"] is True
body.auto_save = False
with patch.object(app.work, "_stop_engine") as stopped, patch.object(app.translator, "reconfigure") as reconfigured:
    saved = app.change_preferences(body)
    assert saved["auto_save"] is False and prefs.get()["auto_save"] is False
    quick = app.quick_preferences(app.QuickPreferences(theme="dark", revision=saved["revision"]))
    assert quick["auto_save"] is False
    _, legacy = current_body()
    assert legacy.auto_save is None and app.change_preferences(legacy)["auto_save"] is False
    _, body = current_body()
    body.auto_save = True
    assert app.change_preferences(body)["auto_save"] is True
    assert not stopped.called and not reconfigured.called
print("PASS Markdown autosave defaults, persistence and legacy settings")

# ---------------------------------------------------------------------------
# 2) Common sections after References must be translated again.
# ---------------------------------------------------------------------------
headings = [
    "## Declaration of competing interest",
    "## CRediT authorship contribution statement",
    "## Acknowledgments and funding",
    "## Conflict of interests",
    "## Competing interests",
    "## Data availability statement",
    "## Author contributions",
    "## Funding",
    "## Ethics statement",
    "## Appendix A",
    "## Acknowledgments",
]
for heading in headings:
    assert ps._section(heading + "\n") is False, heading
for merged in (
        "Acknowledgements: We thank the reviewers for their careful comments.",
        "Funding: This work was supported by the National Science Foundation.",
        "CRediT authorship contribution statement: Alice wrote the paper.",
        "Declaration of competing interest: None declared.",
        "Conflict of interests: The authors declare no conflict of interest."):
    assert ps._section(merged) is False, merged
for sentence in (
        "Funding agencies play an important role in this field.",
        "The authors declare no competing interests in this work.",
        "Author contributions are summarized in the appendix."):
    assert ps._section(sentence) is None, sentence

markdown = (
    "## References\n[1] A. B. Paper.\n\n"
    "## Declaration of competing interest\nNone declared here.\n\n"
    "## CRediT authorship contribution statement\nAlice: wrote the paper.\n\n"
    "## Acknowledgments and funding\nWe thank the reviewers.\n\n"
    "## Conflict of interests\nNone.\n\n"
    "The introduction still belongs to the body after a later section.\n")
state = SimpleNamespace(skip_references=True, in_references=False, fence=None)
chunks = list(ps.sections(state, markdown))
assert chunks and chunks[0][0] is True and "References" in chunks[0][1]
assert all(not keep for keep, _ in chunks[1:]), chunks
after = "".join(text for _, text in chunks[1:])
for expected in ("None declared here.", "Alice: wrote the paper.",
                 "We thank the reviewers.", "belongs to the body"):
    assert expected in after, after
assert state.in_references is False
print("PASS paper_sections: post-reference headings resume translation")

# ---------------------------------------------------------------------------
# 3) Single-page export of a partially pulled page keeps both halves.
# ---------------------------------------------------------------------------
with lib.db() as c:
    c.execute("INSERT INTO docs(id,name,pages,status,kind) VALUES('PART','part.pdf',2,'done','pdf')")
    c.execute("INSERT INTO results(doc,number,md,revision,seconds) VALUES('PART',1,'The current depends on',1,1)")
    c.execute("INSERT INTO results(doc,number,md,revision,seconds) VALUES('PART',2,'voltage limit. Another sentence.',1,1)")
    c.execute("INSERT INTO translations(doc,number,source_revision,revision,md,seconds) VALUES('PART',1,1,1,'第一页：电流取决于',1)")
    c.execute("INSERT INTO translations(doc,number,source_revision,revision,md,seconds) VALUES('PART',2,1,1,'电压限制。另一句话。',1)")
    c.execute("INSERT INTO translation_joins(doc,number,left_rev,right_rev,fragment) VALUES('PART',1,1,1,'voltage limit.')")

meta = tr.fetch("PART", 2, summary=True)
assert meta.get("joined_into") == 1, meta
assert tr.fetch("PART", 1, summary=True).get("joined_into") is None
title, pages = tr.export_pages(token="PART", number=2)
assert "第1-2页-跨页合译" in title, title
assert [str(p) for p in pages] == ["第一页：电流取决于", "电压限制。另一句话。"], [str(p) for p in pages]
assert [p.number for p in pages] == [1, 2]
assert pages[0].doc == pages[1].doc == "PART"

# The whole-document export is unchanged and contains each page once.
_title, whole = tr.export_pages(token="PART")
assert [str(p) for p in whole] == [str(p) for p in pages]
assert getattr(whole[1], "pre_joined", False) is True

# A page with nothing of its own still exports only the complete previous page.
with lib.db() as c:
    c.execute("UPDATE translations SET md='' WHERE doc='PART' AND number=2")
assert tr.fetch("PART", 2, summary=True).get("joined_into") == 1
title, only = tr.export_pages(token="PART", number=2)
assert "第1-2页-跨页合译" in title
assert [str(p) for p in only] == ["第一页：电流取决于"]
print("PASS cross-page single-page export includes both halves when needed")
print("ALL CORE AUDIT FIX CHECKS PASSED")
