"""Adversarial regression corpus for numeric fidelity and direction checks.

No engine, network or document DB is touched. Cases are deliberately grouped
into valid edge formats (must not cause false rejection), tampered values and
invented numbers (must be rejected), and pathological input (must stay fast and
never raise). The generated vocabulary matrix covers rising/falling verbs in
both directions, including values legitimately used both ways in one text.
"""
from decimal import Decimal
from pathlib import Path
import sys
import threading
import time
from unittest.mock import patch

WEB = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(WEB), str(WEB / "web_lib"), str(WEB / "word_lib")]
import translate_client as tc

checked = 0
failures = []


def check(label, source, target, expected):
    global checked
    checked += 1
    try:
        got = tc._numeric_values_ok(source, target, [])
    except Exception as exc:  # noqa: BLE001 - report every crash as a failed case
        failures.append((label, source, target, expected, "EXC " + repr(exc)))
        return
    if got != expected:
        failures.append((label, source, target, expected, got))


# ---------------------------------------------------------------------------
# 1. Valid edge formats: avoid over-rejecting legitimate translations.
# ---------------------------------------------------------------------------
for label, source, target in [
    ("1.5e−3 to decimal", "The rate is 1.5e−3 s-1.", "该速率为0.0015 s-1。"),
    ("negative scientific", "The offset is −2.5E+4 Hz.", "偏移为−25000 Hz。"),
    ("standalone power negative", "The coefficient is 10^-6.", "系数为0.000001。"),
    ("standalone power zero", "The factor is 10^0.", "因子为1。"),
    ("power braces plus", "The factor is 1.50 × 10^{+3}.", "因子为1500。"),
    ("fullwidth scientific", "系数为１.５×１０⁻³。", "The coefficient is 1.5×10^-3."),
    ("leading dot", "The fraction is .5 of the total.", "该比例为总体的0.50。"),
    ("large grouped", "The cost is 1,234,567.89 USD.", "成本为1234567.89美元。"),
    ("space grouped", "The total is 1 234.5 kWh.", "总量为1234.5 kWh。"),
    ("Chinese list commas", "The counts are 1,234, 5,678 and 9,012.", "数量分别为1,234、5,678和9,012。"),
    ("Chinese no-space commas", "The counts are 1,234, 5,678 and 9,012.", "数量分别为1,234，5,678和9,012。"),
    ("Fig dot", "See Fig.3 and Table2.", "见图3和表2。"),
    ("Figure glued", "See Figure4.", "见图4。"),
    ("matrix x to times", "The shape is 2 x 10^3.", "形状为2×10^3。"),
    ("matrix x to x", "The tensor has shape 4x10x3.", "张量形状为4x10x3。"),
    ("ordinary multiplication chain", "The area is 2 × 10 × 3 m².", "面积为2×10×3 m²。"),
    ("ordinary multiplication plus", "The expression is 2 × 10 + 3.", "表达式为2×10+3。"),
    ("ordinary x plus", "The value is 2 x 10 + 3.", "该值为2x10+3。"),
    ("scientific still works", "The gain is 1.5 × 10^-3.", "增益为0.0015。"),
    ("superscript", "The error is 1.5×10⁻³.", "误差为0.0015。"),
    ("percent mapping", "The efficiency is 42% for 3-phase units.", "效率为42%，适用于三相机组。"),
    ("magnitude words", "About 17 million people and 1.5 billion yuan.", "约1700万人和15亿元。"),
    ("date month", "The test ran in April 2025.", "测试于2025年4月进行。"),
    ("number words", "Twenty-five of the thirty-seven units passed.", "37台中有25台通过。"),
    ("compound hundred", "One hundred and twenty-three samples were used.", "使用了123个样本。"),
    ("compound thousand", "Two thousand three hundred and forty-five hours were logged.", "记录了2345小时。"),
    ("zero word", "Zero failures were observed in 2025.", "2025年观察到0次失败。"),
]:
    check("valid notation: " + label, source, target, True)

for label, source, target in [
    ("improve", "The voltage improved from 0.95 to 1.02 p.u.", "电压从0.95 p.u.提高到1.02 p.u。"),
    ("reduction noun", "A reduction from 90% to 80% was observed.", "观察到从90%降至80%。"),
    ("shortened", "The runtime was shortened from 30 to 20 minutes.", "运行时间从30分钟缩短到20分钟。"),
    ("Chinese comma reorder", "The efficiency is higher by 12% after optimization.", "优化后效率提高了12%。"),
    ("mixed reordered", "Losses were reduced by 15%, while efficiency increased by 10%.", "效率提高10%，而损耗降低15%。"),
    ("same number both ways", "Losses fell by 20% while emissions increased by 20%.", "损耗降低20%，排放增加20%。"),
    ("same number reordered", "Losses fell by 20% while emissions increased by 20%.", "排放增加20%，损耗降低20%。"),
    ("dollar range rise", "The cost increased from $80 to $90.", "成本从80美元上升到90美元。"),
    ("decline", "The price declined from 10 USD to 8 USD.", "价格从10美元下降到8美元。"),
    ("growth noun", "A growth of 30% was recorded.", "记录到30%的增长。"),
    ("greater by", "Efficiency is greater by 5 percentage points.", "效率高出5个百分点。"),
    ("lowered", "The new design lowered cost by 12%.", "新设计使成本降低了12%。"),
    ("directions no numbers", "The rise in cost was followed by a fall.", "成本先上升后下降。"),
    ("trailing continuation same way", "The cost fell by 20%, reaching $10.", "成本降低20%，降至10美元。"),
]:
    check("valid direction: " + label, source, target, True)


# ---------------------------------------------------------------------------
# 2. Tampered values, invented numbers and reversed directions.
# ---------------------------------------------------------------------------
for label, source, target in [
    ("exp sign flip", "The rate is 1.5e-3.", "速率为1.5e+3。"),
    ("exp digit flip", "The rate is 1.5e-3.", "速率为1.5e-2。"),
    ("power tenfold regression", "The factor is 10^-3.", "因子为0.01。"),
    ("power sign flip", "The factor is 10^3.", "因子为0.001。"),
    ("power tamper", "The factor is 10^5.", "因子为1000000。"),
    ("negative sci to positive", "The offset is -2.5e4.", "偏移为25000。"),
    ("grouped comma tamper", "The cost is 1,234,567.89 USD.", "成本为1,324,567.89美元。"),
    ("Chinese comma tamper", "数量分别为1,234，5,678和9,012。", "数量分别为1,234，5,679和9,012。"),
    ("figure tamper", "See Fig.3 and Table2.", "见图4和表2。"),
    ("matrix evaluated", "The shape is 2 x 10^3.", "形状为2000。"),
    ("ordinary mult evaluated", "The area is 2 × 10 × 3 m².", "面积为60 m²。"),
    ("ordinary plus evaluated", "The expression is 2 × 10 + 3.", "表达式为23。"),
    ("date invented count", "The test ran in April 2025.", "测试于2025年4月进行了5轮。"),
    ("wrong compound word", "Twenty-five of the thirty-seven units passed.", "37台中有26台通过。"),
    ("extra tiny decimal", "The error is 0.001%.", "误差为0.001%，样本为0.002%。"),
    ("extra negative", "The temperature is -5 °C.", "温度为-5 °C，偏差为-2 °C。"),
    ("extra large", "The power is 20 MW.", "功率为20 MW，备用容量为100 MW。"),
    ("duplicate invented", "The test used 6 units.", "测试使用了6台，另有6台备用。"),
]:
    check("reject value: " + label, source, target, False)

for label, source, target in [
    ("rise to fall", "The efficiency increased from 80% to 90%.", "效率从80%下降到90%。"),
    ("fall to rise", "The cost decreased from 90% to 80%.", "成本从90%升至80%。"),
    ("grow to decline", "The demand grew by 25%.", "需求下降了25%。"),
    ("reduce to increase", "Losses were reduced by 15%.", "损耗提高了15%。"),
    ("shorten to increase", "The runtime was shortened from 30 to 20 minutes.", "运行时间从30分钟增加到20分钟。"),
    ("lower to raise", "The design lowered cost by 12%.", "设计提高了12%的成本。"),
    ("mixed flip rise", "Losses were reduced by 15%, while efficiency increased by 10%.", "损耗降低15%，效率降低10%。"),
    ("mixed flip fall", "Losses were reduced by 15%, while efficiency increased by 10%.", "损耗提高15%，效率提高10%。"),
    ("same number both converted", "Losses fell by 20% while emissions increased by 20%.", "损耗降低20%，排放降低20%。"),
    ("dollar rise to fall", "The cost increased from $80 to $90.", "成本从80美元下降到90美元。"),
    ("decline to grow", "The price declined from 10 USD to 8 USD.", "价格从10美元增长到8美元。"),
    ("growth noun to fall", "A growth of 30% was recorded.", "记录到30%的下降。"),
    ("greater to lower", "Efficiency is greater by 5 percentage points.", "效率降低了5个百分点。"),
    ("trailing reversed", "The cost fell by 20%, reaching $10.", "成本降低20%，升至10美元。"),
    ("positive magnitude lost", "The temperature rose by 5 °C.", "温度下降了5 °C。"),
]:
    check("reject direction: " + label, source, target, False)


# ---------------------------------------------------------------------------
# 3. Generated rising/falling vocabulary cross-product.
# ---------------------------------------------------------------------------
rise_en = ["increased", "rose", "grew", "raised", "elevated", "improved", "enhanced", "expanded", "climbed", "surged", "boosted"]
fall_en = ["decreased", "reduced", "declined", "dropped", "fell", "lowered", "diminished", "shrank", "shrunk", "shortened", "narrowed", "curtailed", "slashed", "halved"]
rise_zh = ["提高了", "提升了", "升高了", "上升了", "上涨了", "增至", "升至", "涨至", "高出", "增强了", "增加了", "增长了", "增大到", "升高到"]
fall_zh = ["降低了", "减少了", "减小了", "下降了", "下调了", "下跌了", "减弱了", "减缓了", "减至", "降至", "降到", "削减了", "缩短了", "缩小了", "缩减了"]
for verb in rise_en:
    source = f"The measured performance {verb} by 37%."
    for zh in rise_zh:
        check("rise vocabulary valid", source, f"测得性能{zh}37%。", True)
    for zh in fall_zh:
        check("rise vocabulary flipped", source, f"测得性能{zh}37%。", False)
for verb in fall_en:
    source = f"The measured performance {verb} by 37%."
    for zh in fall_zh:
        check("fall vocabulary valid", source, f"测得性能{zh}37%。", True)
    for zh in rise_zh:
        check("fall vocabulary flipped", source, f"测得性能{zh}37%。", False)


# ---------------------------------------------------------------------------
# 4. Compound English number words: exact 0..120 and larger boundaries.
# ---------------------------------------------------------------------------
cards = {
    0: "zero", 1: "one", 2: "two", 3: "three", 4: "four", 5: "five", 6: "six",
    7: "seven", 8: "eight", 9: "nine", 10: "ten", 11: "eleven", 12: "twelve",
    13: "thirteen", 14: "fourteen", 15: "fifteen", 16: "sixteen", 17: "seventeen",
    18: "eighteen", 19: "nineteen", 20: "twenty", 30: "thirty", 40: "forty",
    50: "fifty", 60: "sixty", 70: "seventy", 80: "eighty", 90: "ninety",
}


def english_number(n):
    if n < 20:
        return cards[n]
    if n < 100:
        tens, rest = divmod(n, 10)
        return cards[tens * 10] + (("-" + cards[rest]) if rest else "")
    if n < 1000:
        hundreds, rest = divmod(n, 100)
        return english_number(hundreds) + " hundred" + ((" and " + english_number(rest)) if rest else "")
    if n < 100000:
        thousands, rest = divmod(n, 1000)
        return english_number(thousands) + " thousand" + ((" " + english_number(rest)) if rest else "")
    raise ValueError(n)


for number in list(range(0, 121)) + [999, 1000, 1001, 1100, 1234, 2345, 9999, 10000, 12345, 98765]:
    phrase = english_number(number)
    allowed = tc._permitted_added_numbers(" " + phrase + " units ")
    checked += 1
    if allowed.get(Decimal(number).normalize(), 0) < 1:
        failures.append(("word number parser", phrase, str(number), 1, allowed))
    checked += 1
    if not tc._numeric_values_ok(phrase + " units were tested.", "共测试了" + str(number) + "台。", []):
        failures.append(("word-number accepted translation", phrase, str(number), True, False))


# ---------------------------------------------------------------------------
# 5. Pathological inputs: bounded work, no exceptions, obvious checks intact.
# ---------------------------------------------------------------------------
paths = [
    ("empty", "", "", True),
    ("markers only", "⟦X0⟧ ⟦X1⟧", "⟦X1⟧ ⟦X0⟧", True),
    ("punctuation only", "... --- ***", "…… ——", True),
    ("malformed exponent", "The value is 1e+ W.", "值为1e+ W。", None),
    ("unclosed brace", "The value is 10^{3 W.", "值为10^{3 W。", None),
    ("many digits", "Value 123456789012345678901234567890.123456789.", "值123456789012345678901234567890.123456789。", True),
    ("tiny exponent", "The rate is 1e-300.", "速率为" + format(Decimal("1e-300"), "f") + "。", True),
    ("huge exponent", "The rate is 1e+300.", "速率为" + format(Decimal("1e+300"), "f") + "。", True),
    ("nonsense sci", "The value is 10^999999999999999999999.", "值不变。", None),
    ("unicode symbols", "The result is １２３，４５６．７８。", "结果为123，456.78。", True),
    ("mixed direction punctuation", "Cost rose from 1 to 2, fell from 3 to 4; rose by 5.", "成本从1升至2，从3降至4；增加5。", True),
]
for label, source, target, expected in paths:
    checked += 1
    start = time.perf_counter()
    try:
        got = tc._numeric_values_ok(source, target, [])
        elapsed = time.perf_counter() - start
        if expected is not None and got != expected:
            failures.append(("pathological " + label, source[:80], target[:80], expected, got))
        if elapsed > 1.0:
            failures.append(("pathological slow " + label, source[:80], target[:80], "<1s", round(elapsed, 3)))
    except Exception as exc:  # noqa: BLE001
        failures.append(("pathological crash " + label, source[:80], target[:80], "no crash", repr(exc)))

# Long alternating text: value 1 repeats in both directions, so direction
# checking must compare sign distributions instead of rejecting mixed usage.
source_long = " ".join(
    f"The metric {('increased' if i % 2 == 0 else 'decreased')} by {i % 97 + 1}%,"
    for i in range(800))
target_long = " ".join(
    f"指标{('增加了' if i % 2 == 0 else '减少了')}{i % 97 + 1}%，"
    for i in range(800))
checked += 1
start = time.perf_counter()
long_ok = tc._numeric_values_ok(source_long, target_long, [])
elapsed = time.perf_counter() - start
if not long_ok or elapsed > 2.0:
    failures.append(("long alternating numbers", "<800 clauses>", "<800 clauses>", True, (long_ok, round(elapsed, 3))))


# ---------------------------------------------------------------------------
# 5b. Section numbering: Arabic, Chinese and Roman headings across 1..150.
# ---------------------------------------------------------------------------
ZH_DIGITS = "零一二三四五六七八九"


def chinese_number(n):
    if n < 10:
        return ZH_DIGITS[n]
    if n < 20:
        return "十" + (ZH_DIGITS[n % 10] if n % 10 else "")
    if n < 100:
        return ZH_DIGITS[n // 10] + "十" + (ZH_DIGITS[n % 10] if n % 10 else "")
    if n < 1000:
        hundreds, rest = divmod(n, 100)
        text = ZH_DIGITS[hundreds] + "百"
        if rest:
            text += ("零" + (chinese_number(rest) if rest >= 10 else ZH_DIGITS[rest])) if rest < 10 or rest < 100 and rest % 10 == 0 else chinese_number(rest)
        return text
    if n < 10000:
        thousands, rest = divmod(n, 1000)
        text = ZH_DIGITS[thousands] + "千"
        if rest:
            text += ("零" + chinese_number(rest)) if rest < 100 else chinese_number(rest)
        return text
    if n < 100000000:
        high, rest = divmod(n, 10000)
        text = chinese_number(high) + "万"
        if rest:
            text += ("零" if rest < 1000 else "") + chinese_number(rest)
        return text
    raise ValueError(n)


def roman_number(n):
    values = [(1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"), (90, "XC"),
              (50, "L"), (40, "XL"), (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")]
    text = ""
    for value, symbol in values:
        while n >= value:
            text += symbol
            n -= value
    return text


for number in range(1, 151):
    zh = chinese_number(number)
    for label, source, target, expected in [
        ("Chinese heading dot", f"## {number}. Section heading", f"## {zh}、章节标题", True),
        ("Chinese heading no dot", f"## {number} Results", f"## {zh} 结果", True),
        ("Chinese heading tamper", f"## {number} Results", f"## {chinese_number(number + 1)} 结果", False),
        ("Chapter Chinese", f"Chapter {number}", f"第{zh}章", True),
        ("Chapter Chinese tamper", f"Chapter {number}", f"第{chinese_number(number + 1)}章", False),
        ("Arabic heading glued", f"{number}. Introduction", f"{number}.引言", True),
    ]:
        check(f"section {number}: {label}", source, target, expected)

for number in range(1, 51):
    roman = roman_number(number)
    for label, target, expected in [
        ("Roman to Arabic", f"第{number}节", True),
        ("Roman to Chinese", f"第{chinese_number(number)}节", True),
        ("Roman wrong Arabic", f"第{number + 1}节", False),
        ("Roman wrong Chinese", f"第{chinese_number(number + 1)}节", False),
    ]:
        check(f"Roman {roman}: {label}", f"Section {roman}", target, expected)


# ---------------------------------------------------------------------------
# 5c. Chinese numeral integrity: canonical spellings, tampering, invented counts.
# ---------------------------------------------------------------------------
numeric_values = [0, 1, 2, 5, 6, 9, 10, 11, 15, 19, 20, 21, 25, 30, 42, 50, 99,
                  100, 101, 105, 110, 123, 150, 200, 205, 210, 999, 1000, 1001,
                  1010, 1100, 1234, 2025, 2345, 10000, 10005, 12345]
for number in numeric_values:
    zh = chinese_number(number)
    check("Arabic source -> Chinese numeral", f"There are {number} units.", f"共有{zh}台。", True)
    check("Chinese numeral tamper", f"There are {number} units.", f"共有{chinese_number(number + 1)}台。", False)
for number in range(0, 121):
    zh = chinese_number(number)
    phrase = english_number(number)
    check("word source -> Chinese numeral", f"There are {phrase} units.", f"共有{zh}台。", True)
    if number >= 1:
        check("word source -> wrong Chinese", f"There are {phrase} units.", f"共有{chinese_number(number + 1)}台。", False)

for label, source, target, expected in [
    ("invented six", "The efficiency is 42%.", "效率为42%，另有六组。", False),
    ("invented six in percent form", "The efficiency is 42%.", "效率为百分之四十二，另有六组。", False),
    ("invented percentage points", "The efficiency is 42%.", "效率为42%，另有六个百分点。", False),
    ("word five -> six", "There are five units.", "共有六台。", False),
    ("compound twenty-five -> twenty-six", "There are twenty-five units.", "共有二十六台。", False),
    ("3 incorrectly thirty", "There are 3 units.", "共有三十台。", False),
    ("3 incorrectly thirteen", "There are 3 units.", "共有十三台。", False),
    ("negative Chinese numeral", "The temperature is -5 °C.", "温度为负五摄氏度。", True),
    ("decimal Chinese numeral", "The value is 3.14 V.", "该值为三点一四伏。", True),
    ("year digit string", "The year is 2025.", "年份为二零二五年。", True),
    ("article one", "Another method is used.", "另一个方法被使用。", True),
    ("article one kind", "A method is used.", "使用了一种方法。", True),
    ("lexical both", "Both methods are valid.", "两者都有效。", True),
    ("both as two", "Both methods are valid.", "两种方法都有效。", True),
    ("lexical tenfen", "These results are highly significant.", "这些结果十分显著。", True),
    ("lexical consistent", "These results are consistent.", "这些结果一致。", True),
]:
    check("Chinese integrity: " + label, source, target, expected)


# ---------------------------------------------------------------------------
# 5d. Percentiles/percentages: ordinal or magnitude must not multiply by 100.
# ---------------------------------------------------------------------------
def ordinal_suffix(number):
    if 10 <= number % 100 <= 20:
        return "th"
    return {1: "st", 2: "nd", 3: "rd"}.get(number % 10, "th")


for number in [1, 2, 5, 9, 10, 11, 20, 21, 50, 95, 99]:
    source = f"The {number}{ordinal_suffix(number)} percentile is reported."
    for label, target, expected in [
        ("Arabic percentile", f"报告了第{number}百分位数。", True),
        ("Chinese percentile", f"报告了第{chinese_number(number)}百分位数。", True),
        ("Arabic percentile tamper", f"报告了第{number + 1}百分位数。", False),
        ("Chinese percentile tamper", f"报告了第{chinese_number(number + 1)}百分位数。", False),
    ]:
        check(f"percentile {number}: {label}", source, target, expected)
for label, source, target, expected in [
    ("percentage Chinese valid", "The efficiency is 42%.", "效率为百分之四十二。", True),
    ("percentage Chinese tamper", "The efficiency is 42%.", "效率为百分之四十三。", False),
    ("percentage points valid", "The gain is 5 percentage points.", "提高了5个百分点。", True),
    ("percentage points tamper", "The gain is 5 percentage points.", "提高了三个百分点。", False),
    ("permille not thousand times", "The limit is 12‰.", "限值为12‰。", True),
]:
    check("rate word: " + label, source, target, expected)


# ---------------------------------------------------------------------------
# 6. End-to-end normal translation path with deterministic mock model output.
# ---------------------------------------------------------------------------
def translate_mock(source, candidate):
    session = tc.TranslationSession(settings={})
    session.model = "fake"
    with patch.object(tc, "_translate_raw", return_value=(candidate, "stop")):
        output = session.translate(source, threading.Event())
    return output, session.review_blocks, session.last_notices


src = "The measured efficiency increased from 80% to 90% in 2025."
got, reviews, notices = translate_mock(src, "2025年测得效率从80%提高到90%。")
checked += 1
if got != "2025年测得效率从80%提高到90%。" or reviews or notices:
    failures.append(("pipeline valid direction", src, got, "accepted", (reviews, notices)))

got, reviews, notices = translate_mock(src, "2025年测得效率从80%下降到90%。")
checked += 1
if got != src or not notices:
    failures.append(("pipeline flipped direction", src, got, "source + notice", (reviews, notices)))

matrix_src = "The matrix shape is 3 x 10^2 for 6 samples."
got, reviews, notices = translate_mock(matrix_src, "6个样本对应的矩阵形状为3×10^2。")
checked += 1
if got != "6个样本对应的矩阵形状为3×10^2。" or reviews or notices:
    failures.append(("pipeline valid matrix", matrix_src, got, "accepted", (reviews, notices)))

got, reviews, notices = translate_mock(matrix_src, "6个样本对应的矩阵形状为300。")
checked += 1
if got != matrix_src or not notices:
    failures.append(("pipeline matrix evaluated", matrix_src, got, "source + notice", (reviews, notices)))

# Short-text boundaries: one-word sentences need real Chinese; valid terse
# Chinese replies are accepted; unchanged ordinary English prose is rejected.
for short_src, placeholder in [("Thanks.", "OK"), ("Welcome.", "……"), ("Results.", "...")]:
    got, reviews, notices = translate_mock(short_src, placeholder)
    checked += 1
    if got != short_src or not notices:
        failures.append(("pipeline short placeholder", short_src, got, "source + notice", (placeholder, reviews, notices)))
for short_src, valid in [
    ("Thanks.", "谢谢。"), ("Results.", "结果。"), ("This is fine.", "好的。"),
    ("That is acceptable.", "可以。"), ("It is acceptable.", "可以。"),
]:
    got, reviews, notices = translate_mock(short_src, valid)
    checked += 1
    if got != valid or reviews or notices:
        failures.append(("pipeline valid tersely translated", short_src, got, valid, (reviews, notices)))
got, reviews, notices = translate_mock("Voltage collapses rapidly", "Voltage collapses rapidly")
checked += 1
if got != "Voltage collapses rapidly" or not notices:
    failures.append(("pipeline unchanged prose", "short phrase", got, "source + notice", (reviews, notices)))
got, reviews, notices = translate_mock("Voltage collapses rapidly", "快速崩塌")
checked += 1
if got != "快速崩塌" or reviews or notices:
    failures.append(("pipeline valid terse prose", "short phrase", got, "快速崩塌", (reviews, notices)))
got, reviews, notices = translate_mock("OpenDSS.", "OpenDSS.")
checked += 1
if got != "OpenDSS." or reviews or notices:
    failures.append(("pipeline unchanged proper label", "OpenDSS.", got, "OpenDSS.", (reviews, notices)))


# ---------------------------------------------------------------------------
# 7. Second adversarial wave: rates/fractions, Roman variants, strong reversal
#    synonyms, and number-word allowances that must not license inventions.
# ---------------------------------------------------------------------------
for label, source, target, expected in [
    ("percent written as hundred", "The success rate is 100%.", "成功率为百分之百。", True),
    ("permille five", "The concentration is 5‰.", "浓度为千分之五。", True),
    ("basis points three", "The fraction is 0.03%.", "比例为万分之三。", True),
    ("percent zero point five", "The share is 0.5%.", "占比为百分之零点五。", True),
    ("percent one hundred twenty", "The rate is 120%.", "比率为百分之一百二十。", True),
    ("percent hundred tamper", "The success rate is 100%.", "成功率为百分之九十九。", False),
    ("permille tamper", "The concentration is 5‰.", "浓度为千分之六。", False),
    ("huge Chinese yi", "The value is 123456789.", "数值为一亿二千三百四十五万六千七百八十九。", True),
    ("huge Chinese yi tamper", "The value is 123456789.", "数值为一亿二千三百四十五万六千七百八十八。", False),
    ("million Chinese yuan", "The budget is 2500000 yuan.", "预算为二百五十万元。", True),
    ("million Chinese yuan tamper", "The budget is 2500000 yuan.", "预算为二百四十万元。", False),
    ("negative percent Chinese", "The rate is -5%.", "比率为负百分之五。", True),
    ("zero percent Chinese", "Zero percent failed.", "百分之零失败。", True),
    ("hundred percent idiom", "We are hundred percent sure.", "我们百分之百确定。", True),
    ("spelled five percent", "Five percent of units failed.", "百分之五的机组失效。", True),
    ("spelled five percent tamper", "Five percent of units failed.", "百分之六的机组失效。", False),
    ("approximate dozens", "Dozens of units were tested.", "测试了数十台设备。", True),
    ("approximate hundreds", "Hundreds of tests were run.", "进行了数百次测试。", True),
    ("approximate thirty forty", "About thirty or forty units were used.", "使用了三四十台设备。", True),
    ("fraction two thirds", "Two thirds of the samples passed.", "三分之二样本通过。", True),
    ("fraction one third", "One third of the samples passed.", "三分之一样本通过。", True),
    ("fraction three quarters", "Three quarters of the samples passed.", "四分之三样本通过。", True),
    ("fraction three quarters tamper", "Three quarters of the samples passed.", "五分之三样本通过。", False),
]:
    check("second-wave Chinese/rate: " + label, source, target, expected)

for label, source, target, expected in [
    ("lowercase roman heading", "## iv. results", "## 四、结果", True),
    ("lowercase roman heading tamper", "## iv. results", "## 五、结果", False),
    ("Roman appendix", "Appendix II", "附录二", True),
    ("Roman appendix tamper", "Appendix II", "附录三", False),
    ("Roman in parentheses", "Section (IV)", "第四节", True),
    ("multiple headings Chinese", "## 1. Intro\n\n## 2. Methods", "## 第一章 引言\n\n## 第二章 方法", True),
    ("multiple headings tamper", "## 1. Intro\n\n## 2. Methods", "## 第一章 引言\n\n## 第三章 方法", False),
    ("appendix letter", "Appendix A", "Appendix A", True),
    ("appendix letter Chinese", "Appendix A", "附录甲", True),
    ("heading target Arabic ordinal", "1. Introduction", "第1节 引言", True),
    ("heading target Arabic tamper", "1. Introduction", "第2节 引言", False),
    ("Roman hundred to Chinese", "Section C", "第一百节", True),
    ("Roman hundred wrong Chinese", "Section C", "第九十节", False),
    ("subsection decimal same", "2.3.1 Evaluation metric", "2.3.1 评估指标", True),
    ("subsection decimal Chinese", "2.3.1 Evaluation metric", "第2.3.1节 评估指标", True),
]:
    check("second-wave heading: " + label, source, target, expected)

for label, source, target, expected in [
    ("higher to lower Chinese", "Efficiency is higher by 12%.", "效率低于12%。", False),
    ("higher valid Chinese", "Efficiency is higher by 12%.", "效率高出12%。", True),
    ("lower to higher Chinese", "Costs are lower by 8%.", "成本高出8%。", False),
    ("less valid Chinese", "The new cost is less by 8%.", "新成本低于8%。", True),
    ("less flipped Chinese", "The new cost is less by 8%.", "新成本高于8%。", False),
    ("smaller flipped Chinese", "Losses are smaller by 8%.", "损耗高于8%。", False),
    ("surge valid", "Load surged by 30%.", "负荷上涨了30%。", True),
    ("surge flipped", "Load surged by 30%.", "负荷下降了30%。", False),
    ("plummet valid", "The price plummeted by 40%.", "价格暴跌了40%。", True),
    ("plummet flipped", "The price plummeted by 40%.", "价格上涨了40%。", False),
    ("soar valid", "Demand soared by 60%.", "需求激增了60%。", True),
    ("soar flipped", "Demand soared by 60%.", "需求下降了60%。", False),
    ("doubled valid", "The capacity doubled to 200 MW.", "容量翻倍至200 MW。", True),
    ("doubled flipped", "The capacity doubled to 200 MW.", "容量减半至200 MW。", False),
]:
    check("second-wave direction: " + label, source, target, expected)

for label, source, target, expected in [
    ("per second is not ordinal two", "The system samples 10 points per second.", "系统每秒采样10个点，另增加了2%。", False),
    ("one second is time unit", "The system samples 10 points per second.", "系统每秒采样10个点。", True),
    ("modal May is not month five", "May the results improve by 20%?", "结果可能提高20%，其中5项改善。", False),
    ("May month spelled out", "The report was published in May 2025.", "报告于2025年5月发布。", True),
    ("May cohort", "The May cohort included 20 units.", "5月队列包含20台设备。", True),
    ("pronoun one is not count", "One of the methods was tested.", "测试了其中一种方法，另增加1项。", False),
    ("PV2 does not license invented two", "The PV2 inverter was tested.", "PV2逆变器经过测试，另增加2项。", False),
    ("item0 suffix may surface", "item0 $v_0$ item1 $v_1$", "项0 ⟦X0⟧ 项1 ⟦X1⟧", True),
]:
    check("second-wave allowance: " + label, source, target, expected)

for short_src, valid in [
    ("Why?", "为什么？"), ("No.", "不。"), ("Okay.", "好的。"), ("Sorry.", "抱歉。"),
    ("Really?", "真的吗？"), ("Good.", "好。"), ("Done.", "完成。"),
]:
    got, reviews, notices = translate_mock(short_src, valid)
    checked += 1
    if got != valid or reviews or notices:
        failures.append(("second-wave one-word valid", short_src, got, valid, (reviews, notices)))
for short_src, invalid in [("Go.", "OK"), ("Why?", "……"), ("Good.", "OK")]:
    got, reviews, notices = translate_mock(short_src, invalid)
    checked += 1
    if got != short_src or not notices:
        failures.append(("second-wave one-word placeholder", short_src, got, "source + notice", (invalid, reviews, notices)))


print(f"ADVERSARIAL NUMERIC CASES: {checked}, FAILURES: {len(failures)}")
for label, source, target, expected, got in failures[:30]:
    print("FAIL", label, "expected", expected, "got", got)
    print("  SRC:", repr(source))
    print("  TGT:", repr(target))
if failures:
    raise SystemExit(1)
print("ALL ADVERSARIAL NUMERIC/DIRECTION CHECKS PASSED")
