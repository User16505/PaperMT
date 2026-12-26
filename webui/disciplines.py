"""Per-discipline translation defaults. No process-global active profile."""
from __future__ import annotations

from dataclasses import dataclass
import re

DEFAULT = "electrical"

SYSTEM_PROMPT = """You are a professional academic translator specializing in electrical engineering.

Translate the user's text into standard Simplified Chinese only (never output Traditional Chinese characters).

Rules:
1. Output only the translation in Simplified Chinese.
2. Preserve the original meaning completely without adding or omitting any verbs, negations, clauses, or information (e.g. translate "do not invalidate" as "不会使……失效").
3. Preserve all mathematical expressions and LaTeX notation exactly.
4. Preserve all abbreviations, acronyms, numerical values, units, and citation numbers exactly as written. Keep Arabic numerals and symbols such as 50%, 80‰, 3.5 MW, Fig. 3 and Section 2.1 unchanged; do not rewrite them as Chinese numerals or percent wording such as 百分之五十 or 第五十. Only translate number words when the source itself spells them out. Never misinterpret domain abbreviations (e.g. HC = 承载力 when defined as hosting capacity, HV = 超体积 when defined as hypervolume).
5. Preserve paragraph structure, headings, and Markdown formatting.
6. Use precise and natural academic Chinese, disambiguating polysemous words and table headers according to engineering context and accompanying units (e.g. "Times" with seconds/timestamps = 时间 rather than 次数; seed = 随机种子, campaign = 仿真批次, bus = 母线/节点, stress test = 压力测试).
7. Strictly follow the terminology glossary below and keep translations of every technical term consistent throughout the paper.
8. Never leave ordinary English words or ordinal fragments (such as configuration, acquisition, autocorrelations, sensitivity, ith -> 第 $i$ 个) untranslated in Chinese prose.
9. In headings and tables preserve the direction of control and comparisons. Grid-following (GFL) = 跟网型, grid-forming (GFM) = 构网型. Read units and values across the row before translating headers.

Glossary:
distribution network = 配电网
distribution grid = 配电网
active distribution network = 有源配电网
hosting capacity = 承载力
hosting capacity limit = 承载力上限
battery energy storage system = 电池储能系统
grid following inverter = 跟网型逆变器
grid-following inverter = 跟网型逆变器
grid-forming inverter = 构网型逆变器
multi-infeed = 多馈入
phase margin = 相位裕度
phase-margin sensitivity = 相位裕度灵敏度
Bode plot = 伯德图
phase-locked loop = 锁相环
harmonic resonance = 谐波谐振
feeder = 馈线
bus = 节点
slack bus = 平衡节点
curtailment = 限发
PV curtailment = 光伏限发
active power = 有功功率
reactive power = 无功功率
active power curtailment = 有功功率限发
voltage violation = 电压越限
voltage regulation = 电压调节
quasi-static time-series = 准静态时序
backward-forward sweep = 前推回代法
reverse power flow = 反向潮流
penetration level = 渗透率
power quality = 电能质量
economic dispatch = 经济调度
energy imbalance market = 电能不平衡市场
levelized cost of electricity = 平准化度电成本
grid decarbonization = 电网脱碳
depth of discharge = 放电深度
state of charge = 荷电状态
hypervolume = 超体积
knee point = 拐点
degradation = 劣化
stress test = 压力测试
seed = 随机种子
campaign = 仿真批次
Inv. = 投资成本"""


_COMMON = """You are a professional academic translator {field}.
Translate the user's text into natural, precise Simplified Chinese. Output only the translation.
Preserve every claim, condition, negation, comparison, number, unit, abbreviation and citation. Keep Arabic numerals and symbols (for example 50%, 3.5 MW, Fig. 3 and Section 2.1) exactly as written; do not convert them into Chinese numerals or wording such as 百分之五十 or 第五十. Translate number words only when the source itself uses words.
Preserve all placeholders verbatim, including their order, and leave formulas, code, names and LaTeX unchanged.
Keep paragraph breaks, headings, lists, Markdown and table structure. Use neighboring labels and units to resolve ambiguous table headings.
Translate ordinary English words fully. Use consistent terminology according to the paper's definitions and the glossary below."""


@dataclass(frozen=True)
class Profile:
    name: str
    description: str
    field: str
    abbreviations: str = ""
    glossary: str = ""
    rules: str = ""
    keep_labels: str = ""
    term_fixes: str = ""

    @property
    def prompt(self):
        if self.field == DEFAULT:
            return SYSTEM_PROMPT
        base = _COMMON.format(field=self.field)
        return base + "\n\nGlossary:\n" + self.glossary if self.glossary else base


PROFILES = {
    "general": Profile(
        "通用学术", "适合跨学科论文。按论文中的定义翻译，不加载专业词表。",
        "working across academic disciplines. Infer each term's meaning from its context in the paper",
    ),
    DEFAULT: Profile(
        "电气工程", "电力系统、储能与电力电子。使用电气工程术语和专用纠错规则。", DEFAULT,
        "PV DG DER EV BESS ESS SOC SoC SOH DoD HC BFS LCOE EIM OPF LP MILP MIP QSTS DNO DSO TSO VPP AC DC HVDC V2G",
        keep_labels="""IEEE 123-bus
IEEE 34-bus
HBO-GFM (CHSA)
ACT/MCT - ETH
RF (5-fold CV)
DNN (5-fold CV)
R (pu.)
No NR""",
        term_fixes="""B. FACTS | B. FACTS | B. 柔性交流输电系统（FACTS）
droop | droop | 下垂
slack | slack | 平衡
cascaded controllers | 阶梯式控制器 | 级联控制器
cascaded controllers | 串级控制器 | 级联控制器
cascaded controllers | 级联式控制器 | 级联控制器
PI-based controllers | 基于 PI 控制器 | 基于PI的控制器
PI-based controllers | 基于 PI 的控制器 | 基于PI的控制器
PI-based controllers | PI 型控制器 | 基于PI的控制器
proposed surrogate-based framework | 拟议的替代性框架 | 所提出的基于代理模型的框架
results of integrated DGS and ESSS | 综合 DGS 与 ESSS 的结果 | 分布式电源与储能系统集成的结果
silicon carbide | silicon carbide | 碳化硅
silicon carbide | 硅 carbide | 碳化硅
carbide | carbide | 碳化硅
SiC | silicon carbide | 碳化硅
SiC | 硅 carbide | 碳化硅
SiC | carbide | 碳化硅
Amperesand | 安培和 | Amperesand""",
    ),
    "computer": Profile(
        "计算机科学", "算法、人工智能与计算机系统。保留代码、函数名和技术缩写。",
        "specializing in computer science, algorithms, machine learning and computer systems",
        "CPU GPU RAM ROM NLP LLM RAG SQL TCP UDP API CNN RNN LSTM GNN SVM SGD BFS DFS",
        """machine learning = 机器学习
deep learning = 深度学习
neural network = 神经网络
attention mechanism = 注意力机制
training set = 训练集
test set = 测试集
loss function = 损失函数
overfitting = 过拟合
large language model = 大语言模型
inference = 推理
memory bus = 内存总线
bus = 总线
breadth-first search = 广度优先搜索
depth-first search = 深度优先搜索
time complexity = 时间复杂度
space complexity = 空间复杂度
throughput = 吞吐量
precision = 精确率
recall = 召回率""",
        """memory bus | 内存母线 | 内存总线
breadth-first search | 前推回代法 | 广度优先搜索
loss function | 损耗函数 | 损失函数""",
        keep_labels="""ResNet-50
ImageNet-1K
ROC-AUC
Top-5 accuracy""",
    ),
    "mechanical": Profile(
        "机械工程", "机械设计、材料力学与制造。区分应力、应变和载荷等概念。",
        "specializing in mechanical engineering, solid mechanics and manufacturing",
        "FEA FEM CFD CAD CAM CNC CAE DOF FDM FVM HCF LCF RPM",
        """finite element analysis = 有限元分析
finite element method = 有限元法
computational fluid dynamics = 计算流体力学
stress = 应力
strain = 应变
stress concentration = 应力集中
shear stress = 剪应力
yield strength = 屈服强度
fatigue life = 疲劳寿命
fracture toughness = 断裂韧度
Young's modulus = 杨氏模量
boundary condition = 边界条件
load = 载荷
torque = 转矩
bearing = 轴承
stiffness = 刚度
deformation = 变形""",
        """stress concentration | 压力集中 | 应力集中
shear stress | 剪切压力 | 剪应力
fatigue life | 疲劳生活 | 疲劳寿命""",
        keep_labels="""Ti-6Al-4V
AlSi10Mg
304 stainless steel""",
    ),
    "economics": Profile(
        "经济与管理", "经济学、金融、管理与供应链。按经济含义处理收益、风险和分销术语。",
        "specializing in economics, econometrics, finance, management and supply chains",
        "GDP CPI PPI NPV IRR ROI ROA ROE OLS IV DID GMM VAR CAPM EBITDA",
        """supply chain = 供应链
distribution network = 分销网络
distribution channel = 分销渠道
market share = 市场份额
opportunity cost = 机会成本
marginal cost = 边际成本
operating income = 营业利润
net present value = 净现值
discount rate = 折现率
return on investment = 投资回报率
cash flow = 现金流
ordinary least squares = 普通最小二乘法
instrumental variable = 工具变量
fixed effects = 固定效应
difference-in-differences = 双重差分法
endogeneity = 内生性
consumer surplus = 消费者剩余""",
        """distribution network | 配电网 | 分销网络
opportunity cost | 机遇成本 | 机会成本
instrumental variable | 仪器变量 | 工具变量""",
        keep_labels="""S&P 500
NASDAQ-100
Fama-French
COVID-19""",
    ),
    "custom": Profile(
        "自定义", "从空白术语表起步。在下方填写自己的专业要求和纠错规则。",
        "working in the field of the supplied paper",
    ),
}


def parse_rules(raw, *, preset="", terms=None):
    """User rules are literal triples. Never interpret supplied text as regex or markup."""
    if not isinstance(raw, str) or len(raw) > 12000:
        raise ValueError("纠错规则总长度不能超过 12000 个字符。")
    rules = []
    seen = {}
    for i, line in enumerate(raw.splitlines(), 1):
        if not line.strip():
            continue
        parts = [s.strip() for s in line.split("|")]
        if len(parts) != 3 or any(not v or len(v) > 120 for v in parts):
            raise ValueError(f"第 {i} 行请填写“英文原词 | 误译 | 正确译法”，每项限 120 字。")
        term, wrong, right = parts
        if (not re.search("[a-zA-Z]", term) or re.search(r"[⟦⟧<>$\x60\\\[\]*#]", line)
                or wrong == right or not re.search(r"[\u4e00-\u9fff]", wrong)
                or not re.search(r"[\u4e00-\u9fffA-Za-z]", right)):
            raise ValueError(f"第 {i} 行请填写英文原词和不同的中文译法，不含公式、代码或标记。")
        # Acronyms, including mixed-case SoC, match case-sensitively; keep the
        # same distinction in the duplicate key so SoC and SOC remain separate.
        kept_case = term.isupper() or bool(re.fullmatch(r"[A-Z]\w*[A-Z]\w*", term))
        key = (term if kept_case else term.casefold(), wrong)
        if key in seen:
            if seen[key] != right:
                raise ValueError(f"第 {i} 行规则与前面的规则冲突：同一原词和误译对应了不同译法。")
            raise ValueError(f"第 {i} 行规则重复或超过 100 条上限。")
        if len(seen) >= 100:
            raise ValueError(f"第 {i} 行规则重复或超过 100 条上限。")
        seen[key] = right
        # A built-in example must not undo an explicitly changed term.
        if terms and terms.get(term.lower(),right) != right and line.strip() in preset.splitlines():
            continue
        # Match complete terms only. Acronyms, including mixed-case SoC, retain case.
        pattern = re.compile(r"(?<![a-zA-Z0-9_])" + re.escape(term) + r"(?![a-zA-Z0-9_])",
                             0 if kept_case else re.I)
        rules.append((pattern, wrong, right))
    return tuple(rules)


def _literal_term_pattern(text):
    """Whitespace-tolerant, case-insensitive literal pattern; never regex input."""
    words = str(text).split()
    pattern = r"\s*".join(re.escape(word) for word in words)
    if text and text[0].isascii() and text[0].isalnum():
        pattern = r"(?<![A-Za-z0-9_])" + pattern
    if text and text[-1].isascii() and text[-1].isalnum():
        pattern += r"(?![A-Za-z0-9_])"
    return re.compile(pattern, re.IGNORECASE)


def parse_keep_labels(raw):
    """One exact whole-line technical label per line; safe for every discipline."""
    if not isinstance(raw, str) or len(raw) > 12000:
        raise ValueError("保留原文标签总长度不能超过 12000 个字符。")
    labels, seen = [], set()
    for number, line in enumerate(raw.splitlines(), 1):
        label = line.strip()
        if not label:
            continue
        if (len(label) > 120 or re.search(r"[⟦⟧<>$\x60\\\[\]*#|]", label)
                or not re.search(r"[A-Za-z]", label)):
            raise ValueError(
                f"保留标签第 {number} 行请填写一个完整的英文/缩写标签，限 120 字，不含公式、Markdown或代码标记。")
        key = label.casefold()
        if key in seen:
            raise ValueError(f"保留标签第 {number} 行重复。")
        if len(seen) >= 200:
            raise ValueError("保留原文标签最多填写 200 条。")
        seen.add(key)
        labels.append(label)
    return tuple(labels)


def parse_term_fixes(raw):
    """Deterministic source-confirmed literal completions.

    Syntax per line: trigger in English source | wrong literal in translation |
    correct replacement. No regular expressions are accepted from users.
    """
    if not isinstance(raw, str) or len(raw) > 12000:
        raise ValueError("术语补全规则总长度不能超过 12000 个字符。")
    fixes, seen = [], set()
    for number, line in enumerate(raw.splitlines(), 1):
        if not line.strip():
            continue
        parts = [part.strip() for part in line.split("|")]
        if len(parts) != 3 or any(not part or len(part) > 120 for part in parts):
            raise ValueError(
                f"术语补全第 {number} 行请填写“原文触发词 | 译文残留或字面译法 | 正确写法”，每项限 120 字。")
        trigger, wrong, right = parts
        if (not re.search(r"[A-Za-z]", trigger) or wrong == right
                or any(re.search(r"[⟦⟧\ue000-\ue0ff<>$\x60\\\[\]*#]", part) for part in parts)
                or not re.search(r"[\u4e00-\u9fffA-Za-z]", right)):
            raise ValueError(f"术语补全第 {number} 行无效：不需要正则表达式，也不能使用公式、代码或标记。")
        key = (" ".join(trigger.lower().split()), " ".join(wrong.lower().split()))
        if key in seen:
            raise ValueError(f"术语补全第 {number} 行重复。")
        if len(seen) >= 100:
            raise ValueError("术语补全规则最多填写 100 条。")
        seen.add(key)
        wrong_pattern = _literal_term_pattern(wrong)
        if re.match(r"[A-Za-z0-9]", wrong) and re.search(r"[A-Za-z0-9]$", wrong):
            # Latin tokens left in Chinese prose normally carry stray spaces;
            # absorb them when substituting Chinese/compact terminology.
            wrong_pattern = re.compile(r"\s*" + wrong_pattern.pattern + r"\s*", re.IGNORECASE)
        fixes.append((_literal_term_pattern(trigger), wrong_pattern, right))
    return tuple(fixes)


def apply_term_fixes(source, target, fixes, *, require_source=True):
    """Apply literal completions once, never cascading into already-correct text."""
    if not isinstance(target, str) or not target or not fixes:
        return target
    plain_source = source or ""
    protected = []

    def stash(value):
        token = chr(0xF0000 + len(protected))
        protected.append(value)
        return token

    for trigger, wrong, right in fixes:
        if require_source and not trigger.search(plain_source):
            continue
        # An already-correct phrase (e.g. 平衡节点 for rule 平衡 -> 平衡节点)
        # must not be expanded again. Mask it before matching the wrong form.
        if wrong.search(right):
            pieces, pos = [], 0
            while True:
                found = target.find(right, pos)
                if found < 0:
                    pieces.append(target[pos:])
                    break
                pieces.append(target[pos:found])
                pieces.append(stash(right))
                pos = found + len(right)
            target = "".join(pieces)
        # Every replacement is shielded from later rules, including rules
        # supplied by the user. This prevents 平衡 -> 平衡节点 from cascading.
        target = wrong.sub(lambda _match: stash(right), target)
    for index, value in enumerate(protected):
        target = target.replace(chr(0xF0000 + index), value)
    return target


def correct(source, target, rules):
    """Only repair unambiguous occurrences in this aligned span, never cascade rules."""
    edits = []
    for pattern, wrong, right in rules:
        if wrong not in target or not pattern.search(source):
            continue
        # A "wrong" string that is itself a fragment of the correct translation
        # (e.g. wrong="总线", right="内存总线") must only be counted outside the
        # already-correct occurrences. Other occurrences of `right` elsewhere in
        # the span must no longer block repair of a unique wrong translation.
        protected = []
        if wrong in right:
            pos = 0
            while True:
                found = target.find(right, pos)
                if found < 0:
                    break
                protected.append((found, found + len(right)))
                pos = found + len(right)
        hits = []
        pos = 0
        while True:
            found = target.find(wrong, pos)
            if found < 0:
                break
            stop = found + len(wrong)
            if not any(found < end and start < stop for start, end in protected):
                hits.append(found)
            pos = stop
        if len(hits) != 1:
            continue
        start = hits[0]
        edits.append((start, start+len(wrong), right))
    # Overlapping or conflicting matches would depend on rule order. Skip both.
    for edit in sorted(set(edits), reverse=True):
        start, stop, right = edit
        if not any(other != edit and other[0] < stop and start < other[1] for other in edits):
            target = target[:start] + right + target[stop:]
    return target


def strip_warning_spans(text, spans, *, ignore_case=False):
    """Remove known retained blocks or technical labels without slicing substrings inside longer words."""
    if not text or not spans:
        return text
    flags = re.IGNORECASE if ignore_case else 0
    for span in sorted({s for s in spans if isinstance(s, str) and s}, key=len, reverse=True):
        pat = re.escape(span)
        if span[0].isascii() and (span[0].isalnum() or span[0] == "_"):
            pat = r"(?<![A-Za-z0-9_])" + pat
        if span[-1].isascii() and (span[-1].isalnum() or span[-1] == "_"):
            pat += r"(?![A-Za-z0-9_])"
        text = re.sub(pat, " ", text, flags=flags)
    return text


def profile_values(key, override):
    p = PROFILES[key]
    return {"prompt": override.get("prompt") or p.prompt,
            "rules": override.get("rules", p.rules),
            "enabled": override.get("enabled", True),
            "keep_labels": override.get("keep_labels", p.keep_labels),
            "term_fixes": override.get("term_fixes", p.term_fixes)}
