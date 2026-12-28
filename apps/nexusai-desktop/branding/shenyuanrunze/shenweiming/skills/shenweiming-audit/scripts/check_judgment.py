#!/usr/bin/env python3
"""审卫明判断记录的结构性检查器（V1–V12 中可机械判定的部分）。

用法：
    python scripts/check_judgment.py <record.json>

返回：
    0 = PASS（可有 WARN）
    1 = FAIL（有 ERROR）
    2 = 用法错误

每条报错带 V 编号，使「V1–V12」在机器产物里有执行主体，而不只是措辞。

只查结构，不查事实真伪。以下四项永远不由本脚本判定：
  V3  rel(φ) 的数值可靠性（只查有无、是否在 0–1）
  V8  「三次反问」的实质（只查 trace 是否闭合到证据）
  V9  独立性（只查自陈字段齐备；自陈不等于核验）
  事实真伪（由证据与复核人负责）
"""

from __future__ import annotations

import json
import math
import re
import sys
from pathlib import Path

ALLOWED_Q = {"违规", "不规范", "制度空白"}
ALLOWED_METRICS = {"L1", "L2", "cosine", "mahalanobis", "boolean", "ordinal"}
ALLOWED_SUPPORT = {"直接证明", "间接印证", "仅指示方向"}
ALLOWED_DIM_STATUS = {"已锚定", "盲区已声明"}

# 传播式归一化：允许中文写法，但值域是封闭的，避免"取最大值"这类自由文本
PROPAGATE_ALIASES = {
    "max": "max",
    "取最大值": "max",
    "最大值": "max",
    "product": "product",
    "product_independent": "product",
    "独立乘积": "product",
    "乘积": "product",
    "declared": "declared",
    "声明": "declared",
    "自定义": "declared",
}

# 这些词出现在结论里，等于没有结论（SKILL §5 已列为应纠正项）
BANNED_PHRASES = ("管理不到位", "内控意识薄弱", "意识薄弱", "意识不强", "重视不够", "责任心不强")

# v1.2 B2-2：阈值来源四类（命中任一即通过；都不中发 WARN）
# 「经验」「惯例」「自定」不算来源——它们无法追溯、无法复核、无法被推翻。
THRESHOLD_SOURCES = {
    "法定": ("条", "款", "项", "办法", "规定", "细则", "准则"),
    "约定": ("合同", "协议", "约定", "条款"),
    "内部确认": ("确认", "复核", "内部标准", "经批准", "签认"),
    "无阈值声明": ("无阈值", "不可声明", "不适用", "规范集为空", "制度空白", "仅作趋势"),
}

# v1.2 B2-1：失败条件的句式要素（缺项发 WARN；实质仍归人工抽检）
FALSIFIER_COND = ("若", "如果", "一旦", "除非", "假如")
FALSIFIER_FLIP = ("即", "则", "改判", "降", "维持", "推翻", "改为", "不成立")
FALSIFIER_BANNED = ("如发现新证据", "若证据变化", "进一步核实", "根据后续情况", "视情况而定")

PLACEHOLDERS = {"", "无", "无。", "暂无", "不适用", "N/A", "n/a", "-", "—", "待定", "待补", "TODO", "略"}

TOL = 1e-6

REQUIRED_TOP = [
    "case_id",
    "target",
    "norms",
    "gaps",
    "evidence",
    "dimensions",
    "states",
    "difference",
    "attribution",
    "qualification",
    "uncertainty",
    "conclusions",
    "trace",
    "governance",
    "versions",
    "review",
]


# ---------- 基础工具 ----------


def text_ok(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def placeholder(value) -> bool:
    return not text_ok(value) or value.strip() in PLACEHOLDERS


def require_text(errors: list[str], obj: dict, path: str, key: str, v: str = "") -> None:
    if not text_ok(obj.get(key)):
        errors.append(f"{tag(v)}{path}.{key}: 缺少或为空")


def require_real_text(errors: list[str], obj: dict, path: str, key: str, v: str = "") -> None:
    """比 require_text 严：占位词不算填了。"""
    if placeholder(obj.get(key)):
        errors.append(f"{tag(v)}{path}.{key}: 为空或占位词（如「无」「不适用」「待定」），必须写实质内容")


def tag(v: str) -> str:
    return f"[{v}] " if v else ""


def require_list(errors: list[str], obj: dict, path: str, key: str, minimum: int = 1, v: str = "") -> list:
    value = obj.get(key)
    if not isinstance(value, list):
        errors.append(f"{tag(v)}{path}.{key}: 必须是数组")
        return []
    if len(value) < minimum:
        errors.append(f"{tag(v)}{path}.{key}: 至少 {minimum} 项")
    return value


def is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def require_unit_interval(
    errors: list[str], obj: dict, path: str, key: str, v: str = ""
) -> float | None:
    value = obj.get(key)
    if not is_number(value):
        errors.append(f"{tag(v)}{path}.{key}: 必须是 0–1 之间的数")
        return None
    if not 0 <= float(value) <= 1:
        errors.append(f"{tag(v)}{path}.{key}: 必须在 0–1 之间，当前 {value}")
        return None
    return float(value)


def walk_strings(node, path: str = ""):
    if isinstance(node, str):
        yield path, node
    elif isinstance(node, dict):
        for k, val in node.items():
            yield from walk_strings(val, f"{path}.{k}" if path else k)
    elif isinstance(node, list):
        for i, val in enumerate(node):
            yield from walk_strings(val, f"{path}[{i}]")


# ---------- V1 维度覆盖 ----------


def check_dimensions(errors: list[str], data: dict) -> list:
    dims = require_list(errors, data, "dimensions", "dimensions", 1, "V1")
    gaps = data.get("gaps") if isinstance(data.get("gaps"), list) else []
    seen: set[str] = set()

    for i, item in enumerate(dims):
        if not isinstance(item, dict):
            errors.append(f"[V1] dimensions[{i}]: 必须是对象")
            continue
        for key in ("id", "name", "norm_ref"):
            require_text(errors, item, f"dimensions[{i}]", key, "V1")
        dim_id = item.get("id")
        if isinstance(dim_id, str):
            if dim_id in seen:
                errors.append(f"[V1] dimensions[{i}].id: 重复 {dim_id}")
            seen.add(dim_id)

        status = item.get("status")
        if status not in ALLOWED_DIM_STATUS:
            errors.append(
                f"[V1/V2] dimensions[{i}].status: 必须是 {sorted(ALLOWED_DIM_STATUS)} 之一"
                "（取不到证据的维度写「盲区已声明」并填 gap_reason，不得删维）"
            )
        elif status == "盲区已声明":
            require_real_text(errors, item, f"dimensions[{i}]", "gap_reason", "V1")

        # V1 覆盖：每个条款至少被一个维度追到，或进 gaps 表
        refs = item.get("evidence_refs")
        if status == "已锚定" and (not isinstance(refs, list) or not refs):
            errors.append(f"[V2] dimensions[{i}].evidence_refs: 已锚定维必须给出证据引用")
        if refs is not None and not isinstance(refs, list):
            errors.append(f"[V1] dimensions[{i}].evidence_refs: 必须是数组")

    norm_articles = [
        n.get("article") for n in data.get("norms", []) if isinstance(n, dict) and text_ok(n.get("article"))
    ]
    gap_subjects = " ".join(
        str(g.get("subject", "")) for g in gaps if isinstance(g, dict)
    )
    ref_text = " ".join(str(d.get("norm_ref", "")) for d in dims if isinstance(d, dict))
    for article in norm_articles:
        bare = article.replace("（待核）", "").replace("(待核)", "").strip()
        if bare and bare not in ref_text and bare not in gap_subjects:
            errors.append(
                f"[V1] norms「{bare}」未被任何 dimensions.norm_ref 覆盖，也未列入 gaps：补维，或写清为何是空白"
            )

    for i, g in enumerate(gaps):
        if not isinstance(g, dict):
            errors.append(f"[V1] gaps[{i}]: 必须是对象")
            continue
        for key in ("subject", "reason"):
            require_real_text(errors, g, f"gaps[{i}]", key, "V1")

    return dims


# ---------- V2 证据锚定（引用闭合） ----------


def check_evidence(errors: list[str], data: dict) -> set[str]:
    evidence = data.get("evidence")
    if not isinstance(evidence, dict):
        errors.append("[V2] evidence: 必须是对象，含 e1 / e2")
        return set()

    ids: set[str] = set()
    duplicate: set[str] = set()
    for group in ("e1", "e2"):
        items = require_list(errors, evidence, "evidence", group, 1, "V2")
        for i, item in enumerate(items):
            if not isinstance(item, dict):
                errors.append(f"[V2] evidence.{group}[{i}]: 必须是对象")
                continue
            for key in ("id", "name", "location", "obtained_at", "method", "support"):
                require_text(errors, item, f"evidence.{group}[{i}]", key, "V2")
            for key in ("name", "location", "method"):
                if text_ok(item.get(key)) and placeholder(item.get(key)):
                    errors.append(
                        f"[V2] evidence.{group}[{i}].{key}: 是占位词「{item.get(key)}」，证据四要素必须落实"
                    )
            if item.get("support") not in ALLOWED_SUPPORT:
                errors.append(
                    f"[V2] evidence.{group}[{i}].support: 必须是 {sorted(ALLOWED_SUPPORT)} 之一"
                )
            ev_id = item.get("id")
            if text_ok(ev_id):
                if ev_id in ids:
                    duplicate.add(ev_id)
                ids.add(ev_id)
    for dup in sorted(duplicate):
        errors.append(f"[V2] evidence id 重复: {dup}")
    return ids


def resolve(errors: list[str], refs, ids: set[str], path: str, v: str = "V2") -> None:
    if not isinstance(refs, list):
        errors.append(f"{tag(v)}{path}: 必须是数组")
        return
    for j, ref in enumerate(refs):
        if not text_ok(ref):
            errors.append(f"{tag(v)}{path}[{j}]: 引用必须是非空字符串")
        elif ref not in ids:
            errors.append(f"{tag(v)}{path}[{j}]: 悬空引用 {ref}（evidence 里没有这个 id）")


def check_states(errors: list[str], data: dict, dims: list, ids: set[str]) -> None:
    states = data.get("states")
    if not isinstance(states, dict):
        errors.append("[V3] states: 必须是对象，含 actual / norm / rel_phi")
        return
    actual = states.get("actual")
    norm = states.get("norm")
    if not isinstance(actual, list) or not isinstance(norm, list):
        errors.append("[V3] states.actual / states.norm: 必须是数组")
        return
    if len(actual) != len(dims) or len(norm) != len(dims):
        errors.append("[V2] states.actual / states.norm: 必须与 dimensions 数量一致")

    dim_ids = [d.get("id") for d in dims if isinstance(d, dict)]
    for label, arr in (("actual", actual), ("norm", norm)):
        for i, item in enumerate(arr):
            if not isinstance(item, dict):
                errors.append(f"[V3] states.{label}[{i}]: 必须是对象")
                continue
            dim = item.get("dimension")
            if i < len(dim_ids) and dim != dim_ids[i]:
                errors.append(
                    f"[V2] states.{label}[{i}].dimension: 是「{dim}」，但 dimensions[{i}].id 是「{dim_ids[i]}」"
                    "（顺序与 id 必须逐位对齐，否则锚定是假锚定）"
                )
            raw = item.get("value")
            if raw is None or not text_ok(str(raw)):
                errors.append(f"[V3] states.{label}[{i}].value: 缺少或为空")

    # 维度 → 证据：已锚定维必须至少一条「直接证明」证据（这就是 B=1 的可判定写法）
    ev_support = data.get("_support_index", {})
    for i, d in enumerate(dims):
        if not isinstance(d, dict) or d.get("status") != "已锚定":
            continue
        refs = d.get("evidence_refs") or []
        resolved = [r for r in refs if text_ok(r) and r in ids]
        if resolved and not any(ev_support.get(r) == "直接证明" for r in resolved):
            errors.append(
                f"[V2] dimensions[{i}]「{d.get('name', '')}」: 已锚定但引用中没有 support=直接证明 的证据；"
                "只有间接印证/方向指示时，应改判「盲区已声明」并记 U_epistemic"
            )

    norms = data.get("norms")
    empty_norms = isinstance(norms, list) and len(norms) == 0
    rel = states.get("rel_phi")
    if empty_norms:
        # V3 在 N=∅ 时不要求 rel(φ)：空集上的编码可靠性无定义
        if data.get("norm_path") != "制度空白":
            errors.append("[V3] norms 为空时，必须写 norm_path: \"制度空白\"（无条款只能做制度空白分析）")
        if rel is not None:
            errors.append("[V3] norms 为空时 rel_phi 必须为 null（空规范集上无编码可靠性可言）")
        require_real_text(errors, states, "states", "rel_phi_reason", "V3")
    else:
        if rel is None:
            errors.append("[V3] states.rel_phi: 规范非空时必须给出 0–1 的编码可靠性")
        else:
            require_unit_interval(errors, states, "states", "rel_phi", "V3")


# ---------- V4 度量声明 ----------


def check_difference(errors: list[str], warnings: list[str], data: dict) -> dict:
    diff = data.get("difference")
    if not isinstance(diff, dict):
        errors.append("[V4] difference: 必须是对象")
        return {}
    if diff.get("metric") not in ALLOWED_METRICS:
        errors.append(f"[V4] difference.metric: 必须是 {sorted(ALLOWED_METRICS)} 之一")
    require_real_text(errors, diff, "difference", "threshold", "V4")
    require_real_text(errors, diff, "difference", "threshold_source", "V4")

    # v1.2 B2-2：阈值来源必须落在四类内，否则不能当"来源"
    src = diff.get("threshold_source")
    if text_ok(src) and not any(
        k in str(src) for group in THRESHOLD_SOURCES.values() for k in group
    ):
        warnings.append(
            "[V4] difference.threshold_source: 未落入四类来源（法定条款／合同约定／"
            "复核人确认的内部标准／无阈值声明）。「经验」「惯例」「自定」不是来源，"
            "三条皆无时应写「无阈值，仅作趋势描述」"
        )

    sens = require_list(errors, diff, "difference", "sensitivity", 1, "V4")
    metrics_seen: list[str] = []
    for i, item in enumerate(sens):
        if isinstance(item, str):
            errors.append(
                f"[V4] difference.sensitivity[{i}]: 必须是对象 {{metric, reversed, note}}——"
                "只写「未做」「boolean: 1」不算敏感性"
            )
            continue
        if not isinstance(item, dict):
            errors.append(f"[V4] difference.sensitivity[{i}]: 必须是对象")
            continue
        if item.get("metric") not in ALLOWED_METRICS:
            errors.append(f"[V4] difference.sensitivity[{i}].metric: 必须是 {sorted(ALLOWED_METRICS)} 之一")
        else:
            metrics_seen.append(item["metric"])
        if not isinstance(item.get("reversed"), bool):
            errors.append(f"[V4] difference.sensitivity[{i}].reversed: 必须是 true / false（换度量后结论是否反转）")
        require_real_text(errors, item, f"difference.sensitivity[{i}]", "note", "V4")

    if (
        len(sens) == 1
        and metrics_seen
        and metrics_seen[0] == diff.get("metric")
        and not text_ok(diff.get("sensitivity_note"))
    ):
        errors.append(
            "[V4] 只报了一种度量时，必须写 difference.sensitivity_note 说明为何只有一种适用"
        )
    return diff


# ---------- V5 归因分层 ----------


def check_attribution(errors: list[str], data: dict, diff: dict) -> None:
    attr = data.get("attribution")
    if not isinstance(attr, dict):
        errors.append("[V5] attribution: 必须是对象")
        return
    buckets = {}
    for key in ("endo", "exo", "norm", "residual"):
        buckets[key] = require_list(errors, attr, "attribution", key, 0, "V5")
    require_real_text(errors, attr, "attribution", "do_boundary", "V5")

    value = diff.get("value") if isinstance(diff, dict) else None
    no_difference = value in (0, "0", 0.0, None, "无差异")
    if not no_difference and all(len(v) == 0 for v in buckets.values()):
        errors.append(
            "[V5] 已声明差异（difference.value 非 0），但 attribution 四类全空：未分解的归因不算数"
        )


# ---------- V6 定性有据 ----------


def check_qualification(errors: list[str], warnings: list[str], data: dict, conclusion_ids: set[str]) -> None:
    qual = data.get("qualification")
    if not isinstance(qual, dict):
        errors.append("[V6] qualification: 必须是对象")
        return
    qtype = qual.get("type")
    if qtype not in ALLOWED_Q:
        errors.append(f"[V6] qualification.type: 必须是 {sorted(ALLOWED_Q)} 之一")

    require_real_text(errors, qual, "qualification", "reasoning", "V6")

    reasoning = qual.get("reasoning")
    if text_ok(reasoning):
        hits = [p for p in BANNED_PHRASES if p in reasoning]
        hits = [p for p in hits if not any(p != q and p in q for q in hits)]
        for phrase in hits:
            warnings.append(
                f"[V6] qualification.reasoning 含「{phrase}」：§5 列为应纠正表述，"
                "请落到具体环节、岗位、流程、后果与依据（若为引用判例，请加引号并说明）"
            )

    if qtype == "违规":
        require_real_text(errors, qual, "qualification", "clause", "V6")
    elif qtype == "不规范":
        require_real_text(errors, qual, "qualification", "locus", "V6")
    elif qtype == "制度空白":
        require_real_text(errors, qual, "qualification", "proposal", "V6")

    ref = qual.get("conclusion_ref")
    if not text_ok(ref):
        errors.append("[V6] qualification.conclusion_ref: 必须指向 conclusions 里的某条结论 id")
    elif ref not in conclusion_ids:
        errors.append(f"[V6] qualification.conclusion_ref: {ref} 不在 conclusions 中")

    # v1.2 B2-4：定性三分测试（有条款？有流程要求？应有而无？）
    norms = data.get("norms") if isinstance(data.get("norms"), list) else []
    if qtype == "违规" and not norms:
        errors.append(
            "[V6] qualification.type=违规 但 norms 为空：无条款不得判违规；"
            "应改判「不规范」或「制度空白」，或先补规范"
        )
    if qtype == "制度空白" and norms:
        warnings.append(
            "[V6] qualification.type=制度空白 但 norms 非空：先确认是否实为「违规/不规范」；"
            "制度空白只提制度建设建议，不追责"
        )


# ---------- V7 不确定性 ----------


def check_uncertainty(errors: list[str], warnings: list[str], data: dict, dims: list) -> None:
    unc = data.get("uncertainty")
    if not isinstance(unc, dict):
        errors.append("[V7] uncertainty: 必须是对象")
        return
    parts: dict[str, float] = {}
    for key in ("epistemic", "aleatory", "normative", "model"):
        value = require_unit_interval(errors, unc, "uncertainty", key, "V7")
        if value is not None:
            parts[key] = value
    total = require_unit_interval(errors, unc, "uncertainty", "total", "V7")
    conf = require_unit_interval(errors, unc, "uncertainty", "confidence", "V7")

    propagate = str(unc.get("propagate", "")).strip()
    mode = PROPAGATE_ALIASES.get(propagate)
    if mode is None:
        errors.append(
            f"[V7] uncertainty.propagate: 必须是 {sorted(PROPAGATE_ALIASES)} 之一（传播式必须可复算）"
        )
    elif total is not None and len(parts) == 4:
        if mode == "max":
            expect = max(parts.values())
            if abs(expect - total) > TOL:
                errors.append(f"[V7] total={total} 与 propagate=max 的复算值 {expect:.6f} 不一致")
        elif mode == "product":
            expect = 1.0 - math.prod(1.0 - v for v in parts.values())
            if abs(expect - total) > TOL:
                errors.append(f"[V7] total={total} 与 propagate=product 的复算值 {expect:.6f} 不一致")
        else:
            require_real_text(errors, unc, "uncertainty", "formula", "V7")
            # v1.2 B2-3：自定义传播式是逃生门，必须留签认人，否则又成了自定规则
            if placeholder(unc.get("declared_signed_by")):
                errors.append(
                    "[V7] propagate=declared：自定义传播式必须由复核人签认，"
                    "在 uncertainty.declared_signed_by 写明签认人；未签认的自定义式不算数"
                )
            warnings.append(
                "[V7] propagate=declared：脚本无法复算 total，需人工核对 formula 与 total 一致"
            )

    if total is not None and conf is not None:
        form = unc.get("confidence_form", "1-U")
        if form in ("1-U", "1-u", None, ""):
            if abs(conf - (1.0 - total)) > TOL:
                errors.append(f"[V7] confidence={conf} 与 1−total={1.0 - total:.6f} 不一致（confidence_form 默认 1−U）")
        elif not text_ok(form):
            errors.append("[V7] uncertainty.confidence_form: 非默认形式时必须写明")

    blind = [
        d.get("id", f"dimensions[{i}]")
        for i, d in enumerate(dims)
        if isinstance(d, dict) and d.get("status") == "盲区已声明"
    ]
    if blind and parts.get("epistemic", 0.0) == 0.0:
        errors.append(
            f"[V7] 存在盲区维 {blind}，但 epistemic=0：盲区必须计入认知不确定性"
        )


# ---------- V8 可追溯（结论 ↔ 追踪双向闭合） ----------


def check_conclusions_trace(errors: list[str], warnings: list[str], data: dict, ids: set[str]) -> set[str]:
    cons = require_list(errors, data, "conclusions", "conclusions", 1, "V8")
    conclusion_ids: set[str] = set()
    for i, item in enumerate(cons):
        if not isinstance(item, dict):
            errors.append(f"[V8] conclusions[{i}]: 必须是对象")
            continue
        require_text(errors, item, f"conclusions[{i}]", "id", "V8")
        require_text(errors, item, f"conclusions[{i}]", "statement", "V8")
        cid = item.get("id")
        if text_ok(cid):
            if cid in conclusion_ids:
                errors.append(f"[V8] conclusions[{i}].id: 重复 {cid}")
            conclusion_ids.add(cid)

    trace = require_list(errors, data, "trace", "trace", 1, "V8")
    traced: set[str] = set()
    for i, item in enumerate(trace):
        if not isinstance(item, dict):
            errors.append(f"[V8] trace[{i}]: 必须是对象")
            continue
        require_text(errors, item, f"trace[{i}]", "conclusion", "V8")
        cid = item.get("conclusion_id")
        if not text_ok(cid):
            errors.append(f"[V8] trace[{i}].conclusion_id: 必须绑定 conclusions 里的 id")
        elif cid not in conclusion_ids:
            errors.append(f"[V8] trace[{i}].conclusion_id: {cid} 不在 conclusions 中")
        else:
            traced.add(cid)
        resolve(errors, item.get("evidence_refs"), ids, f"trace[{i}].evidence_refs", "V8")
        if not item.get("evidence_refs"):
            errors.append(f"[V8] trace[{i}].evidence_refs: 不能为空")
        path = item.get("path")
        if not isinstance(path, list) or len(path) < 3:
            errors.append(
                f"[V8] trace[{i}].path: 至少三步（结论 → 中间判断 → 证据）；"
                "两步只等于重复结论，逆向走不通"
            )

    untraced = conclusion_ids - traced
    if untraced:
        errors.append(f"[V8] 结论未建追溯: {sorted(untraced)}")
    return conclusion_ids


# ---------- V10 闭环 ----------


def check_governance(errors: list[str], data: dict) -> None:
    gov = data.get("governance")
    if not isinstance(gov, dict):
        errors.append("[V10] governance: 必须是对象")
        return
    require_real_text(errors, gov, "governance", "gamma", "V10")
    require_real_text(errors, gov, "governance", "kappa", "V10")
    next_dims = require_list(errors, gov, "governance", "next_dimensions", 1, "V10")
    for i, item in enumerate(next_dims):
        if not isinstance(item, str) or placeholder(item):
            errors.append(
                f"[V10] governance.next_dimensions[{i}]: 必须是具体维度名——"
                "κ 要能驱动下次 d 的定义，写「加强管理」不算"
            )


# ---------- V9 独立性 ----------


def check_independence(errors: list[str], warnings: list[str], data: dict) -> None:
    ind = data.get("independence")
    if not isinstance(ind, dict):
        errors.append("[V9] independence: 必须是对象")
        return
    keys = ("i1", "i2", "i3", "i4", "i5")
    for key in keys:
        if not isinstance(ind.get(key), bool):
            errors.append(f"[V9] independence.{key}: 必须是 true / false")
    if not all(ind.get(key) is True for key in keys):
        if not text_ok(ind.get("notes")):
            errors.append("[V9] independence.notes: 任一 I 未通过时必须说明理由")
    if all(ind.get(key) is True for key in keys):
        warnings.append("[V9] 独立性为填报者自陈，未经第二方核验；对外件仍需人工签认")


# ---------- V11 可证伪 ----------


def check_falsifier(errors: list[str], warnings: list[str], data: dict) -> None:
    trace = data.get("trace")
    if not isinstance(trace, list):
        return
    for i, item in enumerate(trace):
        if not isinstance(item, dict):
            continue
        require_real_text(errors, item, f"trace[{i}]", "falsifier", "V11")
        text = item.get("falsifier")
        if not text_ok(text):
            continue
        # v1.2 B2-1：句式近检查（WARN，不判 ERROR——实质靠人工抽检）
        t = str(text)
        if not any(k in t for k in FALSIFIER_COND):
            warnings.append(
                f"[V11] trace[{i}].falsifier: 未见条件词（若/如果/一旦/除非），可能不是可执行的反驳条件"
            )
        if not any(k in t for k in FALSIFIER_FLIP):
            warnings.append(
                f"[V11] trace[{i}].falsifier: 未见改判方向（即/则/改判/降/维持/推翻），读者无法判断改不改口"
            )
        hits = [b for b in FALSIFIER_BANNED if b in t]
        if hits:
            warnings.append(
                f"[V11] trace[{i}].falsifier: 含套话「{hits[0]}」——须指到具体材料、具体取值与改判方向"
            )


# ---------- V12 版本 ----------


def check_versions(errors: list[str], warnings: list[str], data: dict) -> None:
    ver = data.get("versions")
    if not isinstance(ver, dict):
        errors.append("[V12] versions: 必须是对象")
        return
    require_text(errors, ver, "versions", "axioms", "V12")
    if text_ok(ver.get("axioms")) and not re.search(r"(v\d|V\d|代|版)", ver["axioms"]):
        errors.append('[V12] versions.axioms: 必须带版本（如 "CAS-Axioms v0.1-merged"、"三代"）')
    require_text(errors, ver, "versions", "norms_verified_at", "V12")
    require_text(errors, ver, "versions", "agent", "V12")

    # 裸 A1：形态 A 后跟数字，且其后不接「（…）」版本标注
    bare = re.compile(r"(?<![A-Za-z0-9])A\d+(?![A-Za-z0-9])")
    for path, value in walk_strings(data):
        if path.startswith("_") or path == "_note":
            continue
        for m in bare.finditer(value):
            tail = value[m.end() : m.end() + 1]
            if tail not in ("（", "("):
                errors.append(f"[V12] {path}: 出现裸公理引用「{m.group(0)}」，须写成「…（原A1，三代）」形式")

    review = data.get("review") if isinstance(data.get("review"), dict) else {}
    if review.get("external") is True:
        for n in data.get("norms", []) or []:
            if isinstance(n, dict) and ("待核" in str(n.get("verified_at", "")) or "待核" in str(n.get("source", ""))):
                errors.append("[V12] review.external=true 时不得含待核条款：对外件先补核或降级")


def check_review(errors: list[str], data: dict) -> None:
    rev = data.get("review")
    if not isinstance(rev, dict):
        errors.append("review: 必须是对象")
        return
    require_text(errors, rev, "review", "prepared_by")
    if not isinstance(rev.get("external"), bool):
        errors.append("review.external: 必须是 true / false")
    if rev.get("external") is True:
        require_text(errors, rev, "review", "reviewed_by")
        require_text(errors, rev, "review", "signed_at")


# ---------- 入口 ----------


def main() -> int:
    if len(sys.argv) != 2:
        print("用法: py check_judgment.py <record.json>")
        return 2

    path = Path(sys.argv[1])
    if not path.exists():
        print(f"FAIL: 文件不存在: {path}")
        return 1

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001 - 报告原始解析错误
        print(f"FAIL: JSON 解析失败: {exc}")
        return 1

    if not isinstance(data, dict):
        print("FAIL: 顶层必须是 JSON 对象")
        return 1

    errors: list[str] = []
    warnings: list[str] = []

    for key in REQUIRED_TOP:
        if key not in data:
            errors.append(f"缺少顶层字段: {key}")

    if not text_ok(data.get("case_id")):
        errors.append("case_id: 缺少或为空")
    if not text_ok(data.get("target")):
        errors.append("[V1] target: 缺少或为空——T 未定义，先问清要判断什么")

    norms = data.get("norms")
    if not isinstance(norms, list):
        errors.append("[V3] norms: 必须是数组（无条款时给空数组并写 norm_path）")
        norms = []
    for i, item in enumerate(norms):
        if not isinstance(item, dict):
            errors.append(f"[V3] norms[{i}]: 必须是对象")
            continue
        for key in ("name", "article", "version", "verified_at", "source"):
            require_text(errors, item, f"norms[{i}]", key, "V3")
        if "待核" in str(item.get("verified_at", "")) or "待核" in str(item.get("source", "")):
            warnings.append(f"[V3/V12] norms[{i}]: 引用尚未核验（待核），对外输出前必须补核")

    ids = check_evidence(errors, data)
    # 供维度「已锚定」判定使用：证据 id → 支持强度
    support_index: dict[str, str] = {}
    for group in ("e1", "e2"):
        items = data.get("evidence", {}).get(group, []) if isinstance(data.get("evidence"), dict) else []
        for item in items:
            if isinstance(item, dict) and text_ok(item.get("id")):
                support_index[item["id"]] = str(item.get("support", ""))
    data["_support_index"] = support_index

    dims = check_dimensions(errors, data)
    for i, d in enumerate(dims):
        if isinstance(d, dict) and isinstance(d.get("evidence_refs"), list):
            resolve(errors, d["evidence_refs"], ids, f"dimensions[{i}].evidence_refs", "V2")
    check_states(errors, data, dims, ids)
    diff = check_difference(errors, warnings, data)
    check_attribution(errors, data, diff)
    conclusion_ids = check_conclusions_trace(errors, warnings, data, ids)
    check_qualification(errors, warnings, data, conclusion_ids)
    check_uncertainty(errors, warnings, data, dims)
    check_governance(errors, data)
    check_independence(errors, warnings, data)
    check_falsifier(errors, warnings, data)
    check_versions(errors, warnings, data)
    check_review(errors, data)

    print(f"{'PASS' if not errors else 'FAIL'}: {path}")
    for warning in warnings:
        print(f"WARN  {warning}")
    for error in errors:
        print(f"ERROR {error}")

    if not errors:
        print(
            "可机械判定的部分通过（V1、V2、V4、V5、V6、V7、V8、V10、V11、V12；V3 仅查有无与取值域）。\n"
            "未判定：V9 独立性（自陈）、V3 编码可靠性数值、「三次反问」实质、事实真伪——仍需人工复核。"
        )
        return 0
    print(f"共 {len(errors)} 项错误；补不出的，写进缺口表（gaps），不要硬填。")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
