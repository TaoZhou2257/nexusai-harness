# -*- coding: utf-8 -*-
"""prose_check.py —— 「给人看」形态自检（J-44 输出规范的辅助件）

为什么有这个脚本
    「用实务语言」是一条形容词，不是判据：它没有通过/不通过，所以它从不报警。
    本脚本把它翻译成能跑的数：把「底稿体」与「汇报体」分开，提醒写作者按读者改写。

两种模式（不许混用，混用就是这次失效的形态）
    talk  —— 发给人的对话回复。查得严：表格要少、编号要少、句子要长一点像话。
    paper —— 落盘的底稿／纪要／报告。审计底稿本来就该有表，查得松：只拦符号堆叠与术语堆叠。

用法
    python prose_check.py <文件> --mode talk [--allow "判据,回归"]
    python prose_check.py --selftest            # 回归：语料目录里正例必过、反例必挂
    python prose_check.py <文件> --json         # 机器可读

退出码
    0 通过    1 不通过    2 用法错误

边界（必须与能力一起申报）
    本脚本只查**形态**：表格占比、条目密度、加粗密度、符号密度、术语堆叠、句长、段长。
    它查不出「通顺但空洞」，也查不出「说人话但在骗人」。
    形态过了不等于说人话；形态不过则一定不像话。
"""

import json
import os
import re
import sys

sys.stdout.reconfigure(encoding="utf-8")

# 常见内部黑话：对外行没有信息量，出现在句子里代替了论证
JARGON = [
    "档位", "落层", "落位", "可回源", "回读", "在役", "反向构造", "颗粒度", "抓手",
    "赋能", "归一化", "切片", "切法", "跑通", "打通", "链路", "硬约束", "申领",
    "举证", "事实档位", "原子化", "显性化", "元假设", "熔断", "三层穿透", "公理",
    "范式", "口径统一", "落笔方", "决断方", "外援方", "注入单", "争点", "交叉校验",
    "原件层", "库层", "适格", "准据", "档位④", "自证", "回执", "台账行", "交付物",
    "判据", "应然", "实然", "门禁", "回归", "落盘", "落版", "闸门",
]

THRESHOLDS = {
    # 指标名: (talk 上限, paper 上限, 单位说明)
    "表格行占比": (0.05, 0.45, "以 | 开头的行 / 非空行"),
    "条目行占比": (0.30, 0.70, "以 - 1. ① 开头的行 / 非空行"),
    "加粗密度": (2.0, 12.0, "散文行里 ** 次数 / 千汉字"),
    "符号密度": (5.0, 15.0, "散文行里 ｜→＝〔〕`# 次数 / 千汉字"),
    "术语密度": (10.0, 14.0, "散文行里黑话命中 / 千汉字"),
    "平均句长": (60.0, 70.0, "汉字数 / 句末标点数"),
    "平均段长": (260.0, 400.0, "汉字数 / 段落数"),
}


def measure(text: str, allow=()) -> dict:
    allow = set(allow or ())
    han = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    han = max(han, 1)
    lines = [ln for ln in text.splitlines() if ln.strip()]
    n_lines = max(len(lines), 1)

    table = sum(1 for ln in lines if ln.strip().startswith("|"))
    bullet = sum(
        1
        for ln in lines
        if re.match(r"^\s*(?:[-*+]\s|\d+[.)、]\s?|[①-⑳]|\[\d+\])", ln)
    )
    # 加粗／符号／术语只量**成段散文**：表格行、条目行、标题行、引用行都算结构，不算文风
    STRUCT = re.compile(r"^\s*(?:\||[-*+]\s|\d+[.)、]\s?|[①-⑳]|\[\d+\]|>|#)")
    prose = "\n".join(ln for ln in lines if not STRUCT.match(ln))
    bold = prose.count("**")
    sym = sum(prose.count(c) for c in "｜→＝〔〕`#")
    jargon = sum(prose.count(w) for w in JARGON if w not in allow)
    sentences = max(len(re.findall(r"[。！？]", text)), 1)
    paras = [p for p in re.split(r"\n\s*\n", text) if p.strip()]
    para_han = [
        sum(1 for ch in p if "\u4e00" <= ch <= "\u9fff") for p in paras
    ]
    para_han = [x for x in para_han if x > 0] or [0]

    return {
        "字数": han,
        "表格行占比": table / n_lines,
        "条目行占比": bullet / n_lines,
        "加粗密度": bold * 1000 / han,
        "符号密度": sym * 1000 / han,
        "术语密度": jargon * 1000 / han,
        "平均句长": han / sentences,
        "平均段长": sum(para_han) / len(para_han),
        "_命中术语": sorted({w for w in JARGON if w in text and w not in allow}),
    }


def judge(m: dict, mode: str):
    idx = 0 if mode == "talk" else 1
    rows, fails = [], []
    for name, th in THRESHOLDS.items():
        val, limit = m[name], th[idx]
        ok = val <= limit
        rows.append((name, val, limit, th[2], ok))
        if not ok:
            fails.append(name)
    return rows, fails


def show(rows, m, mode, path):
    label = "对话回复" if mode == "talk" else "落盘底稿"
    print(f"文件：{path}")
    print(f"模式：{mode}（{label}）｜汉字 {m['字数']}")
    print("-" * 58)
    for name, val, limit, unit, ok in rows:
        mark = "过" if ok else "不过"
        print(f"  {mark:2} {name:8} {val:8.2f}  上限 {limit:7.2f}   （{unit}）")
    print("-" * 58)
    if m["_命中术语"]:
        print("  命中黑话：" + "、".join(m["_命中术语"][:12]))
    return [r[0] for r in rows if not r[4]]


def main(argv):
    if "--selftest" in argv:
        return selftest()
    if len(argv) < 2:
        print(__doc__)
        return 2
    path = argv[1]
    mode = "talk"
    if "--mode" in argv:
        mode = argv[argv.index("--mode") + 1]
    if mode not in ("talk", "paper"):
        print("--mode 只能是 talk 或 paper")
        return 2
    if not os.path.exists(path):
        print(f"找不到文件：{path}")
        return 2

    allow = ()
    if "--allow" in argv:
        i = argv.index("--allow")
        if i + 1 >= len(argv):
            print("--allow 后面要跟词，如 --allow \"判据,回归\"")
            return 2
        allow = tuple(x for x in re.split(r"[,，、\s]+", argv[i + 1]) if x)

    text = open(path, encoding="utf-8").read()
    m = measure(text, allow)
    rows, fails = judge(m, mode)

    if "--json" in argv:
        print(json.dumps({"文件": path, "模式": mode, "允许词": list(allow), "指标": m, "不通过": fails},
                         ensure_ascii=False, indent=2))
        return 1 if fails else 0

    fails = show(rows, m, mode, path)
    if fails:
        print(f"\n不通过：{'、'.join(fails)}")
        print("改法：把表格换成句子；把「一、二、三」换成转折与过渡；")
        print("      拆长句；删掉只对自己有意义的行话。")
        return 1
    print("\n通过：形态像话。注意——形态过了不等于说人话，最后一眼还得人看。")
    return 0


def selftest():
    """回归三件：正例必须过、反例必须挂、盲区必须过（过才证明边界诚实）。"""
    base = os.path.join(os.path.dirname(os.path.abspath(__file__)), "语料")
    pos = [f for f in os.listdir(base) if f.startswith("正例")]
    neg = [f for f in os.listdir(base) if f.startswith("反例")]
    blind = [f for f in os.listdir(base) if f.startswith("盲区")]
    if not pos or not neg:
        print(f"回归不合格：正例 {len(pos)} 条、反例 {len(neg)} 条，两类都要有")
        return 1

    bad = 0
    for f in sorted(pos):
        m = measure(open(os.path.join(base, f), encoding="utf-8").read())
        _, fails = judge(m, "talk")
        print(f"正例 {f}: {'通过' if not fails else '挂了 → ' + '、'.join(fails)}")
        bad += bool(fails)
    for f in sorted(neg):
        m = measure(open(os.path.join(base, f), encoding="utf-8").read())
        _, fails = judge(m, "talk")
        print(f"反例 {f}: {'按预期挂掉 → ' + '、'.join(fails) if fails else '竟然通过了（判据太松）'}")
        bad += (not fails)
    for f in sorted(blind):
        m = measure(open(os.path.join(base, f), encoding="utf-8").read())
        _, fails = judge(m, "talk")
        verdict = "通过 → 已知盲区，须人审" if not fails else "被拦下（意外，说明它其实带形态毛病）"
        print(f"盲区 {f}: {verdict}")
        bad += bool(fails)
    print(f"\n回归{'合格' if bad == 0 else f'不合格：{bad} 例不符'}")
    print(f"样本：正例 {len(pos)}／反例 {len(neg)}／盲区 {len(blind)}。"
          "语料每加一条，判据才长一寸；样本少时判据脆。")
    return 0 if bad == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
