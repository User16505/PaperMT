"""Pre-translation hyphen cleanup, automatic paper glossary extraction, CSV merge,
and post-translation untranslated-word detection for PaperMT.
"""
from __future__ import annotations

import codecs
import csv
import io
from paper_sections import body_pages, sections
from html.parser import HTMLParser
from pathlib import Path
import re
from types import SimpleNamespace
import disciplines


# ---------------------------------------------------------------------------
# 1. Pre-translation broken-hyphen repair
# ---------------------------------------------------------------------------

# Legitimate compound hyphen prefixes that must keep their hyphen across line wraps.
_COMPOUND_PREFIXES = frozenset({
    "non", "multi", "semi", "quasi", "bi", "tri", "co", "re", "pre", "post",
    "sub", "anti", "inter", "intra", "over", "under", "cross", "self", "counter",
    "auto", "macro", "micro", "meta", "mono", "poly", "thermo", "hydro", "electro",
    "photo", "techno", "socio", "geo", "bio", "eco", "iso", "uni", "pan",
    "two", "three", "four", "five", "ten", "one", "single", "double", "triple",
    "first", "second", "third", "half", "full", "all", "no", "per", "mid",
    "high", "low", "long", "medium", "near", "far", "deep", "deeper", "shallow",
    "large", "small", "wide", "short", "real", "true", "pure", "open", "free",
    "fixed", "zero", "worst", "best", "well", "ill", "off", "on", "in", "out",
    "up", "down", "top", "end", "side", "head", "wall", "year", "day", "hour",
    "time", "life", "cycle", "state", "depth", "round", "lead", "lithium",
    "sodium", "metal", "solid", "flow", "iron", "grid", "power", "energy",
    "load", "cost", "price", "rate", "voltage", "current", "feeder", "bus",
    "cell", "unit", "site", "scale", "level", "term", "layer", "stage", "step",
    "case", "base", "peak", "mean", "min", "max", "net", "flat", "steady",
    "stored", "mixed", "linear", "local", "global", "joint", "hybrid", "ideal",
    "perfect", "discrete", "nominal", "annual", "annualised", "annualized",
    "hosting", "battery", "storage", "network", "distribution", "transmission",
    "system", "model", "data", "process", "project", "scenario", "technology",
    "chemistry", "degradation", "curtailment", "forecast", "stress", "switch",
    "demand", "supply", "capital", "discount", "learning", "replacement",
    "campaign", "knee", "seed", "rainflow", "backward", "forward", "siting",
    "sizing", "planning", "solar", "wind", "water", "peer", "utility",
    "wholesale", "vehicle", "balance", "trade", "add", "ex", "slack",
    "population", "trajectory", "decomposition", "compensation", "optimization",
    "optimisation", "comparison", "condition", "temperature", "representative",
    "methodological", "feasibility", "heuristic", "perpendicular", "weighted",
    "investment", "vendor", "new", "future", "conservative", "optimistic",
    # Productive compound heads commonly hyphenated in academic English.
    "rule", "risk", "event", "inverter", "agent", "physics", "simulation",
    "feature", "gradient", "market", "carbon", "closed", "dual", "policy",
    "domain", "task", "graph", "image", "text", "user", "human", "machine",
    "neural", "converter", "generator", "thermal", "digital", "virtual",
    "smart", "adaptive", "robust", "dynamic", "static", "online", "offline",
    "cloud", "edge", "mobile", "wireless", "optical", "fault", "sensor",
    "signal", "control", "frequency", "reactive", "harmonic", "transient",
})

# Morphological tails that never stand alone as the second half of a valid
# hyphenated English compound — when split inline by OCR, they are broken words.
_BROKEN_WORD_TAILS = frozenset({
    "tion", "tions", "sion", "sions", "ation", "ations", "ition", "itions",
    "ment", "ments", "ness", "ity", "ities", "ative", "itive", "ical", "ically",
    "ious", "eous", "uous", "tial", "tially", "cial", "cially", "bility", "lity",
    "nality", "rality", "sation", "zation", "sations", "zations", "ising", "izing",
    "ised", "ized", "ology", "ologies", "graphy", "metry",
    "ercise", "ercises", "spect", "spects", "gated", "gating", "lated", "lating",
    "tated", "tating", "rated", "rating", "nated", "nating", "pated", "pating",
    "cated", "cating", "vated", "vating", "mated", "mating", "dated", "dating",
    "fying", "fied", "ering", "ered", "ening", "ened", "eling", "elled",
    "lling", "lled", "pping", "pped", "tting", "tted", "bbing", "bbed",
    "gging", "gged", "mming", "mmed", "nning", "nned", "rring", "rred",
    "ssing", "ssed",
})

# Stand-alone words that form genuine hyphenated compounds after a line break
# (e.g. rule-based, risk-averse, event-triggered, inverter-based, physics-informed).
# A broken OCR word almost never splits into a real word on this list, so keeping
# the hyphen here avoids turning those compounds into "rulebased"/"riskaverse".
_COMPOUND_TAILS = frozenset({
    "based", "triggered", "averse", "informed", "driven", "related", "specific",
    "aware", "oriented", "dependent", "independent", "friendly", "proof",
    "resistant", "tolerant", "guided", "focused", "centered", "powered",
    "enabled", "controlled", "compatible", "capable", "intensive", "efficient",
    "sensitive", "robust", "agnostic", "centric", "dominated", "connected",
    "interfaced", "coupled", "penetrated", "hosted", "sourced",
})

# Solid closed English words that OCR frequently splits across two-column wraps
# (never hyphenated compounds in academic English).
_SOLID_WORDS_MAP = {
    "short-fall": "shortfall",
    "short-falls": "shortfalls",
    "ex-ercise": "exercise",
    "ex-ercises": "exercises",
    "re-spect": "respect",
    "re-spects": "respects",
    "re-spective": "respective",
    "re-spectively": "respectively",
    "segre-gated": "segregated",
    "segre-gation": "segregation",
    "sele-tion": "selection",
    "selec-tion": "selection",
    "feed-back": "feedback",
    "bench-mark": "benchmark",
    "bench-marks": "benchmarks",
    "frame-work": "framework",
    "frame-works": "frameworks",
    "work-flow": "workflow",
    "work-flows": "workflows",
    "head-room": "headroom",
    "through-put": "throughput",
    "out-come": "outcome",
    "out-comes": "outcomes",
    "out-put": "output",
    "out-puts": "outputs",
    "in-put": "input",
    "in-puts": "inputs",
    "over-view": "overview",
    "over-load": "overload",
    "over-loads": "overloads",
    "over-all": "overall",
    "under-lying": "underlying",
    "with-in": "within",
    "with-out": "without",
    "there-fore": "therefore",
    "how-ever": "however",
    "more-over": "moreover",
    "further-more": "furthermore",
    "mean-while": "meanwhile",
    "where-as": "whereas",
    "when-ever": "whenever",
    "what-ever": "whatever",
    "some-what": "somewhat",
    "net-work": "network",
    "net-works": "networks",
    "data-set": "dataset",
    "data-sets": "datasets",
    "data-base": "database",
    "data-bases": "databases",
    "sub-problem": "subproblem",
    "sub-problems": "subproblems",
    "sub-section": "subsection",
    "sub-sections": "subsections",
    "sub-station": "substation",
    "sub-stations": "substations",
    "soft-ware": "software",
    "hard-ware": "hardware",
    "life-time": "lifetime",
    "life-times": "lifetimes",
    "back-ground": "background",
    "base-line": "baseline",
    "base-lines": "baselines",
    "break-down": "breakdown",
    "down-stream": "downstream",
    "up-stream": "upstream",
    "fore-cast": "forecast",
    "fore-casts": "forecasts",
    "fore-casting": "forecasting",
    "hyper-volume": "hypervolume",
    "rain-flow": "rainflow",
    "auto-correlation": "autocorrelation",
    "auto-correlations": "autocorrelations",
    "auto-regressive": "autoregressive",
    "electro-lyte": "electrolyte",
    "electro-lytes": "electrolytes",
    "photo-voltaic": "photovoltaic",
    "photo-voltaics": "photovoltaics",
    "inter-phase": "interphase",
    "con-straint": "constraint",
    "con-straints": "constraints",
    "optimi-sation": "optimisation",
    "optimi-zation": "optimization",
    "degrada-tion": "degradation",
    "distri-bution": "distribution",
    "evalu-ation": "evaluation",
    "simu-lation": "simulation",
    "formu-lation": "formulation",
    "configu-ration": "configuration",
    "calcu-lation": "calculation",
    "compari-son": "comparison",
    "sensi-tivity": "sensitivity",
    "curtail-ment": "curtailment",
    "replace-ment": "replacement",
    "invest-ment": "investment",
    "deploy-ment": "deployment",
    "manage-ment": "management",
    "assess-ment": "assessment",
    "enhance-ment": "enhancement",
    "develop-ment": "development",
    "experi-ment": "experiment",
    "parameter": "parameter",
    "para-meter": "parameter",
    "para-meters": "parameters",
}

_LINEWRAP_HYPHEN_RE = re.compile(
    r"(?<![A-Za-z0-9_])([A-Za-z]{2,})-[ \t]*\r?\n[ \t]*([a-z]{2,})(?![A-Za-z0-9_])"
)
_INLINE_HYPHEN_RE = re.compile(
    r"(?<![A-Za-z0-9_-])([A-Za-z]{2,})-([a-z]{2,})(?![A-Za-z0-9_-])"
)


def _match_case(template: str, replacement: str) -> str:
    if template.isupper():
        return replacement.upper()
    if template[:1].isupper():
        return replacement[:1].upper() + replacement[1:]
    return replacement


_UNICODE_HYPHEN_TABLE = str.maketrans({"\u2010": "-", "\u2011": "-", "\u2012": "-"})


def clean_broken_hyphens(text: str) -> str:
    """Merge English line-wrap and OCR broken-hyphen words while preserving real compounds."""
    if not text:
        return text
    # Typographic hyphen variants (U+2010 hyphen, U+2011 non-breaking hyphen,
    # U+2012 figure dash) behave like "-" for English OCR/PDF line wraps.
    text = text.translate(_UNICODE_HYPHEN_TABLE)
    if "-" not in text:
        return text

    def fix_wrap(m: re.Match) -> str:
        left, right = m.group(1), m.group(2)
        key = f"{left.lower()}-{right.lower()}"
        if key in _SOLID_WORDS_MAP:
            return _match_case(left, _SOLID_WORDS_MAP[key])
        if right.lower() in _BROKEN_WORD_TAILS:
            return left + right
        if left.lower() in _COMPOUND_PREFIXES:
            return f"{left}-{right}"
        if right.lower() in _COMPOUND_TAILS:
            return f"{left}-{right}"
        return left + right

    def fix_inline(m: re.Match) -> str:
        left, right = m.group(1), m.group(2)
        key = f"{left.lower()}-{right.lower()}"
        if key in _SOLID_WORDS_MAP:
            return _match_case(left, _SOLID_WORDS_MAP[key])
        # Only merge inline hyphen when `right` is a clear non-standalone suffix
        # fragment and `left` is NOT an all-caps acronym (like `PV-based`, `C-rate`).
        if not left.isupper() and right.lower() in _BROKEN_WORD_TAILS:
            return left + right
        return m.group(0)

    text = _LINEWRAP_HYPHEN_RE.sub(fix_wrap, text)
    text = _INLINE_HYPHEN_RE.sub(fix_inline, text)
    return text


# ---------------------------------------------------------------------------
# 2. Automatic Paper Glossary Extraction (Nomenclature + Inline Full (ABBR))
# ---------------------------------------------------------------------------

# Built-in domain map for translating extracted English full expansions into
# consistent Simplified Chinese terms when not already overridden by user CSV/prompt.
BUILTIN_ZH_TERMS: dict[str, str] = {
    "distribution network": "配电网",
    "distribution grid": "配电网",
    "active distribution network": "有源配电网",
    "hosting capacity": "承载力",
    "hosting capacity limit": "承载力上限",
    "battery energy storage system": "电池储能系统",
    "battery energy storage": "电池储能",
    "backward-forward sweep": "前推回代法",
    "hypervolume": "超体积",
    "hypervolume performance indicator": "超体积性能指标",
    "depth of discharge": "放电深度",
    "state of charge": "荷电状态",
    "state of health": "健康状态",
    "lithium iron phosphate": "磷酸铁锂",
    "vanadium redox flow battery": "全钒液流电池",
    "lead-acid battery": "铅酸电池",
    "power-conversion system": "功率变换系统",
    "power conversion system": "功率变换系统",
    "capital recovery factor": "资金回收系数",
    "capital expenditure": "资本支出",
    "operation and maintenance": "运维",
    "coefficient of variation": "变异系数",
    "distributed energy resource": "分布式电源",
    "photovoltaic": "光伏",
    "linear programme": "线性规划",
    "linear program": "线性规划",
    "mixed-integer nonlinear programme": "混合整数非线性规划",
    "mixed-integer nonlinear program": "混合整数非线性规划",
    "latin-hypercube sampling": "拉丁超立方抽样",
    "latin hypercube sampling": "拉丁超立方抽样",
    "monte-carlo": "蒙特卡洛",
    "monte carlo": "蒙特卡洛",
    "alternating current": "交流",
    "direct current": "直流",
    "solid-electrolyte interphase": "固体电解质界面",
    "variable upper bound": "可变上界",
    "simulated binary crossover": "模拟二进制交叉",
    "first-order autoregressive process": "一阶自回归过程",
    "non-dominated sorting genetic algorithm ii": "非支配排序遗传算法 II",
    "multi-objective particle swarm optimisation": "多目标粒子群优化",
    "multi-objective particle swarm optimization": "多目标粒子群优化",
    "strength pareto evolutionary algorithm 2": "强度帕累托进化算法 2",
    "engineering, procurement, and construction": "工程总承包",
    "high / medium / low voltage": "高压/中压/低压",
    "medium voltage": "中压",
    "low voltage": "低压",
    "high voltage": "高压",
    "slack bus": "平衡节点",
    "bus": "母线/节点",
    "knee point": "拐点",
    "degradation": "劣化",
    "stress test": "压力测试",
    "seed": "随机种子",
    "campaign": "仿真批次",
    "curtailment": "限发",
    "feeder": "馈线",
    # Power-electronics / grid-stability domain terms (P2 consistency)
    "bode plot": "伯德图",
    "bode plots": "伯德图",
    "grid-following inverter": "跟网型逆变器",
    "grid following inverter": "跟网型逆变器",
    "grid-following converter": "跟网型换流器",
    "grid following converter": "跟网型换流器",
    "grid-forming inverter": "构网型逆变器",
    "grid forming inverter": "构网型逆变器",
    "grid-forming converter": "构网型换流器",
    "grid forming converter": "构网型换流器",
    "multi-infeed": "多馈入",
    "multi infeed": "多馈入",
    "phase margin": "相位裕度",
    "phase-margin sensitivity": "相位裕度灵敏度",
    "phase margin sensitivity": "相位裕度灵敏度",
    "harmonic resonance": "谐波谐振",
    "short-circuit ratio": "短路比",
    "short circuit ratio": "短路比",
    "phase-locked loop": "锁相环",
    "phase locked loop": "锁相环",
    "parallel coordinate plot": "平行坐标图",
    "renewable energy generation cluster": "可再生能源发电集群",
    "multi-infeed power electronics dominated distribution network": "多馈入电力电子化配电网",
    "local linearization": "局部线性化",
    "impedance ratio": "阻抗比",
    "admittance": "导纳",
    "prosumer": "产消者",
    "prosumers": "产消者",
    "vehicle-to-grid": "车网互动",
    "vehicle to grid": "车网互动",
    "cyber-physical power system": "信息物理电力系统",
    "cyber-physical system": "信息物理系统",
    "load shedding": "切负荷",
    "contingency analysis": "预想事故分析",
    "conditional value-at-risk": "条件风险价值",
    "conditional value at risk": "条件风险价值",
}

# Multi-word/hyphenated built-in terms eligible for automatic injection into a paper's
# terminology addendum whenever they recur >= 2 times in that paper.
_AUTO_DOMAIN_TERMS: tuple[tuple[str, str], ...] = (
    ("grid following inverter", "跟网型逆变器"),
    ("grid-following inverter", "跟网型逆变器"),
    ("grid-following converter", "跟网型换流器"),
    ("grid-forming inverter", "构网型逆变器"),
    ("multi-infeed", "多馈入"),
    ("phase margin sensitivity", "相位裕度灵敏度"),
    ("phase-margin sensitivity", "相位裕度灵敏度"),
    ("phase margin", "相位裕度"),
    ("Bode plot", "伯德图"),
    ("harmonic resonance", "谐波谐振"),
    ("phase-locked loop", "锁相环"),
    ("short-circuit ratio", "短路比"),
    ("parallel coordinate plot", "平行坐标图"),
    ("local linearization", "局部线性化"),
    ("hosting capacity", "承载力"),
    ("distribution network", "配电网"),
    ("active distribution network", "有源配电网"),
    ("battery energy storage system", "电池储能系统"),
    ("prosumer", "产消者"),
    ("load shedding", "切负荷"),
    ("contingency analysis", "预想事故分析"),
    ("conditional value-at-risk", "条件风险价值"),
)

_NOMENCLATURE_HEAD_RE = re.compile(
    r"^(?:(?:List\s+of\s+)?(?:Nomenclature|Abbreviations?|Notation|Symbols?|Acronyms?)|术语表|缩略语|符号说明)\s*:?$",
    re.IGNORECASE,
)
_REFERENCES_HEADING_RE = re.compile(
    r"(?im)^(?:#{1,6}\s+|\*\*)?(?:(?:[IVXLCDM]+|\d+)\.?\s+)?"
    r"(?:References|Bibliography|Works\s+Cited|Literature\s+Cited|参考文献)\s*\**\s*$"
    r"|^#{1,4}\s+(?:References|Bibliography|参考文献)\b"
)


def _split_references_section(text: str) -> tuple[str, str]:
    if not text:
        return text, ""
    m = _REFERENCES_HEADING_RE.search(text)
    return (text[: m.start()], text[m.start():]) if m else (text, "")
_NOMENCLATURE_ENTRY_RE = re.compile(
    r"^([A-Za-z][A-Za-z0-9/.\-()&]{1,14}|O&\s*M)\s+([A-Za-z][A-Za-z0-9\s/,\-–—()&']{3,100})$"
)
_ABBR_STOP = frozenset({
    "MW", "KW", "GW", "MWH", "KWH", "GWH", "KV", "MV", "LV", "HZ", "EUR", "USD",
    "CNY", "YR", "HR", "SEC", "FIG", "FIGS", "TAB", "EQ", "EQS", "REF", "REFS",
    "NO", "VOL", "PP", "ET", "AL", "IE", "EG", "VS", "ETC", "MAX", "MIN", "AVG",
    "STD", "VAR", "LOG", "EXP", "SIN", "COS", "TAN", "PDF", "HTML", "CSV", "URL",
    "DOI", "ISSN", "ISBN", "USA", "UK", "EU", "UN", "III", "IV", "VI", "VII", "VIII",
})
_FILLER_WORDS = frozenset({
    "of", "and", "for", "in", "on", "the", "to", "by", "with", "a", "an", "as",
    "at", "from", "into", "or", "per", "based", "via",
})
_INLINE_DEF_RE = re.compile(
    r"\b([A-Za-z][A-Za-z0-9']*(?:[\s/–—-]+[A-Za-z0-9']+){0,8})"
    r"\s*\(([A-Za-z][A-Za-z0-9/\-]{1,10})\)"
)


class _CellExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.cells: list[str] = []
        self.rows: list[list[str]] = []
        self._cur_row: list[str] | None = None
        self._in_cell = False
        self._buf: list[str] = []

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        if t == "tr":
            self._cur_row = []
        elif t in ("td", "th"):
            self._in_cell = True
            self._buf = []

    def handle_endtag(self, tag):
        t = tag.lower()
        if t in ("td", "th") and self._in_cell:
            val = re.sub(r"\s+", " ", "".join(self._buf)).strip()
            self.cells.append(val)
            if self._cur_row is not None:
                self._cur_row.append(val)
            self._in_cell = False
        elif t == "tr" and self._cur_row is not None:
            if self._cur_row:
                self.rows.append(self._cur_row)
            self._cur_row = None

    def handle_data(self, data):
        if self._in_cell:
            self._buf.append(data)


def _is_valid_abbr(abbr: str) -> bool:
    s = abbr.strip()
    if len(s) < 2 or len(s) > 10:
        return False
    # Strip trailing plural 's' for uppercase acronyms like DERs, ADNs, BESSs.
    base = s[:-1] if len(s) >= 3 and s.endswith("s") and s[:-1].isupper() else s
    if base.upper() in _ABBR_STOP:
        return False
    # Reject camelCase compound identifiers like `LinDistFlow` (> 3 lowercase chars).
    lower_count = sum(1 for ch in base if ch.islower())
    upper_count = sum(1 for ch in base if ch.isupper())
    if lower_count > 3 and not re.match(r"^[A-Z]-[a-z]{2,}$", base):
        return False
    if upper_count >= 2:
        return True
    if upper_count == 1 and re.match(r"^[A-Z]-[a-z]{2,}$", base):
        return True
    return False


def _normalize_abbr(abbr: str) -> str:
    s = abbr.strip()
    if len(s) >= 3 and s.endswith("s") and s[:-1].isupper():
        return s[:-1]
    return s


def _normalize_full_term(full: str) -> str:
    s = re.sub(r"\s+", " ", full).strip(" ,.;:-–—")
    # Strip leading determiners/conjunctions accidentally captured before the term.
    s = re.sub(
        r"^(?:the|a|an|this|that|these|those|such|other|each|every|its|their|our|using|via|for|of|in|on|by|with|to|from|as|and|or|under|into|over|within)\s+",
        "",
        s,
        flags=re.IGNORECASE,
    )
    return s.strip()


def _matches_initials(full: str, abbr: str) -> bool:
    """Verify `abbr` plausibly abbreviates `full` (prevents matching `(Table 8)` etc.)."""
    letters = [c.lower() for c in abbr if c.isalpha()]
    if len(letters) < 2:
        return False
    tokens = [t.lower() for t in re.split(r"[\s\-–—/]+", full) if t and t.lower() not in _FILLER_WORDS]
    if not tokens:
        return False
    if len(letters) >= 4 and len(tokens) < 2:
        return False
    # Match acronym letters in order against token initials (or internal capitals/chars).
    ti = 0
    matched = 0
    for ch in letters:
        found = False
        for k in range(ti, len(tokens)):
            if tokens[k].startswith(ch):
                ti = k + 1
                matched += 1
                found = True
                break
        if not found:
            # Allow internal match inside current/previous token (e.g. CAPEX, VRFB, DoD).
            joined = "".join(tokens[max(0, ti - 1):])
            if ch in joined:
                matched += 1
    return matched >= max(2, int(len(letters) * 0.7 + 0.5))


def _score_phrase_for_abbr(cand: str, letters: list[str]) -> tuple[int, int]:
    """Return `(direct_initial_matches, -extra_slots)` for scoring candidate spans."""
    raw_tokens = [t for t in re.split(r"[\s\-–—/]+", cand) if t]
    # Expand embedded sub-acronyms (e.g. `AC` in `AC Optimal Power Flow` for `ACOPF`)
    # into per-letter initial slots, and include `of` only when `'o'` is in `letters`.
    keep_of = "o" in letters
    slots: list[str] = []
    for tok in raw_tokens:
        low = tok.lower()
        if low in _FILLER_WORDS and not (keep_of and low == "of"):
            continue
        if 2 <= len(tok) <= 4 and tok.isupper() and tok.isalpha():
            slots.extend(ch.lower() for ch in tok)
        else:
            slots.append(low[0])
    si = 0
    direct = 0
    for ch in letters:
        for k in range(si, len(slots)):
            if slots[k] == ch:
                direct += 1
                si = k + 1
                break
    extra = max(0, len(slots) - len(letters))
    return direct, -extra


def _trim_phrase_to_abbr(phrase: str, abbr: str) -> str | None:
    """Trim leading extraneous words from `phrase` so it aligns cleanly with `abbr`."""
    words = phrase.split()
    if not words:
        return None
    letters = [c.lower() for c in abbr if c.isalpha()]
    if not letters:
        return None
    first_letter = letters[0]
    best: str | None = None
    best_score: tuple[int, int, int] = (-1, -999, -1)
    for start in range(len(words)):
        w0 = words[start].lstrip("(-–—'\"")
        if not w0.lower().startswith(first_letter):
            continue
        cand = _normalize_full_term(" ".join(words[start:]))
        if not cand or len(cand.split()) > max(len(abbr) + 2, 6):
            continue
        if not _matches_initials(cand, abbr):
            continue
        direct, neg_extra = _score_phrase_for_abbr(cand, letters)
        score = (direct, neg_extra, start)
        if score > best_score:
            best_score = score
            best = cand
    return best


_NOM_COL_HDR_WORDS = frozenset({
    "abbreviation", "abbreviations", "acronym", "acronyms", "symbol", "symbols",
    "term", "terms", "notation", "definition", "definitions", "description",
    "meaning", "full name", "full form", "parameter", "parameters",
})


def extract_nomenclature_entries(pages: list[str]) -> list[tuple[str, str]]:
    """Extract `(abbr, full_name)` pairs from Nomenclature tables or sections."""
    entries: list[tuple[str, str]] = []
    seen: set[str] = set()

    def _record_pair(raw_abbr: str, raw_full: str) -> None:
        abbr = re.sub(r"\s+", "", raw_abbr.strip().strip("$"))
        full = re.sub(r"\s+", " ", raw_full).strip(" .;,")
        if not abbr or not full or len(full) < 3 or len(full) > 120:
            return
        if abbr.lower() in seen or abbr.lower() in _NOM_COL_HDR_WORDS or full.lower() in _NOM_COL_HDR_WORDS:
            return
        if _NOMENCLATURE_HEAD_RE.match(abbr) or _NOMENCLATURE_HEAD_RE.match(full):
            return
        if not re.match(r"^[A-Za-z]", full):
            return
        if not (_is_valid_abbr(abbr) or abbr in {"O&M", "AR(1)"} or "/" in abbr):
            return
        seen.add(abbr.lower())
        entries.append((abbr, full))

    for page in body_pages(pages):
        if not page:
            continue
        # 1. HTML tables containing Nomenclature / Abbreviations header (or preceded by one).
        for m in re.finditer(r"<table\b[^>]*>.*?</table>", page, flags=re.IGNORECASE | re.DOTALL):
            table_html = m.group(0)
            parser = _CellExtractor()
            parser.feed(table_html)
            parser.close()
            cells = parser.cells
            if not cells:
                continue
            preceding = page[max(0, m.start() - 220): m.start()]
            preceded_by_nom = bool(
                re.search(
                    r"(?:^|\n|>)\s*(?:#{1,6}\s+|\*\*)?"
                    r"(?:(?:List\s+of\s+)?(?:Nomenclature|Abbreviations?|Acronyms?|Symbols?|Notation)|术语表|缩略语|符号说明)"
                    r"\s*\**\s*:?\s*(?:</(?:div|h[1-6]|p|strong|b)>\s*)*$",
                    preceding,
                    re.IGNORECASE,
                )
            )
            has_nom = preceded_by_nom or any(_NOMENCLATURE_HEAD_RE.match(c) for c in cells[:4])
            if not has_nom and parser.rows and len(parser.rows[0]) in (2, 4):
                r0_low = [c.lower().rstrip(":.") for c in parser.rows[0]]
                if r0_low[0] in {"abbreviation", "abbreviations", "acronym", "acronyms"} and r0_low[1] in _NOM_COL_HDR_WORDS:
                    has_nom = True
            if not has_nom:
                continue
            # 1a. Multi-column `<tr><td>ABBR</td><td>Full Name</td></tr>` tables (2-col or 4-col paired).
            for row in parser.rows:
                if len(row) in (2, 4):
                    pairs = [(row[0], row[1])] + ([(row[2], row[3])] if len(row) == 4 else [])
                    for left_c, right_c in pairs:
                        if left_c and right_c and " " not in left_c.strip():
                            _record_pair(left_c, right_c)
            # 1b. Single-cell `ABBR Full Name` entries (e.g. Elsevier two-column packed cells).
            for cell in cells:
                if not cell or _NOMENCLATURE_HEAD_RE.match(cell):
                    continue
                em = _NOMENCLATURE_ENTRY_RE.match(cell)
                if not em:
                    continue
                _record_pair(em.group(1), em.group(2))

        # 2. Markdown/plain-text `## Nomenclature` blocks.
        sec_m = re.search(
            r"(?im)^#{1,4}\s+(?:Nomenclature|Abbreviations?|Notation|Symbols?)\s*$\n(.*?)(?=^#{1,4}\s+|\Z)",
            page,
            flags=re.DOTALL,
        )
        if sec_m:
            for line in sec_m.group(1).splitlines():
                s = line.strip(" •-*")
                if not s:
                    continue
                # Support `ABBR: Full Name`, `ABBR = Full Name`, or `ABBR  Full Name`.
                pm = re.match(r"^([A-Za-z][A-Za-z0-9/.\-()]{1,14})(?:\s*[:=–—-]\s*|\s{1,})([A-Za-z][A-Za-z0-9\s/,\-–—()&']{3,100})$", s)
                if pm:
                    abbr, full = pm.group(1).strip(), pm.group(2).strip(" .;,")
                    if abbr.lower() not in seen and (_is_valid_abbr(abbr) or "/" in abbr):
                        seen.add(abbr.lower())
                        entries.append((abbr, full))
    return entries


def extract_inline_definitions(pages: list[str]) -> list[tuple[str, str]]:
    """Scan body prose for first-occurrence `Full Name (ABBR)` definitions."""
    entries: list[tuple[str, str]] = []
    seen: set[str] = set()
    for page in body_pages(pages):
        if not page:
            continue
        # Strip code blocks, math, HTML tags/tables, and references.
        cleaned = re.sub(r"```.*?```|~~~.*?~~~", " ", page, flags=re.DOTALL)
        cleaned = re.sub(r"\$\$.*?\$\$|\$[^$\n]+\$", " ", cleaned, flags=re.DOTALL)
        cleaned = re.sub(r"<table\b[^>]*>.*?</table>", " ", cleaned, flags=re.IGNORECASE | re.DOTALL)
        cleaned = re.sub(r"<[^>]+>", " ", cleaned)
        cleaned, _ = _split_references_section(cleaned)
        cleaned = clean_broken_hyphens(cleaned)

        for m in _INLINE_DEF_RE.finditer(cleaned):
            raw_phrase = m.group(1).strip()
            raw_abbr = m.group(2).strip()
            if not _is_valid_abbr(raw_abbr):
                continue
            abbr = _normalize_abbr(raw_abbr)
            if abbr.lower() in seen:
                continue
            trimmed = _trim_phrase_to_abbr(raw_phrase, abbr)
            if not trimmed:
                continue
            # Normalize trailing plural on full name when abbr was singularized.
            if raw_abbr != abbr and trimmed.endswith("s") and not trimmed.endswith("ss"):
                trimmed = trimmed[:-1]
            seen.add(abbr.lower())
            entries.append((abbr, trimmed))
    return entries


_CSV_SRC_HEADERS = frozenset({
    "source", "src", "en", "english", "term", "terms", "word", "words",
    "英文", "原文", "术语", "原词", "英文术语", "原文术语", "英文原词",
    "术语英文", "源词", "源术语", "英文词", "英文单词", "原文词汇",
})
_CSV_TGT_HEADERS = frozenset({
    "target", "translation", "chinese", "zh", "cn", "译文", "译法", "中文",
    "术语", "中文术语", "译文术语", "目标", "翻译", "对应译文", "中文译法",
    "译名", "中文翻译", "译文词汇",
})


def _decode_csv_bytes(raw: bytes) -> str | None:
    """Decode a Windows user-authored CSV: UTF-8(-sig), UTF-16, or GBK/ANSI."""
    if raw.startswith(codecs.BOM_UTF8):
        encodings = ("utf-8-sig", "gb18030")
    elif raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        encodings = ("utf-16",)
    else:
        sample = raw[:4096]
        half = max(1, len(sample) // 2)
        odd_nul = sample[1::2].count(0)
        even_nul = sample[0::2].count(0)
        if len(sample) >= 4 and odd_nul > half * 0.3 and even_nul < half * 0.05:
            # BOM-less UTF-16LE (mostly ASCII content leaves NUL high bytes).
            encodings = ("utf-16-le", "utf-8-sig", "gb18030")
        elif len(sample) >= 4 and even_nul > half * 0.3 and odd_nul < half * 0.05:
            encodings = ("utf-16-be", "utf-8-sig", "gb18030")
        else:
            # UTF-8 first; Excel's "CSV (Comma delimited)" on Chinese Windows
            # writes the ANSI code page (GBK), which gb18030 decodes losslessly.
            encodings = ("utf-8-sig", "gb18030")
    for encoding in encodings:
        try:
            return raw.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return None


def _csv_header_key(value: str) -> str:
    return re.sub(r"[\s_\-()（）\[\]【】:：]+", "", value).lower()


def load_csv_glossary(csv_path: Path | None) -> list[tuple[str, str]]:
    """Load user custom `source,target` CSV glossary if present.

    Accepts UTF-8 (with/without BOM), UTF-16 (BOM or ASCII-heavy BOM-less) and
    GBK/ANSI files produced by Excel on Chinese Windows. Undecodable or broken
    files degrade to the rows parsed so far (or an empty glossary) instead of
    aborting the whole translation job.
    """
    if csv_path is None:
        return []
    try:
        if not csv_path.is_file():
            return []
        raw = csv_path.read_bytes()
    except OSError:
        return []
    text = _decode_csv_bytes(raw)
    if text is None:
        return []
    # A UTF-16 NUL or a stray control byte must not make csv.reader abort.
    text = text.replace("\x00", "")
    entries: list[tuple[str, str]] = []
    seen: set[str] = set()
    header_checked = False
    try:
        reader = csv.reader(io.StringIO(text, newline=""))
        for row in reader:
            if len(row) < 2:
                continue
            src = row[0].strip().lstrip("\ufeff")
            tgt = row[1].strip()
            if not src or not tgt or src.startswith("#"):
                continue
            if not header_checked:
                header_checked = True
                src_key = _csv_header_key(src)
                if (src_key in _CSV_SRC_HEADERS
                        and (_csv_header_key(tgt) in _CSV_TGT_HEADERS
                             or src_key in {"source", "en", "english", "term", "英文", "原文", "术语"})):
                    continue
            key = src.lower()
            if key not in seen:
                seen.add(key)
                entries.append((src, tgt))
    except (csv.Error, OSError, UnicodeError):
        # Malformed quoting/NUL/field-limit errors: keep whatever parsed cleanly.
        return entries
    return entries


def parse_prompt_glossary(prompt: str) -> dict[str, str]:
    """Extract existing `term = translation` pairs from a translation system prompt."""
    mapping: dict[str, str] = {}
    if not prompt:
        return mapping
    for line in prompt.splitlines():
        m = re.match(r"^\s*([^=\n#]{1,80}?)\s*=\s*([^\n]{1,80}?)\s*$", line)
        if m:
            src, tgt = m.group(1).strip(), m.group(2).strip()
            if src and tgt and not src.startswith(("-", "•", "1.", "2.", "3.")):
                mapping[src.lower()] = tgt
    return mapping


def _resolve_zh(full: str, abbr: str, zh_lookup: dict[str, str]) -> str | None:
    """Resolve Chinese equivalent for an extracted `(abbr, full)` pair."""
    candidates = [
        abbr.lower(),
        full.lower(),
        re.sub(r"\s*\([^)]*\)\s*", " ", full).strip().lower(),
    ]
    # Try singular form too (e.g. "active distribution networks" -> "active distribution network").
    for c in list(candidates):
        if c.endswith("ies"):
            candidates.append(c[:-3] + "y")
        elif c.endswith("s") and not c.endswith("ss"):
            candidates.append(c[:-1])
        candidates.append(c.replace("-", " "))
        candidates.append(re.sub(r"[/–—]", "-", c))
    for c in candidates:
        if c in zh_lookup:
            return zh_lookup[c]
    return None


def extract_pdf_text_pages(pdf_path: Path | str | None, *, keep_empty=False) -> list[str]:
    """Extract selectable text-layer pages from a digital PDF via pypdfium2 (empty for pure scans)."""
    if pdf_path is None:
        return []
    path = Path(pdf_path)
    if not path.is_file():
        return []
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return []
    pages: list[str] = []
    total_chars = 0
    try:
        with pdfium.PdfDocument(path) as pdf:
            for pi in range(len(pdf)):
                page = pdf[pi]
                try:
                    tp = page.get_textpage()
                    try:
                        txt = tp.get_text_range() or ""
                    finally:
                        tp.close()
                finally:
                    page.close()
                if keep_empty or txt.strip():
                    pages.append(txt)
                    total_chars += len(txt.strip())
    except Exception:
        return []
    # Treat pure-scan PDFs (sparse text layer < 200 chars total) as having no text layer.
    return pages if total_chars >= 200 else []


def extract_recurring_domain_terms(
    pages: list[str],
    prompt_terms: dict[str, str],
    *,
    min_hits: int = 2,
) -> list[tuple[str, str]]:
    """Find built-in engineering terms recurring >= `min_hits` times in `pages`."""
    corpus = "\n".join(p for p in body_pages(pages) if p)
    if not corpus:
        return []
    # Exclude references section when counting body terminology frequency.
    corpus, _ = _split_references_section(corpus)
    found: list[tuple[int, str, str]] = []
    seen_zh: set[str] = set()
    for term, zh in _AUTO_DOMAIN_TERMS:
        low = term.lower()
        if low in prompt_terms or low.replace("-", " ") in prompt_terms:
            continue
        # Match singular or plural (`Bode plot` / `Bode plots`, `inverter` / `inverters`).
        pat = re.escape(term).replace(r"\-", r"[\s\-–—]+").replace(r"\ ", r"[\s\-–—]+")
        hits = len(re.findall(rf"(?<![A-Za-z]){pat}s?(?![A-Za-z])", corpus, re.IGNORECASE))
        if hits >= min_hits:
            if zh in seen_zh:
                continue
            seen_zh.add(zh)
            found.append((hits, term, zh))
    found.sort(key=lambda item: -item[0])
    return [(term, zh) for _hits, term, zh in found]


def build_paper_glossary_block(
    pages: list[str],
    base_prompt: str = "",
    *,
    csv_path: Path | None = None,
    pdf_path: Path | str | None = None,
    max_entries: int = 40,
    max_chars: int = 2400,
    discipline: str = disciplines.DEFAULT,
) -> str:
    """Build a compact per-paper terminology addendum merged with user CSV glossary.

    Uses full-PDF text-layer pre-scan when `pdf_path` has selectable text (so terms defined
    on later pages are known before Page 1 translates), falling back to streaming OCR pages
    for scanned PDFs. Returns an empty string when no paper/CSV terms apply.
    """
    prompt_terms = parse_prompt_glossary(base_prompt)
    # Existing installations' glossary.csv contains electrical terminology.
    # Each other profile gets its own optional file, never a shared fallback.
    if csv_path is not None and discipline != disciplines.DEFAULT:
        if discipline not in disciplines.PROFILES:
            raise ValueError("未知的学科预设。")
        csv_path = Path(csv_path).with_name(f"glossary-{discipline}.csv")
    csv_entries = load_csv_glossary(csv_path)

    pdf_pages = extract_pdf_text_pages(pdf_path)
    # Reset the section cursor between OCR and PDF streams. A bibliography at
    # the end of the OCR stream must never hide the PDF's opening pages.
    scan_pages = list(body_pages(pages)) + list(body_pages(pdf_pages))

    nom_entries = extract_nomenclature_entries(scan_pages)
    inline_entries = extract_inline_definitions(scan_pages)
    # Other profiles carry their own editable terms in the active prompt.
    electrical = discipline == disciplines.DEFAULT
    domain_entries = extract_recurring_domain_terms(scan_pages, prompt_terms, min_hits=2) if electrical else []

    if not (csv_entries or nom_entries or inline_entries or domain_entries):
        return ""

    # Chinese lookup priority: user CSV > user prompt Glossary > built-in EE/academic dict.
    zh_lookup = dict(BUILTIN_ZH_TERMS) if electrical else {}
    zh_lookup.update(prompt_terms)
    for src, tgt in csv_entries:
        zh_lookup[src.lower()] = tgt

    lines: list[str] = []
    emitted: set[str] = set()

    # 1. User CSV entries first (highest priority, override/extend prompt).
    for src, tgt in csv_entries:
        key = src.lower()
        if key in emitted or prompt_terms.get(key) == tgt:
            continue
        emitted.add(key)
        lines.append(f"{src} = {tgt}")

    # 2. Rank paper Nomenclature + inline `(ABBR)` entries by actual occurrence
    #    frequency across the paper (plus bonus for resolved Chinese mappings),
    #    so core domain acronyms like HC, HV, BESS, VRFB, REGC, MiPEDN always fit
    #    within the prompt budget ahead of 1-mention organizational acronyms.
    corpus = "\n".join(p for p in scan_pages if p)
    dedup_paper: list[tuple[str, str]] = []
    seen_paper: set[str] = set(emitted)
    for abbr, full in nom_entries + inline_entries:
        key = abbr.lower()
        if key in seen_paper:
            continue
        seen_paper.add(key)
        dedup_paper.append((abbr, full))

    def _rank_entry(idx_item: tuple[int, tuple[str, str]]) -> tuple[int, int, int]:
        idx, (abbr, full) = idx_item
        zh = _resolve_zh(full, abbr, zh_lookup)
        freq = len(re.findall(r"(?<![A-Za-z0-9])" + re.escape(abbr) + r"(?![A-Za-z0-9])", corpus))
        return (1 if zh else 0, min(freq, 200), -idx)

    ranked = [item for _i, item in sorted(enumerate(dedup_paper), key=_rank_entry, reverse=True)]
    for abbr, full in ranked:
        zh = _resolve_zh(full, abbr, zh_lookup)
        if zh:
            lines.append(f"{abbr} ({full}) = {abbr}（{zh}）")
        else:
            lines.append(f"{abbr} = {abbr} ({full})")
        if len(lines) >= max_entries:
            break

    # 3. Recurring built-in domain terms present in this paper (locks consistent translations
    #    for phrases without parentheses like `grid following inverter`, `Bode plot`, `multi-infeed`).
    for term, zh in domain_entries:
        if len(lines) >= max_entries:
            break
        key = term.lower()
        if key in emitted or key in seen_paper:
            continue
        emitted.add(key)
        lines.append(f"{term} = {zh}")

    if not lines:
        return ""

    header = "\n\nPaper-specific terminology (strictly follow; keep abbreviations unchanged, never misinterpret them):\n"
    selected: list[str] = []
    total = len(header)
    for ln in lines:
        if total + len(ln) + 1 > max_chars:
            break
        selected.append(ln)
        total += len(ln) + 1
    return (header + "\n".join(selected)) if selected else ""


# ---------------------------------------------------------------------------
# 3. Traditional -> Simplified Chinese & Ordinal Cleanup + Untranslated Check
# ---------------------------------------------------------------------------

# Space-separated unambiguous Traditional -> Simplified Chinese pairs (`<trad><simp>`).
# Every token is strictly 2 chars (prevents off-by-one shift errors) and omits
# context-ambiguous 1-to-many characters (e.g. 乾/干, 著/着, 發/发 in surnames).
_TRAD_TO_SIMP_TOKENS = (
    "響响 電电 網网 壓压 頻频 數数 據据 優优 設设 計计 試试 驗验 結结 構构 係系 統统 變变 換换 擬拟 較较 "
    "對对 與与 為为 從从 應应 該该 並并 這这 個个 時时 間间 點点 線线 圖图 區区 過过 際际 實实 現现 顯显 "
    "導导 納纳 離离 雜杂 複复 強强 穩稳 額额 載载 饋馈 諧谐 損损 補补 償偿 調调 節节 開开 關关 斷断 連连 "
    "輸输 進进 運运 動动 態态 靜静 準准 確确 誤误 標标 範范 圍围 參参 條条 規规 則则 組组 織织 論论 證证 "
    "評评 測测 機机 體体 積积 處处 況况 無无 須须 僅仅 會会 將将 於于 後后 備备 製制 號号 單单 雙双 獨独 "
    "異异 擴扩 廣广 義义 約约 邊边 極极 達达 獲获 決决 選选 擇择 別别 類类 種种 層层 級级 維维 階阶 項项 "
    "總总 減减 長长 縮缩 齊齐 寫写 錄录 釋释 譯译 閱阅 讀读 學学 術术 專专 業业 產产 發发 氣气 熱热 風风 "
    "儲储 氫氢 鉛铅 釩钒 鋰锂 鐵铁 陽阳 陰阴 繞绕 陣阵 環环 經经 濟济 歷历 權权 歸归 傳传 遞递 驅驱 負负 "
    "衝冲 擊击 啟启 閉闭 鎖锁 濾滤 輻辐 轉转 軸轴 軌轨 跡迹 疊叠 簡简 難难 靈灵 緩缓 監监 採采 樣样 執执 "
    "貫贯 徹彻 嚴严 審审 稱称 謂谓 語语 詞词 題题 頁页 順顺 領领 預预 顧顾 顆颗 顏颜 願愿 顛颠 飛飞 餘余 "
    "飾饰 魯鲁 黨党 齡龄 龍龙 龜龟 雲云 霧雾 頂顶 頑顽 頓顿 頗颇 駐驻 魚鱼 鳥鸟 黃黄 齒齿 萬万 叢丛 東东 "
    "絲丝 丟丢 兩两 喪丧 臨临 麗丽 舉举 烏乌 樂乐 喬乔 習习 鄉乡 書书 買买 亂乱 爭争 虧亏 亞亚 畝亩 親亲 "
    "億亿 侖仑 倉仓 儀仪 們们 價价 眾众 傘伞 偉伟 傷伤 倫伦 偽伪 佇伫 側侧 偵侦 兒儿 蘭兰 興兴 茲兹 養养 "
    "獸兽 內内 岡冈 冊册 軍军 農农 馮冯 凍冻 淨净 涼凉 湊凑 凜凛 幾几 鳳凤 憑凭 凱凯 鑿凿 劉刘 剛刚 創创 "
    "刪删 劑剂 剝剥 劇剧 勸劝 辦办 務务 勵励 勁劲 勞劳 勢势 勳勋 勻匀 匯汇 匱匮 醫医 華华 協协 賣卖 衛卫 "
    "卻却 廠厂 廳厅 厭厌 廁厕 廂厢 廈厦 廚厨 縣县 敘叙 葉叶 嘆叹 噸吨 聽听 員员 詠咏 喚唤 噴喷 嘗尝 囑嘱 "
    "國国 圓圆 團团 園园 聖圣 堅坚 壇坛 場场 塊块 報报 塗涂 塵尘 墊垫 墜坠 墮堕 墳坟 牆墙 墾垦 壘垒 壞坏 "
    "壟垄 壯壮 壺壶 壽寿 夠够 夢梦 夾夹 奪夺 奮奋 獎奖 奧奥 婦妇 媽妈 娛娱 嬌娇 孫孙 孿孪 寧宁 寬宽 寵宠 "
    "寶宝 尋寻 屆届 屬属 島岛 峽峡 嶺岭 嶽岳 巔巅 幣币 帥帅 師师 帳帐 帶带 幀帧 幫帮 庫库 龐庞 廢废 棄弃 "
    "張张 彈弹 彎弯 彙汇 彥彦 徑径 復复 徵征 憶忆 憂忧 懷怀 憤愤 憲宪 憊惫 懇恳 懲惩 懶懒 懸悬 懼惧 戀恋 "
    "戲戏 戰战 戶户 掃扫 揚扬 擾扰 撫抚 拋抛 擬拟 攏拢 揀拣 擁拥 攔拦 擰拧 撥拨 搶抢 攜携 攝摄 擺摆 搖摇 "
    "攤摊 撐撑 撲扑 撈捞 掛挂 搗捣 敵敌 斂敛 斃毙 晉晋 晝昼 暈晕 暉晖 暫暂 曆历 曉晓 曖暧 曠旷 朧胧 來来 "
    "楊杨 傑杰 槍枪 楓枫 櫃柜 檸柠 棧栈 棟栋 欄栏 樹树 棲栖 檢检 橢椭 樓楼 樞枢 樸朴 樺桦 橋桥 橫横 檔档 "
    "檜桧 歡欢 歐欧 殘残 殼壳 毀毁 畢毕 漢汉 溝沟 澤泽 潔洁 淺浅 瀏浏 渾浑 濃浓 湧涌 淹淹 淵渊 漸渐 漁渔 "
    "滲渗 溫温 灣湾 濕湿 潰溃 濫滥 濱滨 灘滩 滾滚 滿满 漲涨 潛潜 潤润 澀涩 澆浇 濁浊 濤涛 濺溅 瀉泻 瀕濒 "
    "瀝沥 瀟潇 災灾 烴烃 煉炼 煙烟 煥焕 煩烦 煬炀 營营 燦灿 燭烛 爐炉 爛烂 愛爱 爺爷 爾尔 牘牍 牽牵 狀状 "
    "猶犹 狹狭 狽狈 獵猎 獅狮 獄狱 獻献 瑣琐 瑤瑶 瑪玛 畫画 暢畅 疇畴 療疗 瘧疟 瘍疡 瘋疯 瘓痪 癱瘫 皚皑 "
    "皺皱 盤盘 盧卢 盪荡 睜睁 瞼睑 矯矫 礦矿 碼码 磚砖 礎础 礙碍 禮礼 祿禄 禪禅 禍祸 禦御 稅税 稟禀 穀谷 "
    "穎颖 穗穗 穢秽 窮穷 窯窑 窺窥 竄窜 竅窍 竇窦 競竞 筆笔 筍笋 篩筛 箏筝 籌筹 簽签 築筑 篤笃 籠笼 籤签 "
    "籃篮 糧粮 糾纠 紀纪 紅红 紋纹 紐纽 純纯 紙纸 紛纷 緊紧 細细 紳绅 紹绍 終终 絕绝 絡络 給给 絨绒 絳绛 "
    "繪绘 繼继 績绩 緒绪 續续 綺绮 綽绰 繩绳 綿绵 繃绷 綜综 綠绿 綴缀 綱纲 綸纶 綻绽 練练 編编 緬缅 緯纬 "
    "緣缘 縛缚 縫缝 縱纵 繆缪 繳缴 纏缠 纜缆 纖纤 羅罗 罰罚 罷罢 罵骂 羈羁 羨羡 翹翘 聯联 聰聪 聲声 聳耸 "
    "職职 聾聋 肅肃 脈脉 腳脚 脫脱 脹胀 腎肾 腦脑 腫肿 腸肠 膚肤 膠胶 膩腻 膽胆 臉脸 膿脓 臟脏 臥卧 臺台 "
    "舊旧 艦舰 艙舱 艱艰 艷艳 藝艺 蒼苍 蘇苏 莖茎 莊庄 萊莱 葦苇 蔥葱 蒂蒂 蓋盖 藍蓝 蓮莲 蔭荫 蔗蔗 蕭萧 "
    "薦荐 薩萨 藥药 蘆芦 蘋苹 虛虚 虜虏 蟲虫 蠟蜡 螢萤 螺螺 蟻蚁 蠅蝇 裝装 裡里 襲袭 覆覆 見见 視视 覽览 "
    "覺觉 觀观 觸触 訂订 認认 討讨 讓让 訓训 議议 訊讯 記记 講讲 諱讳 訝讶 許许 訛讹 訟讼 諷讽 訪访 訣诀 "
    "詛诅 識识 詐诈 訴诉 診诊 詩诗 誠诚 話话 誕诞 詢询 詳详 誘诱 誨诲 說说 誦诵 請请 諸诸 諾诺 課课 誰谁 "
    "諒谅 談谈 誼谊 謀谋 諜谍 謊谎 諮咨 謎谜 謝谢 謠谣 謙谦 謹谨 謬谬 譚谭 譜谱 護护 譽誉 讚赞 豈岂 豐丰 "
    "貝贝 貞贞 財财 貢贡 貧贫 貨货 販贩 貪贪 責责 貯贮 貴贵 貸贷 費费 貼贴 貽贻 貿贸 賀贺 資资 賈贾 賦赋 "
    "質质 賬账 賭赌 賴赖 賺赚 賽赛 贈赠 贏赢 趕赶 趨趋 踐践 躍跃 車车 軒轩 軟软 輔辅 輕轻 輛辆 輝辉 輩辈 "
    "輪轮 輯辑 轟轰 辨辨 辯辩 辭辞 違违 遲迟 遜逊 遞递 週周 適适 遮遮 遷迁 遺遗 遼辽 邁迈 還还 邏逻 郵邮 "
    "鄰邻 鄭郑 醜丑 醬酱 釀酿 釐厘 針针 釘钉 釣钓 鈣钙 鈍钝 鈔钞 鐘钟 鈉钠 鋼钢 鑰钥 欽钦 鈞钧 鉤钩 鈕钮 "
    "錢钱 鉗钳 鑽钻 鉀钾 鉑铂 鈴铃 銀银 銅铜 鋁铝 銘铭 銷销 鍋锅 鋒锋 鋅锌 銳锐 錯错 錨锚 錫锡 錦锦 鍵键 "
    "鍛锻 鍍镀 鎮镇 鏡镜 鏈链 鑄铸 鑑鉴 門门 閃闪 問问 悶闷 聞闻 閣阁 閥阀 闡阐 際际 陸陆 陳陈 陝陕 陵陵 "
    "險险 隱隐 隸隶 隻只 雞鸡 靈灵 鞏巩 韋韦 韌韧 韓韩 韻韵 頃顷 頒颁 頌颂 頸颈 飄飘 飢饥 飯饭 飲饮 飽饱 "
    "飼饲 餅饼 餐餐 館馆 馬马 駁驳 駛驶 駝驼 駕驾 驕骄 驚惊 驟骤 髮发 鬥斗 鬧闹 鬱郁 鮮鲜 鳴鸣 鴨鸭 鴻鸿 "
    "鵝鹅 鶴鹤 鷹鹰 鹼碱 鹽盐 麥麦 麵面 默默 "
    # High-frequency unambiguous gaps (當/雖/麼/嗎/劃/誌/淚 ...) and common variants.
    "當当 歲岁 盡尽 儘尽 嗎吗 裏里 繫系 鍾钟 淚泪 嚇吓 嘔呕 噓嘘 誌志 劃划 雖虽 麼么 囉啰 "
    "夥伙 鬆松 薑姜 祕秘 妳你 牠它 祂他 纔才 嚮向 巖岩 峯峰 羣群 牀床 竈灶 粧妆 綉绣 嫺娴 汙污 洩泄 溼湿 牴抵 眞真 竝并 紮扎 綑捆 縐皱 繮缰 罈坛 翫玩 聶聂 舖铺 蓆席 蔴麻 蕋蕊 蘂蕊 虯虬 蠶蚕 衊蔑 覓觅 豔艳 貍狸 賸剩 蹟迹 輒辄 轄辖 鈎钩 鉅巨 鋭锐 鍼针 鎔熔 鎗枪 鏽锈 閒闲 闆板 陞升 隄堤 雋隽 靑青 顎颚 颯飒 颳刮 颶飓 颼飕 頰颊 頹颓 顫颤 顱颅 顴颧 餌饵 饑饥 駡骂 騷骚 骯肮 髏髅 鬍胡 鬚须 魘魇 鯉鲤 鰐鳄 鯨鲸 鯊鲨 鱗鳞 鴉鸦 鵡鹉 鵲鹊 鵬鹏 鷗鸥 鸚鹦 鴿鸽 鷺鹭 鳶鸢 麪面 黴霉 齋斋 齣出 颱台 檯台 嘯啸 囂嚣 囪囱 壩坝 "
    "驢驴 駿骏 馳驰 駭骇 騎骑 騙骗 騾骡 驀蓦 驛驿 駱骆 鯽鲫"
)


def _build_t2s_table() -> dict[int, int]:
    tbl: dict[int, int] = {}
    for tok in _TRAD_TO_SIMP_TOKENS.split():
        if len(tok) == 2 and tok[0] != tok[1]:
            tbl[ord(tok[0])] = ord(tok[1])
    return tbl


_T2S_TABLE = _build_t2s_table()
_ORDINAL_LEAK_RE = re.compile(r"第\s*([ijkmnqt])\s*-?\s*th(?=\s|[^A-Za-z0-9_]|$)")
_ORDINAL_TOKEN_PAT = r"(?:\$(?!\$)[^$\n]{1,32}\$|\\\([^)\n]{1,32}\\\)|⟦X\d{1,8}⟧)"
_ORDINAL_STAGE_NOUN_RE = re.compile(
    r"^(?:时段|时刻|时间步|区间|阶段|周期|步|次|代|轮|层|阶|项|节|章)"
)
_ORDINAL_HAS_CLASSIFIER_RE = re.compile(
    r"^(?:个|台|条|支|路|相|次|步|层|阶|项|代|轮|段|节|章|时段|时刻|时间步|区间|阶段|周期)"
)
_ORDINAL_FOLLOW_PAT = r"(?:[\u4e00-\u9fff]|⟦X\d{1,8}⟧|[A-Z]{2,}[A-Za-z0-9-]*)"
_MATH_ORDINAL_IN_RE = re.compile(
    rf"在\s*({_ORDINAL_TOKEN_PAT})\s*-\s*(?:th|st|nd|rd)\s*(?={_ORDINAL_FOLLOW_PAT})",
    re.IGNORECASE,
)
_MATH_ORDINAL_DI_RE = re.compile(
    rf"第\s*({_ORDINAL_TOKEN_PAT})\s*-?\s*(?:th|st|nd|rd)\s*(?={_ORDINAL_FOLLOW_PAT})",
    re.IGNORECASE,
)
_MATH_ORDINAL_BARE_RE = re.compile(
    rf"(?<![第A-Za-z0-9])({_ORDINAL_TOKEN_PAT})\s*-\s*(?:th|st|nd|rd)\s*(?={_ORDINAL_FOLLOW_PAT})",
    re.IGNORECASE,
)
_MATH_ORDINAL_LEAK_DETECT_RE = re.compile(
    rf"({_ORDINAL_TOKEN_PAT})\s*-\s*(?:th|st|nd|rd)(?=\s*(?:[\u4e00-\u9fff]|[A-Z]{{2,}}[A-Za-z0-9-]*\s*[\u4e00-\u9fff]))",
    re.IGNORECASE,
)


def _map_non_reference_sections(md: str, fn) -> str:
    """Apply `fn` to all non-bibliography sections (resuming cleanly on Appendix / Biographies)."""
    state = SimpleNamespace(skip_references=True, in_references=False, fence=None)
    out: list[str] = []
    for in_refs, chunk in sections(state, md):
        out.append(chunk if (in_refs or not chunk) else fn(chunk))
    return "".join(out)


def _apply_outside_protected(md: str, transform) -> str:
    """Apply `transform(segment)` only to Chinese prose outside code, math, HTML tags, URLs, and References."""
    if not md or not _CJK_RE.search(md):
        return md

    protected_re = re.compile(
        r"(```[\s\S]*?```|~~~[\s\S]*?~~~|`[^`\n]+`"
        r"|\$\$[\s\S]*?\$\$|\\\[[\s\S]*?\\\]|\$[^$\n]+\$|\\\([^)\n]+\\\)"
        r"|</?[A-Za-z][A-Za-z0-9]*(?:\s+[^<>\n]*)?>"
        r"|(?:https?://|www\.|doi:)\S+)",
        re.IGNORECASE,
    )

    def _transform_chunk(chunk: str) -> str:
        if not _CJK_RE.search(chunk):
            return chunk
        parts = protected_re.split(chunk)
        for idx in range(0, len(parts), 2):
            if parts[idx]:
                parts[idx] = transform(parts[idx])
        return "".join(parts)

    return _map_non_reference_sections(md, _transform_chunk)


def to_simplified_chinese(md: str) -> str:
    """Convert stray Traditional Chinese characters in translated prose to Simplified Chinese."""
    if not md or not _CJK_RE.search(md):
        return md
    return _apply_outside_protected(md, lambda seg: seg.translate(_T2S_TABLE))


def _rewrite_math_ordinals(seg: str) -> str:
    def _trail_space(after: str) -> str:
        return " " if (after and not re.match(r"[\u4e00-\u9fff]", after)) else ""

    def _rep_in(m: re.Match) -> str:
        after = seg[m.end():].lstrip()
        # A classifier/stage noun already present after the ordinal (e.g.
        # "个时段") must not get a second "个".
        if _ORDINAL_STAGE_NOUN_RE.match(after) or _ORDINAL_HAS_CLASSIFIER_RE.match(after):
            unit = ""
        else:
            unit = "个"
        return f"在第 {m.group(1)} {unit}".rstrip() + (" " if not unit else _trail_space(after))

    def _rep_di(m: re.Match) -> str:
        after = seg[m.end():].lstrip()
        if _ORDINAL_HAS_CLASSIFIER_RE.match(after):
            return f"第 {m.group(1)} "
        return f"第 {m.group(1)} 个" + _trail_space(after)

    def _rep_bare(m: re.Match) -> str:
        after = seg[m.end():].lstrip()
        if not re.match(r"[\u4e00-\u9fff]", after):
            # When followed by an acronym or inline marker (e.g. `$k$-th EV` or
            # `⟦X1⟧-th ⟦X2⟧`), require Chinese context on the same sentence so
            # untouched pure-English fallback sentences stay verbatim.
            clause_before = re.split(r"[\r\n.!?。！？]", seg[:m.start()])[-1]
            after_label = re.sub(r"^(?:⟦X\d{1,8}⟧|[A-Z]{2,}[A-Za-z0-9-]*)s?[ \t]*", "", after)
            if not (_CJK_RE.search(clause_before) or re.match(r"[\u4e00-\u9fff，。；：、）)]", after_label)):
                return m.group(0)
        if _ORDINAL_HAS_CLASSIFIER_RE.match(after):
            return f"第 {m.group(1)} "
        return f"第 {m.group(1)} 个" + _trail_space(after)

    seg = _MATH_ORDINAL_IN_RE.sub(_rep_in, seg)
    seg = _MATH_ORDINAL_DI_RE.sub(_rep_di, seg)
    seg = _MATH_ORDINAL_BARE_RE.sub(_rep_bare, seg)
    seg = re.sub(r"([\u4e00-\u9fff])[ \t]+(?=第\s*(?:\$|\\\(|⟦X))", r"\1", seg)
    return seg


def normalize_zh_ordinals(md: str) -> str:
    """Fix untranslated English ordinal fragments inside Chinese prose (e.g. `第 ith REGC`, `在$t$-th时段`)."""
    if not md or not _CJK_RE.search(md) or not re.search(r"(?:th|st|nd|rd)", md, re.IGNORECASE):
        return md
    non_inline_math_re = re.compile(
        r"(```[\s\S]*?```|~~~[\s\S]*?~~~|`[^`\n]+`"
        r"|\$\$[\s\S]*?\$\$|\\\[[\s\S]*?\\\]"
        r"|</?[A-Za-z][A-Za-z0-9]*(?:\s+[^<>\n]*)?>"
        r"|(?:https?://|www\.|doi:)\S+)",
        re.IGNORECASE,
    )

    def _rewrite_chunk(chunk: str) -> str:
        if not _CJK_RE.search(chunk):
            return chunk
        parts = non_inline_math_re.split(chunk)
        for idx in range(0, len(parts), 2):
            if parts[idx]:
                parts[idx] = _rewrite_math_ordinals(parts[idx])
        return "".join(parts)

    rebuilt = _map_non_reference_sections(md, _rewrite_chunk)
    # Pass 2: Rewrite bare `第 ith` outside inline math as well.
    if "第" in rebuilt and "th" in rebuilt:
        def _fix_bare_ith(seg: str) -> str:
            def _sub(m: re.Match) -> str:
                after = seg[m.end():].lstrip()
                return f"第 ${m.group(1)}$ " if _ORDINAL_HAS_CLASSIFIER_RE.match(after) else f"第 ${m.group(1)}$ 个"
            return _ORDINAL_LEAK_RE.sub(_sub, seg)
        rebuilt = _apply_outside_protected(rebuilt, _fix_bare_ith)
    return rebuilt


# Lowercase tokens that legitimately appear untranslated inside Chinese academic text.
_LATIN_BOUNDARY = r"A-Za-z\u00C0-\u024F\u1E00-\u1EFF\u0300-\u036F"
_SHORT_FRAGMENT = re.compile(
    r"(?<![" + _LATIN_BOUNDARY + r"0-9_./\\-])(?:ahead|wind|grid|power|loss|bus|load|cost|peak|flow|model|time|data|case|rate|phase|unit|value|level|limit)(?![" + _LATIN_BOUNDARY + r"0-9_./\\-])"
)


_DEFAULT_ELEC_TERM_FIXES = None


def refine_translation(source, target, saved, *, electrical=True, term_fixes=None):
    """Correct local, source-confirmed mistranslations before restoring protected spans.

    Both arguments are one aligned segment. Never edit the contents of a marker
    or infer the direction of a comparison from a translated number alone.
    """
    global _DEFAULT_ELEC_TERM_FIXES
    if term_fixes is None:
        if electrical:
            if _DEFAULT_ELEC_TERM_FIXES is None:
                _DEFAULT_ELEC_TERM_FIXES = disciplines.parse_term_fixes(
                    disciplines.PROFILES[disciplines.DEFAULT].term_fixes)
            term_fixes = _DEFAULT_ELEC_TERM_FIXES
        else:
            term_fixes = ()
    # Profile-owned, source-confirmed code-switch/terminology completions run
    # before the CJK early return (e.g. a heading retained as "B. FACTS").
    target = disciplines.apply_term_fixes(source, target, term_fixes)
    if not _CJK_RE.search(target) and "V2G" not in target:
        return target
    def literal(marker):
        index = int(marker[2:-1])
        return saved[index] if index < len(saved) else ""

    # "$k$-th EV" may lose both "-th" and 第, turning an index into a
    # count. Require the exact index/noun pair from the source, not just 个.
    for index, noun in re.findall(r"(⟦X\d+⟧)\s*-\s*(?:th|st|nd|rd)\s+(⟦X\d+⟧)", source):
        if not re.fullmatch(r"\$\s*[a-zA-Z]\s*\$|\\\(\s*[a-zA-Z]\s*\\\)", literal(index)):
            continue
        if not re.fullmatch(r"[A-Z][A-Za-z0-9-]*", literal(noun)):
            continue
        target = re.sub(rf"(第\s*)?{re.escape(index)}\s*个\s*{re.escape(noun)}",
                        f"第 {index} 个 {noun}", target)

    if electrical:
        target = _electrical_corrections(source, target, literal)
    # Publisher section labels that are common to all disciplines.
    if re.match(r"(?i)^\s*#{1,6}\s+nomenclature\s*$", source):
        target = re.sub(r"^(\s*#{1,6}\s+).*$", r"\1术语表", target)
    # The small model sometimes leaves citation shorthand "ref. [15]" inside
    # Chinese even when the English source only had "[15]". Finish it as an
    # ordinary Chinese citation label; require an immediately following number.
    target = re.sub(r"(?<![A-Za-z])[Rr]efs?\.?(?![A-Za-z])\s*(?=(?:[\[\(（]\s*\d|⟦X\d+⟧))",
                    "参考文献", target)
    # The small model occasionally leaves only the noun "services" in an
    # otherwise complete Chinese sentence. The source confirms the ordinary
    # English plural noun, so finish that code-switch deterministically rather
    # than retaining mixed-language output.
    if re.search(r"\bservices?\b", source, re.I):
        target = re.sub(r"(?<![A-Za-z])services?(?![A-Za-z])", "服务", target, flags=re.I)
    # Ordinary academic words occasionally left as English code-switches.
    if re.search(r"(?i)(?<![A-Za-z])uncertainty(?![A-Za-z])", source):
        target = re.sub(r"(?i)[ \t]*(?<![A-Za-z])uncertainty(?![A-Za-z])[ \t]*", "不确定性", target)
    if re.search(r"(?i)(?<![A-Za-z])epsilon(?![A-Za-z])", source):
        target = re.sub(r"(?i)[ \t]*(?<![A-Za-z])epsilon(?![A-Za-z])[ \t]*", "ε", target)
    if re.search(r"(?i)(?<![A-Za-z])comparatively(?![A-Za-z])", source):
        target = re.sub(r"(?i)[ \t]*(?<![A-Za-z])comparatively(?![A-Za-z])[ \t]*", "比较", target)
    if re.search(r"(?i)\bslime\s+mou?ld\b", source):
        target = re.sub(r"(?i)\s*slime\s+mou?ld\s*", "黏菌", target)
    # An incomplete scanned nomenclature cell: the model sometimes echoes
    # this short English fragment, which then fails the short-text check.
    if "Fundamental order nominal apparent power of the loads at" in source:
        target = target.replace(
            "Fundamental order nominal apparent power of the loads at", "负荷的基波额定视在功率")
    for m in re.finditer(r"\bCorrespondence:\s*([A-Z][\w'-]+(?: [A-Z][\w'-]+){1,4})\s*\(([^()\s]+@[^()\s]+)\)",source):
        mail = re.escape(m[2])
        target=re.sub(rf"((?:通讯|通信)作者[：:]\s*)[\u4e00-\u9fff·]{{2,12}}(?=\s*[（(]{mail}[）)])",
                      lambda hit:hit[1]+m[1],target)
    # Match the original, uniquely indexed percentage, not a nearby amount.
    for m in re.finditer(r"\b(up to|at most|at least|less than|more than)\s+(⟦X\d+⟧)",source,re.I):
        phrase, mark = m[1].lower(), m[2]
        if not re.fullmatch(r"[0-9. ,]+[%％]",literal(mark)) or target.count(mark)!=1:
            continue
        before,after=target.split(mark)
        qualifier=re.split("[，。；：（(]",before)[-1][-28:]
        if re.search(r"至多|高达|最[高多]|至高|上限|可达|不超|不高于|低于|小于|少于|超过|以上|至少|最低|大于|高于|不少于|[<>≤≥]",qualifier):
            continue
        if re.match(r"\s*(?:以上|以下|以内|之内|以[上下])",after):
            continue
        if phrase in ("up to","at most") and re.search(r"(?:占|为)[^。；，,（）()⟦⟧]{0,14}$",qualifier):
            before=re.sub(r"(?:占|为)(?=[^。；，,（）()⟦⟧]{0,14}$)",lambda v:"最高"+v[0],before,count=1)
            target=before+mark+after
        elif re.search(r"(?:占|占比为|比例为|增幅为|降幅为)\s*$",before):
            word={"at least":"至少","less than":"不足","more than":"超过"}.get(phrase)
            if word:
                target=before+word+mark+after
    for m in re.finditer(r"(⟦X\d+⟧)\s+of\s+(?:the\s+)?(?:Monte[- ]Carlo\s+)?(?:reali[sz]ations|cases|scenarios|samples)\b",source,re.I):
        if literal(m[1]).endswith(("%","％")):
            target = target.replace(m[1]+"个",m[1]+"的")
    return target


def finish_translation_terms(target, term_fixes=()):
    """Final citation-shorthand cleanup only; never run term fixes on restored content."""
    if not isinstance(target, str) or not target:
        return target
    # Rescued/whole-page paths can bypass per-line refinement; only touch a
    # citation shorthand when adjacent to Chinese or an already-Chinese list.
    return re.sub(
        r"(?<![A-Za-z])[Rr]efs?\.?(?![A-Za-z])\s*(?=(?:[\[\(（]\s*\d|⟦X\d+⟧))",
        "参考文献", target)


def _electrical_corrections(source, target, literal):
    # A caption naming exactly one inverter control mode must not reverse it.
    modes = set(m.lower() for m in re.findall(r"\bgrid[-\s]+(following|forming)\s+inverters?\b", source, re.I))
    if len(modes) == 1 and len(source) < 160 and re.search(r"\bparameters?\s+of\b", source, re.I):
        mode = "跟网型" if "following" in modes else "构网型"
        target = re.sub(r"(?:并网|跟网|构网|电网跟随|电网形成|跟随电网|成网)(?:型|式)?(?=逆变器)", mode, target)
    # Limit residual-word repairs to an aligned, unprotected phrase and an
    # unambiguous source collocation. No substitutions in code or formulae.
    if re.search(r"\b(?:parameter|inverter|network|system)\s+configurations?\b", source, re.I):
        target = re.sub(r"(?<![A-Za-z0-9_])configurations?(?![A-Za-z0-9_])", "配置", target, flags=re.I)
    if re.search(r"\b(?:parameter|data|signal)\s+acquisition\b", source, re.I):
        target = re.sub(r"(?<![A-Za-z0-9_])acquisition(?![A-Za-z0-9_])", "采集", target, flags=re.I)
    if re.search(r"\b(?:tested|forecast|spatial|temporal)\s+autocorrelations?\b", source, re.I):
        target = re.sub(r"(?<![A-Za-z0-9_])autocorrelations?(?![A-Za-z0-9_])", "自相关", target, flags=re.I)
    if re.search(r"\benergy bounds?\b",source,re.I):
        target = re.sub(r"能源(?=约束|上下限|界限)", "能量", target)
    if re.search(r"\bday[-‐‑– ]ahead\b",source,re.I):
        target = re.sub(r"(?:日\s*[-‐‑–]?\s*ahead|(?<![A-Za-z])day[-‐‑– ]ahead)(?![A-Za-z])", "日前",target,flags=re.I)
        target = re.sub(r"日前[ \t]+(?=[\u4e00-\u9fff])","日前",target)
    # Restore missing acronyms only where the Chinese expansion is unambiguous.
    # Never guess the characters in a romanized author's name.
    if re.search(r"\bNWP\b",source) and "NWP" not in target and "数值天气预报" in target:
        if re.search(r"\bnumerical weather prediction\s*\(NWP\)",source,re.I):
            target=target.replace("数值天气预报","数值天气预报（NWP）",1)
        elif len(re.findall(r"\bNWP\b",source))==target.count("数值天气预报"):
            target=target.replace("数值天气预报","NWP")
    if re.search(r"\bbus[-‐‑–]?\s+(?:or|and)\s+feeder[-‐‑– ]level\b",source,re.I):
        target = re.sub(r"馈线(?:级)?\s*(或|和|与)\s*馈线级",r"母线级\1馈线级",target)
    if re.search(r"\btechnology-aware\b[^.]{0,80}\b(?:planning|model|framework)\b",source,re.I):
        target=target.replace("具备技术意识","考虑了不同技术的差异")
    # A percentage gain is relative to a baseline, not a comparison between
    # the numeric percentage and a dimensional quantity. Retain marker order.
    for m in re.finditer(r"\bgain\s+(⟦X\d+⟧)\s+over\s+(⟦X\d+⟧)",source,re.I):
        if "%" in literal(m[1]) and "%" not in literal(m[2]) and "=" in literal(m[2]):
            target=re.sub(rf"增益\s*{m[1]}\s*超过\s*{m[2]}",f"增益为 {m[1]}，对应的基准为 {m[2]}",target)
    for m in re.finditer(r"\bnoise up to\s+(⟦X\d+⟧)",source,re.I):
        if "%" in literal(m[1]):
            target=re.sub(rf"噪声在\s*{m[1]}\s*之前",f"噪声水平最高为 {m[1]} 时",target)
    if re.search(r"\bbalance[- ]of[- ]plant\b",source,re.I):
        target = target.replace("厂内平衡","配套设施").replace("电厂平衡","电厂配套设施")
    if re.search(r"\breali[sz]ations\b",source,re.I) and re.search(r"\b(?:Monte[- ]Carlo|simulations?|autocorrelations?)\b",source,re.I):
        if not re.search(r"\b(?:measured|observed|measurements?)\b",source,re.I):
            target = re.sub(r"实测值(?=保持|保留|仍|具有|中|均)", "模拟结果",target)
    for title in re.finditer(r"\bGlobal Energy Review (\d{4})\b",source):
        year=title[1]
        target=re.sub(rf"《{year}年?全球能源展望》",f"《{year} 年全球能源回顾》",target)
    for m in re.finditer(r"(⟦X\d+⟧)\s+Oberrhein\b",source):
        if literal(m[1])=="MV":
            target = re.sub(m[1]+r"\s*(?:上莱茵河流域|上莱茵河(?:地区)?|上莱茵|上?奥伯莱因|上?奥伯莱茵|Oberrhein)",m[1]+" Oberrhein",target)
    if re.search(r"\bcampaign[- ]median\b",source,re.I):
        target = re.sub(r"试验中位(?:处|(?=结果))","试验中位数",target)
    for m in re.finditer(r"\bVehicle[- ]to[- ]Grid\s*\((⟦X\d+⟧)\)",source,re.I):
        if literal(m[1])=="V2G":
            target = re.sub(r"(?<![A-Za-z0-9])V2G\s*([（(]\s*"+m[1]+r"\s*[）)])",r"车辆向电网送电\1",target)
    # Distribution-network "export" is power sent to the grid, never trade exports.
    power_context = re.search(
        r"\b(?:power|energy|electricity|grid|network|networks|DNSP|CES|prosumers?|"
        r"limits?|feeder|inverter|voltage|current|PV|DERs?|BESS|OPF|OV|thermal|lines?)\b",
        source, re.I)
    if power_context and re.search(r"\bexport(?:s|ed|ing)?\b", source, re.I):
        for wrong, right in (("出口限制", "外送功率限制"), ("出口限值", "外送功率限值"),
                             ("出口限额", "外送功率限额"), ("出口上限", "外送功率上限"),
                             ("出口功率", "外送功率"), ("出口电力", "外送电力"),
                             ("出口电量", "外送电量")):
            target = target.replace(wrong, right)
    if power_context and re.search(r"\bimport(?:s|ed|ing)?\b", source, re.I):
        target = target.replace("进口电力", "输入电力").replace("进口功率", "输入功率")
    # "Unleased CES capacity" is capacity not rented by prosumers.
    if re.search(r"\bunleased\b", source, re.I):
        target = target.replace("未释放", "未出租").replace("未开放", "未出租")
    if power_context and re.search(r"\bcongestion\b", source, re.I):
        target = target.replace("拥堵", "阻塞")
    if re.search(r"\bprosumers?\b", source, re.I):
        target = re.sub(r"(?<![A-Za-z])prosumers?(?![A-Za-z])", "产消者", target, flags=re.I)
    # The small model sometimes code-switches an English technical noun into
    # otherwise fluent Chinese. When the source confirms the term, finish the
    # translation deterministically after the targeted retry.
    if re.search(r"\bpassive filters?\b", source, re.I):
        target = re.sub(r"无\s*passive\s+filters?", "未采用无源滤波器", target, flags=re.I)
        target = re.sub(r"\bpassive\s+filters?\b", "无源滤波器", target, flags=re.I)
    if re.search(r"\bconditioners?\b", source, re.I):
        target = re.sub(r"有功功率\s*conditioners?", "有功功率调节器", target, flags=re.I)
        target = re.sub(r"电能质量\s*conditioners?", "电能质量治理装置", target, flags=re.I)
        target = re.sub(r"\bconditioners?\b", "调节装置", target, flags=re.I)
    if re.search(r"\bunintended\b", source, re.I):
        target = re.sub(r"\s*\bunintended\b\s*", "非预期", target, flags=re.I)
    if re.search(r"\bconditioning\b", source, re.I):
        target = re.sub(r"\s*\bconditioning\b\s*", "调节", target, flags=re.I)
    if re.search(r"\bfeeders?\b", source, re.I):
        target = re.sub(r"\s*(?<![A-Za-z0-9_])feeders?(?![A-Za-z0-9_])\s*", "馈线", target, flags=re.I)
    bus_indices = set(re.findall(r"\b(?:bus(?:es)?|nodes?)\s+(⟦X\d+⟧)", source, re.I))
    if bus_indices:
        _single_var_math = re.compile(r"^(?:\$|\\\()\s*[A-Za-z](?:_(?:\{[^{}]+\}|[A-Za-z0-9]))?\s*(?:\$|\\\))$")

        def _strip_dup_bus_idx(m):
            letter, mk = m.group(1), m.group(2)
            if (mk in bus_indices and _single_var_math.fullmatch(literal(mk).strip())
                    and not re.search(rf"(?<![A-Za-z0-9_]){re.escape(letter)}\s*{re.escape(mk)}", source)):
                return mk
            return m.group(0)

        def _strip_dup_bus_idx_after(m):
            noun, letter, mk = m.group(1), m.group(2), m.group(3)
            if (mk in bus_indices and _single_var_math.fullmatch(literal(mk).strip())
                    and not re.search(rf"(?<![A-Za-z0-9_]){re.escape(letter)}\s*{re.escape(mk)}", source)):
                return f"{noun} {mk}"
            return m.group(0)

        target = re.sub(
            r"(?<![A-Za-z0-9_\\$])([a-z])[ \t]*(⟦X\d+⟧)(?=[ \t]*(?:母线|节点))",
            _strip_dup_bus_idx,
            target,
        )
        target = re.sub(
            r"(母线|节点)[ \t]*([a-z])[ \t]+(⟦X\d+⟧)(?![A-Za-z0-9_])",
            _strip_dup_bus_idx_after,
            target,
        )
    if re.search(r"\bbus(?:es)?\b", source, re.I):
        target = re.sub(r"\bbus\s+([a-z])\)", r"母线\1）", target, flags=re.I)
        target = re.sub(r"\bbus\s+([a-z])\b", r"母线\1", target, flags=re.I)
        target = re.sub(r"\bbus\s+(\d+)\b", r"母线\1", target, flags=re.I)
        target = re.sub(r"\bbus\b", "母线", target, flags=re.I)
    if re.search(r"\bleaf\b", source, re.I):
        target = re.sub(r"\bleaf\s+([a-z])\b", r"叶节点\1", target)
        target = re.sub(r"\bleaf\b", "叶节点", target)
    if re.search(r"\bvoltage\b", source, re.I):
        target = re.sub(r"\s*(?<![A-Za-z])voltage(?![A-Za-z])\s*", "电压", target, flags=re.I)
    if re.search(r"\bon[- ]?load tap changer\b", source, re.I):
        target = re.sub(r"\bon[- ]?load tap changer\b", "有载调压分接开关", target, flags=re.I)
    if re.search(r"\blocational hosting capacity increase\b", source, re.I):
        target = re.sub(r"\blocational hosting capacity increase\b", "位置性承载力增量", target, flags=re.I)
    if re.search(r"\bEquilibrium optimizer\b", source, re.I):
        target = re.sub(r"(?<![A-Za-z])Equilibrium\s+optimizer(?![A-Za-z])", "平衡优化器", target, flags=re.I)
    if re.search(r"\bParticle swarm algorithm\b", source, re.I):
        target = re.sub(r"(?<![A-Za-z])Particle\s+swarm\s+algorithm(?![A-Za-z])", "粒子群算法", target, flags=re.I)
    if re.search(r"\bSlime mould algorithm\b", source, re.I):
        target = re.sub(r"(?<![A-Za-z])Slime\s+mould\s+algorithm(?![A-Za-z])", "黏菌算法", target, flags=re.I)
        target = re.sub(r"(?<![A-Za-z])Slime\s+mould(?![A-Za-z])", "黏菌", target, flags=re.I)
        target = re.sub(r"(?<![A-Za-z])mould(?![A-Za-z])", "黏菌", target, flags=re.I)
    if re.search(r"\bsupremum\b", source, re.I):
        target = re.sub(r"\bsupremum\b", "上确界", target, flags=re.I)
    if re.search(r"\belicit(?:s|ed|ing|ation)?\b", source, re.I):
        target = re.sub(r"\belicit(?:s|ed|ing)?\b", "专家征询", target, flags=re.I)
    if re.search(r"\bfirm harmonic constraints?\b", source, re.I):
        target = re.sub(r"\bfirm\b\s*(?=谐波约束)", "严格的", target, flags=re.I)
    if re.search(r"\bswing\b", source, re.I):
        target = re.sub(r"\bswing\s*(?=[（(])", "摇摆方程", target, flags=re.I)
        target = re.sub(r"\bswing\b", "摇摆", target, flags=re.I)
    if re.search(r"\bsizing\b", source, re.I):
        target = re.sub(r"\s*\bsizing\b\s*", "定容", target, flags=re.I)
    return target


_ALLOWED_EN_WORDS = frozenset({
    "rand", "nadir", "end",
    "pandapower", "python", "matlab", "simulink", "parfor", "gurobi", "cplex", "mosek",
    "scipy", "numpy", "pandas", "pyomo", "pytorch", "tensorflow", "keras",
    "scikit", "sklearn", "cython", "numba", "openblas", "lapack", "github",
    "gitlab", "docker", "ubuntu", "linux", "windows", "macos", "android",
    "chrome", "firefox", "vulkan", "directx", "opengl", "markdown", "latex",
    "bibtex", "unicode", "utf", "ascii", "json", "yaml", "toml", "sqlite",
    "http", "https", "localhost", "mailto", "elsevier", "springer", "wiley",
    "nature", "science", "arxiv", "pubmed", "google", "microsoft", "openai",
    "nvidia", "intel", "amd", "llama", "paddleocr", "papermt",
    "pareto", "rainflow", "oberrhein", "cigre", "zaragoza", "europe", "spain",
    "newton", "raphson", "kriging", "lagrangian", "jacobian", "hessian",
    "fourier", "laplace", "markov", "bayes", "bayesian", "gaussian", "poisson",
    "weibull", "monte", "carlo", "latin", "hypercube", "sobol", "voronoi",
    "delft", "berlin", "munich", "london", "paris", "tokyo", "beijing",
    "versus", "approx", "online", "loader", "scenario", "default", "figure",
    "table", "section", "appendix", "credit", "author", "authors", "email",
    "received", "accepted", "revised", "available", "rights", "reserved",
    "creative", "commons", "license", "volume", "number", "pages", "press",
    "dropout", "softmax", "sigmoid", "transformer", "transformers", "xgboost",
    "lightgbm", "catboost", "dlinear", "nlinear", "patchtst", "timesnet",
    "informer", "autoformer", "fedformer", "resnet", "elasticnet",
    # Software, libraries and tool names that are normally kept verbatim in
    # Chinese academic prose (lowercase forms are otherwise flagged as leaks).
    "matplotlib", "networkx", "tesseract", "tensorrt", "onnxruntime", "seaborn",
    "gplearn", "opendss", "torchvision", "torchaudio", "statsmodels", "graphviz",
    "plotly", "cvxopt", "igraph", "optuna", "hyperopt", "tensorboard", "mlflow",
    "inspyred", "mealpy", "leidenalg", "louvain", "gensim",
    "sentencepiece", "tokenizers", "huggingface",
    "bitsandbytes", "deepspeed", "fairseq", "espnet", "librosa", "opencv",
    "kornia", "albumentations", "detectron2", "mmdetection", "ultralytics",
    "openvino", "overleaf", "zotero", "mendeley", "endnote", "originpro",
    "originlab", "onnx", "timm", "spacy", "pymoo", "nlopt", "coinor",
    "opendssdirect", "fmincon", "matpower", "yalmip", "gurobipy",
    # Established loanwords, mathematical notation, and scanned table/company
    # tokens that are not ordinary untranslated prose.
    "copula", "minmax", "exclusive", "licence", "cutin", "cutout",
    "ipresent", "dnonlinear", "ctrica", "kvar", "kva", "kwh", "mvar", "gap", "abc",
    "tmr", "under",
    # Engineering units and particles that legitimately stay in Latin script.
    "min", "max", "sec", "rpm", "ppm", "rad", "bar", "mol", "psi", "bit", "bits",
    "byte", "bytes", "von", "van", "der",
    # Short citation connectors, Roman enumerators, and common function words
    # that can legitimately remain inside parentheses or names.
    "and", "the", "for", "with", "from", "that", "this", "were", "have",
    "been", "into", "than", "then", "also", "such", "but", "its", "are",
    "was", "has", "had", "not", "via", "per", "ii", "iii", "iv", "vi",
    "vii", "viii", "ix", "xi", "xii",
})

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_LONG_EN_WORD_RE = re.compile(r"(?<![" + _LATIN_BOUNDARY + r"0-9_./\\-])([a-z]{6,}|Configurations?|Acquisition)(?![" + _LATIN_BOUNDARY + r"0-9_/\\-]|\.[A-Za-z0-9])")
_ANY_EN_WORD_RE = re.compile(r"(?<![" + _LATIN_BOUNDARY + r"0-9_./\\-])([a-z]{2,}|Configurations?|Acquisition)(?![" + _LATIN_BOUNDARY + r"0-9_/\\-]|\.[A-Za-z0-9])")


_EN_METADATA_LINE_RE = re.compile(
    r"^(?:author\s+contributions?|credit\s+authorship|corresponding\s+author|correspondence|"
    r"manuscript\s+(?:received|revised|accepted|published)\b|"
    r"this\s+work\s+(?:was|is)\s+supported\b|the\s+work\s+of\b|"
    r"affiliation|department\s+of|school\s+of|faculty\s+of|institute\s+of|college\s+of|"
    r"(?:his|her|their)\s+(?:current\s+)?research\s+interests?\b|"
    r"university\s+of|received\b|revised\b|accepted\b|published\b|available\s+online|"
    r"©|copyright\b|authorized\s+licensed\s+use|conflicts?\s+of\s+interest|data\s+availability|"
    r"acknowledg(?:e)?ments?\s*:)",
    re.IGNORECASE,
)


_EN_PREDICATE = re.compile(
    r"\b(?:is|are|was|were|be|been|can|could|may|might|will|would|"
    r"shall|should|must|has|have|had|do|does|did|remains?|[a-z]{3,}(?:ed|es|ing))\b", re.I,
)


def looks_like_reference_entry(text):
    """Bibliography entry even when OCR dropped the References heading."""
    s = re.sub(r"<[^>]+>", " ", str(text or ""))
    s = re.sub(r"[*_`]+", "", s).strip()
    if len(s) < 35:
        return False
    if re.match(r"^\[\d+\]\s*\S", s):
        return True
    strong = bool(re.search(
        r"(?i)\bdoi:\s*10\.|\[Online\]\.\s*Available|U\.S\.\s*Patent\b|IEEE Press\b|"
        r"https?://doi\.org/", s))
    signals = sum(bool(re.search(pattern, s, re.I)) for pattern in (
        r"\bvol\.\s*\d+", r"\bno\.\s*\d+", r"\bpp\.\s*\d+\s*[–-]\s*\d+",
        r"\b(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\.?\s+(?:\d{1,2},\s*)?\d{4}\b",
        r"\b(?:IEEE|IET|IOP|ACM|Elsevier|Springer)\b[^.]{0,30}\b(?:Trans|Mag|J|Press|Proc)\.",
    ))
    return strong or signals >= 2


def _english_words(text: str) -> str:
    return " ".join(re.findall(r"[a-z]+", text.lower()))


def find_untranslated_english_words(zh_markdown: str, *, min_len: int = 6, include_short=True,
                                    source: str = "") -> list[str]:
    """Detect suspected ordinary English long words left untranslated inside Chinese prose.

    Skips code blocks, inline code, LaTeX math, HTML tags/attributes, URLs,
    parenthetical bilingual glosses like `（autocorrelation）`, references sections,
    and short stand-alone names. An entire English sentence can be an omission.
    """
    if not zh_markdown:
        return []

    # Don't run sentence or address matching on multi-megabyte figure payloads.
    body = re.sub(r"(?i)data:image/[\w.+-]+;base64,[a-z0-9+/=]+", " ", zh_markdown)
    # HTML entities (&amp;, &nbsp;, &#160;) are markup, not English words such as amp.
    body = re.sub(r"&[A-Za-z0-9#]+;", " ", body)
    sec_state = SimpleNamespace(skip_references=True, in_references=False, fence=None)
    body = "".join(chunk for in_refs, chunk in sections(sec_state, body) if not in_refs)
    body = re.sub(r"(?is)<(pre|code)\b[^>]*>.*?</\1\s*>", " ", body)
    # Strip fenced code blocks and inline code.
    body = re.sub(r"```.*?```|~~~.*?~~~", " ", body, flags=re.DOTALL)
    body = re.sub(r"`[^`\n]+`", " ", body)
    # Detect `$t$-th` math ordinal leaks before stripping inline `$...$`.
    math_ord_leaks: list[str] = []
    for mom in _MATH_ORDINAL_LEAK_DETECT_RE.finditer(body):
        math_ord_leaks.append("th")
    # Strip display & inline LaTeX math.
    body = re.sub(r"\$\$.*?\$\$|\\\[.*?\\\]|\\begin\{[^}]+\}.*?\\end\{[^}]+\}", " ", body, flags=re.DOTALL)
    body = re.sub(r"\$[^$\n]+\$|\\\([^)\n]+\\\)", " ", body)
    # Strip actual HTML tags ONLY (never swallow prose after a bare `<` inequality or template bracket!).
    body = re.sub(r"</?[A-Za-z][A-Za-z0-9]*(?:\s+[^<>\n]*)?>", " ", body)
    body = re.sub(r"(?:https?://|www\.|doi:)\S+|(?<!\S)\S+@\S+", " ", body, flags=re.IGNORECASE)
    # Strip parenthetical original-term annotations like `（autocorrelation）` or `(degradation)`.
    body = re.sub(r"[（(]\s*[A-Za-z0-9\s,\-–—/]{2,60}\s*[)）]", " ", body)

    found: list[str] = []
    seen: set[str] = set()
    source_words = None
    for tok in math_ord_leaks:
        if tok not in seen:
            seen.add(tok)
            found.append(tok)
    for line in body.splitlines():
        s = line.strip()
        if not s:
            continue
        if looks_like_reference_entry(s):
            continue
        # Require grammatical evidence before treating an English-only line as
        # untranslated prose. Avoid names, labels, bibliography and source code.
        english_only = not _CJK_RE.search(s)
        if english_only:
            if (line.startswith(("    ", "\t")) or re.match(r"(?:\[\d+\]|https?://|doi:)",s,re.I)
                    or re.match(r"^\d{1,3}\s*[:.]\s*\S", s)
                    or _EN_METADATA_LINE_RE.match(s)
                    # Semicolons are ordinary prose punctuation. Only braces,
                    # underscores or assignment signs suggest source code/math.
                    or re.search(r"[{}_=]|(?:def|import|print|return)\b",s)
                    or re.search(r"(?i)\b(?:end\s+(?:for|if|while)|(?:if|while|for)\b.*\b(?:then|do))$", s)
                    or len(re.findall(r"\b[a-z]{2,}\b",s)) < 3):
                continue
            if not _EN_PREDICATE.search(s):
                # Plural subjects use the bare verb ("We compare ...").
                # For less obvious subjects require a complete sentence copied
                # from the source, ignoring punctuation, spacing and case.
                if not re.search(r"[.!?]$", s):
                    continue
                if not re.match(r"^(?:we|they|i)\s+[a-z]{3,}\b", s, re.I):
                    if not source or not re.search(r"\b(?:the|an?|of|to|for|from|in|with|on|under)\b", s, re.I):
                        continue
                    if source_words is None:
                        source_words = " " + _english_words(re.sub(
                            r"(?i)data:image/[\w.+-]+;base64,[a-z0-9+/=]+", " ", source)) + " "
                    words = _english_words(s)
                    if len(words.split()) < 6 or f" {words} " not in source_words:
                        continue
        # Skip `key = value` parameter/code snippets (even when immediately preceded by CJK, e.g. `其中scenario = load。`).
        if re.search(r"(?<![A-Za-z0-9_])[a-z_][a-z0-9_]*\s*=\s*[A-Za-z0-9_.\-]", s):
            s = re.sub(r"(?<![A-Za-z0-9_])[a-z_][a-z0-9_]*\s*=\s*[A-Za-z0-9_.\-]+", " ", s)
        # Catch stray ordinal fragments like `第 ith REGC`.
        for om in _ORDINAL_LEAK_RE.finditer(s):
            tok = f"{om.group(1)}th"
            if tok not in seen:
                seen.add(tok)
                found.append(tok)
        # Short English fragments fused into Chinese are easy to miss. Avoid
        # treating common symbols, names, product codes and units as omissions.
        for match in _SHORT_FRAGMENT.finditer(s) if include_short and not english_only else ():
            word = match[0]
            if word not in seen:
                seen.add(word)
                found.append(word)
        for m in _ANY_EN_WORD_RE.finditer(s):
            word = m.group(1)
            if len(word) < min_len or word in _ALLOWED_EN_WORDS or word in seen:
                continue
            seen.add(word)
            found.append(word)
        if english_only and not _LONG_EN_WORD_RE.search(s) and re.search(r"[.!?]$",s):
            # Even short words can make a complete untranslated sentence.
            word = next((w for w in re.findall(r"\b[a-z]{3,}\b",s)
                         if w not in _ALLOWED_EN_WORDS and w not in {"the","and","for","with","are","was"}), None)
            if word and word not in seen:
                seen.add(word)
                found.append(word)
    return found
