"""Profile changes, translation isolation and provenance. No model or user data required."""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from unittest.mock import patch

web = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(web), str(web / "web_lib"), str(web / "word_lib")]
tmp = tempfile.TemporaryDirectory()
os.environ["PADDLE_WORKBENCH_DATA"] = tmp.name

import app
import disciplines as ds
import library as lib
import settings_store as prefs
import task_stats
import translate_client as tc
import translations as tr
from fastapi.testclient import TestClient

assert lib.DATA == Path(tmp.name).resolve() == prefs.DATA
lib.init()
tr.init()
task_stats.init()
client = TestClient(app.app, base_url="http://127.0.0.1:8918", headers={"X-Workbench":"1"})


def get():
    return client.get("/api/settings").raise_for_status().json()


def switch(key):
    return client.put("/api/settings/quick", json={
        "revision":get()["revision"], "discipline":key
    }).raise_for_status().json()


def render(session, source, reply):
    def respond(path, data, cancel, timeout=90):
        if path == "/tokenize":
            return {"tokens":[1]}
        assert data["messages"][0]["content"].startswith(session.base_prompt)
        return {"choices":[{"message":{"content":reply},"finish_reason":"stop"}]}
    session.model = "fake"
    with patch.object(tc, "_request", respond):
        result = session.translate(source, threading.Event())
    assert session.retries == 0
    return result


assert get()["prompt"] == tc.SYSTEM_PROMPT
old = "  Existing electrical instructions\r\nGlossary:\r\ndistribution network = 配电网\r\n"
legacy = json.dumps(dict(theme="eye", revision=42, prompt=old, skip_references=False)).encode()
prefs.FILE.write_bytes(legacy)
saved = get()
assert saved["discipline"] == "electrical" and saved["original_prompt"] == saved["prompt"] == old
assert prefs.FILE.read_bytes() == legacy
assert set(saved["profiles"]) == {"general","electrical","computer","mechanical","economics","custom"}
assert tc.TranslationSession().base_prompt == old
for key, p in ds.PROFILES.items():
    current = switch(key)
    assert current["prompt"] == (old if key == "electrical" else p.prompt)
    assert current["profiles"]["electrical"]["prompt"] == old
    assert current["theme"] == "eye" and not current["skip_references"]
    assert tc.TranslationSession().discipline == key
assert not client.put("/api/settings", json=saved).is_success
assert not client.put("/api/settings/quick", json={"discipline":"bad","revision":get()["revision"]}).is_success
assert client.post("/api/translation", json={"token":"A","expected_settings_revision":42}).status_code == 409
prior = get()
assert not client.put("/api/settings",json={**prior,"profile_edits":{
    "general":{"prompt":"new","rules":"","enabled":True},
    "computer":{"prompt":"test","rules":"incomplete","enabled":True}
}}).is_success
assert get() == prior
custom = {"prompt":"Test\nbus = 公交车","rules":"bus | 巴士 | 公交车","enabled":True}
edits = {"custom":custom, "general":{"prompt":"test neutral","rules":"","enabled":True}}
edited = client.put("/api/settings",json={**prior,"profile_edits":edits}).raise_for_status().json()
assert edited["prompt"] == custom["prompt"]
frozen = tc.TranslationSession()
assert switch("general")["prompt"] == "test neutral"
assert switch("electrical")["prompt"] == old
assert frozen.discipline == "custom" and frozen.base_prompt == custom["prompt"]
assert render(frozen, "The bus is here.", "巴士在这里。") == "公交车在这里。"
assert render(tc.TranslationSession(), "The bus is here.", "巴士在这里。") == "巴士在这里。"
assert render(frozen, "The business is here.", "巴士在这里。") == "巴士在这里。"
# Legacy preference submissions update only the active subject. Save the reset
# and then exercise the original-prompt recovery path.
reset = client.put("/api/settings",json={**get(),"prompt":tc.SYSTEM_PROMPT}).raise_for_status().json()
assert reset["prompt"] == tc.SYSTEM_PROMPT and reset["original_prompt"] == old
client.put("/api/settings",json={**reset,"prompt":old}).raise_for_status()
assert get()["prompt"] == old and switch("custom")["prompt"] == custom["prompt"]
print("PASS legacy prompt migration, multi-edit transaction, rollback, revision, recovery")

csv = lib.DATA / "glossary.csv"
csv.write_text("term,target\nNetwork,电气独有\n","utf8")
(lib.DATA/"glossary-computer.csv").write_text("term,target\nNetwork,计算机独有\n","utf8")
prose = ["A distribution network (DN) and another distribution network. Grid following inverter."]*2
checks = [
    ("electrical","Parameters of grid following inverter","构网型逆变器参数","跟网型逆变器参数"),
    ("computer","The memory bus is shared.","共享内存母线。","共享内存总线。"),
    ("economics","The distribution network is flexible.","配电网灵活。","分销网络灵活。"),
    ("mechanical","Stress concentration reduces fatigue life.","压力集中缩短疲劳生活。","应力集中缩短疲劳寿命。"),
    ("custom","The bus stops.","巴士停下。","公交车停下。")
]
for key in ds.PROFILES:
    switch(key)
    s = tc.TranslationSession()
    s.set_document_glossary(prose, csv_path=csv)
    assert ("电气独有" in s.prompt) == (key=="electrical")
    assert ("计算机独有" in s.prompt) == (key=="computer")
    assert ("配电网" in s.prompt) == (key=="electrical")
    assert ("分销网络" in s.prompt) == (key=="economics")
    assert bool(tc._PROTECTED_BY_SUBJECT[key].fullmatch("BESS")) == (key=="electrical")
    assert bool(tc._PROTECTED_BY_SUBJECT[key].fullmatch("GPU")) == (key=="computer")
    s.new_document()
    assert s.prompt == s.base_prompt
    for owner, source, wrong, right in checks:
        assert render(s,source,wrong) == (right if owner == key else wrong), (key,owner)
    disabled = tc.TranslationSession(settings={"discipline":key,"profiles":{
        key:{**get()["profiles"][key],"enabled":False}}})
    for owner, source, wrong, _ in checks:
        if owner == key:
            assert render(disabled,source,wrong) == wrong
    text = "$$x_{i} = 0$$\n\n" + chr(96)*3 + "python\nbus = False\n" + chr(96)*3
    assert render(s,text,"") == text
    assert render(s,"The value $bus$ is fixed.","巴士 ⟦X0⟧ 固定。") == "巴士 $bus$ 固定。"

override = tc.TranslationSession(settings={"discipline":"economics","prompt":"distribution network = 配送网络"})
assert render(override,"A distribution network.","配电网。") != "分销网络。"
for bad in ("bus | wrong","bus | 母线 | $x$","bus | 母线 | 线路\nbus | 母线 | 其他"):
    try:
        ds.parse_rules(bad)
    except ValueError:
        pass
    else:
        raise AssertionError(bad)
rules = ds.parse_rules("bus | 母线 | 总线\nnode | 母线 | 节点")
assert ds.correct("bus and node","母线",rules) == "母线"
assert ds.correct("bus","母线和母线",rules) == "母线和母线"
# Audit regressions:
# 1. Case-sensitive plural 's?' only on abbreviations, never uppercase 'S' or SI units.
for non_match in ("ACS", "DCS", "LPS", "kWhs", "MWs", "Hzs"):
    assert not tc._PROTECTED_BY_SUBJECT["electrical"].fullmatch(non_match), non_match
assert tc._PROTECTED_BY_SUBJECT["electrical"].fullmatch("DERs")
# 2. Neutral/custom prompts must not emit an empty trailing "Glossary:\n" header.
assert "Glossary:" not in ds.PROFILES["general"].prompt
assert "Glossary:" not in ds.PROFILES["custom"].prompt
# 3. Plural abbreviations & RMSE/MAE visible to post-translation correction rules,
#    and corrections still fire when English/Chinese sentence counts differ (e.g. "Table 1. ..." -> "表 1：...").
s_plural = tc.TranslationSession(settings={"discipline": "electrical", "profiles": {
    "electrical": {"prompt": ds.SYSTEM_PROMPT, "rules": "DERs | 分布式能源资源 | 分布式电源\nRMSE | 均方误差 | 均方根误差", "enabled": True}
}})
assert render(s_plural, "Integration of DERs reduces RMSE.", "⟦X0⟧ 的接入降低了均方误差 ⟦X1⟧。") == "DERs 的接入降低了均方根误差 RMSE。"
s_comp_tbl = tc.TranslationSession(settings={"discipline": "computer", "profiles": {}})
assert render(s_comp_tbl, "Table 1. The memory bus is shared.", "表 1：共享内存母线。") == "表 1：共享内存总线。"
print("PASS six profiles, 30 cross-checks, independent CSV, abbreviations, corrections, formula and code")

with lib.db() as c:
    for doc in ("A","B"):
        c.execute("INSERT INTO docs(id,name,pages,status,kind) VALUES(?,?,2,'done','pdf')",(doc,doc+".pdf"))
        for n in (1,2):
            c.execute("INSERT INTO results(doc,number,md,revision) VALUES(?,?,?,1)",(doc,n,"Sentence."))
    c.execute("INSERT INTO translations VALUES('A',1,1,1,'原有译文',0)")
assert tr.fetch("A",1)["discipline"] == "electrical"
switch("mechanical")
ready, resume = threading.Event(), threading.Event()


def pause(session, text, event):
    ready.set()
    assert resume.wait(4)
    return session.discipline


with patch.object(tc.TranslationSession,"translate",pause):
    assert tr.start(token="A")["discipline"] == "mechanical"
    assert ready.wait(4)
    switch("general")
    resume.set()
    until = time.monotonic() + 6
    while tr.busy() and time.monotonic() < until:
        time.sleep(.02)
assert tr.fetch("A",1)["md"] == "原有译文"
assert tr.fetch("A",2)["md"] == tr.fetch("A",2,summary=True)["discipline"] == "mechanical"
with lib.db() as c:
    docs = lib.describe(conn=c)
    tr.snapshot(c,docs)
    assert next(d for d in docs if d["id"]=="A")["translation_subjects"] == {"mechanical":1,"electrical":1}
    c.execute("INSERT INTO translations VALUES('B',2,1,1,'机械译文',0)")
    tr.copy_dependencies(c,"B","A",1)
assert tr.fetch("B",2)["discipline"] == "mechanical"
lib.remove_many([lib.describe("A"),lib.describe("B")])
with lib.db() as c:
    assert not c.execute("SELECT 1 FROM translation_disciplines").fetchall()
print("PASS active job selection frozen, resume, retained history, reparse copy, cascade")
client.close()
tmp.cleanup()
