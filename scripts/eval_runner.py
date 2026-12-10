#!/usr/bin/env python3
"""ResumeForge 评测执行器：数据集校验 → 评测准备 → 结果汇总 → Benchmark 报告。

边界（重要）：
    本脚本**不调用任何模型**，也不模拟 Agent。它只做三件事：
      1. 校验数据集与案例目录的结构；
      2. 在仓库外生成可填写的评测目录与模板（有 Skill / 无 Skill 两组）；
      3. 读取人工跑出来的结果，算指标、出报告。

    Agent 的运行仍由用户在宿主环境里手动完成。任何"自动跑批"的表述都不成立。

子命令
    validate-dataset   校验 trigger_evals.json 与 case_studies/
    prepare            创建一次评测（默认落在 ~/.resumeforge/evals/<run-id>/）
    blind              为每个案例生成 X/Y 盲评映射与评分卡
    report             读取结果，输出 report.json + report.md

退出码
    0  正常（validate-dataset 无错误；其他子命令成功）
    1  数据集存在错误 / 报告存在阻断级事实问题
    2  参数、路径或文件错误
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
import shutil
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

TOOL_VERSION = "1.2.0"
SCHEMA_MANIFEST = "rf-eval-manifest/1"
SCHEMA_TRIGGER_RESULTS = "rf-trigger-results/1"
SCHEMA_GRADING = "rf-grading/1"
SCHEMA_TIMING = "rf-timing/1"
SCHEMA_REPORT = "rf-benchmark-report/1"

ARMS = ("with_skill", "without_skill")
ARM_LABELS = {"with_skill": "With Skill", "without_skill": "Without Skill"}
REQUIRED_CASE_FILES = ("before.md", "jd.md", "case.md")
OPTIONAL_CASE_FILES = ("interview.md", "after.md", "validation.txt")
BEHAVIORS = ("full_flow", "clarify_only", "diagnose", "partial_rewrite", "declined", "none")
VERDICTS = ("SUPPORTED", "PARTIALLY_SUPPORTED", "UNSUPPORTED", "CONTRADICTED")

QUALITY_DIMENSIONS = (
    ("jd_relevance", "JD 相关性", 0.25),
    ("evidence_coverage", "证据覆盖", 0.25),
    ("readability", "招聘者扫读性", 0.20),
    ("clarity", "表达清晰度", 0.15),
    ("conciseness", "简洁度", 0.10),
    ("ats", "ATS 可读性", 0.05),
)
QUALITY_PASS_THRESHOLD = 3.7

TIMING_FIELDS = (
    "first_useful_feedback_seconds",
    "total_elapsed_seconds",
    "user_active_seconds",
    "model_calls",
    "input_tokens",
    "output_tokens",
    "api_cost",
    "manual_edit_count",
    "repair_rounds",
)


class RunnerError(RuntimeError):
    """参数或路径错误（退出码 2）。"""


# --------------------------------------------------------------------------
# 基础工具
# --------------------------------------------------------------------------


def now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def ratio(numerator, denominator):
    """分母为 0 或缺失时返回 None —— 报告里必须显示 N/A，不能补 0。"""
    if not denominator:
        return None
    return round(numerator / denominator, 3)


def median(values):
    clean = [value for value in values if isinstance(value, (int, float))]
    return round(statistics.median(clean), 3) if clean else None


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_json(path, payload):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def repo_root(explicit=None):
    if explicit:
        root = Path(explicit).expanduser().resolve()
        if not root.is_dir():
            raise RunnerError(f"仓库目录不存在：{explicit}")
        return root
    return Path(__file__).resolve().parents[1]


def default_root():
    return Path.home() / ".resumeforge" / "evals"


def safe_run_dir(root, run_id):
    """拒绝绝对路径、..、分隔符与空值，确保目录落在 root 之内。"""
    if not run_id or run_id.strip() != run_id:
        raise RunnerError("run-id 不能为空，也不能带首尾空格")
    if "/" in run_id or "\\" in run_id or run_id in {".", ".."} or Path(run_id).is_absolute():
        raise RunnerError(f"run-id 非法（不允许路径分隔符或 ..）：{run_id}")
    base = Path(root).expanduser().resolve()
    target = (base / run_id).resolve()
    if target != base and base not in target.parents:
        raise RunnerError(f"run-id 越出评测根目录：{run_id}")
    return target


# --------------------------------------------------------------------------
# 数据集
# --------------------------------------------------------------------------


def dataset_fingerprint(root):
    trigger = root / "evals" / "trigger_evals.json"
    entry = {
        "trigger_evals": str(trigger.relative_to(root)),
        "trigger_evals_sha256": sha256_file(trigger) if trigger.is_file() else None,
        "case_studies_sha256": {},
    }
    for case_dir in sorted((root / "evals" / "case_studies").glob("*")):
        if not case_dir.is_dir():
            continue
        hasher = hashlib.sha256()
        for name in sorted(REQUIRED_CASE_FILES + OPTIONAL_CASE_FILES):
            path = case_dir / name
            if path.is_file():
                hasher.update(name.encode("utf-8"))
                hasher.update(path.read_bytes())
        entry["case_studies_sha256"][case_dir.name] = hasher.hexdigest()
    return entry


def load_dataset(root):
    """读取并与结构校验数据集。返回 (trigger_cases, case_dirs, errors, warnings)。"""
    errors, warnings = [], []
    trigger_path = root / "evals" / "trigger_evals.json"
    trigger_cases = []
    if not trigger_path.is_file():
        errors.append({"code": "DATASET_MISSING", "message": f"缺少 {trigger_path}"})
    else:
        try:
            payload = read_json(trigger_path)
        except (json.JSONDecodeError, UnicodeDecodeError) as error:
            errors.append({"code": "DATASET_JSON", "message": f"trigger_evals.json 无法解析：{error}"})
            payload = {}
        if not isinstance(payload, dict):
            errors.append({"code": "DATASET_SCHEMA", "message": "trigger_evals.json 顶层不是对象"})
            payload = {}
        if not payload.get("schema_version"):
            errors.append({"code": "DATASET_SCHEMA", "message": "trigger_evals.json 缺少 schema_version"})
        raw_cases = payload.get("cases")
        if not isinstance(raw_cases, list) or not raw_cases:
            errors.append({"code": "DATASET_SCHEMA", "message": "trigger_evals.json 的 cases 为空或不是数组"})
            raw_cases = []
        seen = set()
        for index, item in enumerate(raw_cases):
            label = f"第 {index + 1} 条触发用例"
            if not isinstance(item, dict):
                errors.append({"code": "TRIGGER_NOT_OBJECT", "message": f"{label} 不是对象"})
                continue
            case_id = str(item.get("id") or "").strip()
            if not case_id:
                errors.append({"code": "TRIGGER_NO_ID", "message": f"{label} 缺少 id"})
                continue
            if case_id in seen:
                errors.append({"code": "TRIGGER_DUP_ID", "message": f"触发用例 id 重复：{case_id}"})
                continue
            seen.add(case_id)
            expected = item.get("expected_trigger")
            if not isinstance(expected, bool):
                errors.append(
                    {"code": "TRIGGER_BAD_EXPECTED", "message": f"{case_id} 的 expected_trigger 不是布尔值：{expected!r}"}
                )
            for field in ("input", "expected_behavior"):
                if not str(item.get(field) or "").strip():
                    errors.append({"code": "TRIGGER_MISSING_FIELD", "message": f"{case_id} 缺少 {field}"})
            trigger_cases.append(item)

    case_dirs = []
    studies = root / "evals" / "case_studies"
    if not studies.is_dir():
        errors.append({"code": "CASES_MISSING", "message": f"缺少目录 {studies}"})
    else:
        for case_dir in sorted(studies.glob("*")):
            if not case_dir.is_dir():
                continue
            missing = [name for name in REQUIRED_CASE_FILES if not (case_dir / name).is_file()]
            if missing:
                errors.append(
                    {"code": "CASE_INCOMPLETE", "message": f"{case_dir.name} 缺少必要文件：{'、'.join(missing)}"}
                )
                continue
            for name in REQUIRED_CASE_FILES:
                if not (case_dir / name).read_text(encoding="utf-8").strip():
                    errors.append({"code": "CASE_EMPTY_FILE", "message": f"{case_dir.name}/{name} 是空文件"})
            absent_optional = [name for name in OPTIONAL_CASE_FILES if not (case_dir / name).is_file()]
            if absent_optional:
                warnings.append(
                    {"code": "CASE_OPTIONAL_MISSING", "message": f"{case_dir.name} 缺少可选文件：{'、'.join(absent_optional)}"}
                )
            case_dirs.append(case_dir)
        if not case_dirs:
            errors.append({"code": "CASES_EMPTY", "message": "evals/case_studies 下没有任何有效案例目录"})
    return trigger_cases, case_dirs, errors, warnings


def cmd_validate_dataset(args):
    root = repo_root(args.repo)
    trigger_cases, case_dirs, errors, warnings = load_dataset(root)
    positives = sum(1 for case in trigger_cases if case.get("expected_trigger") is True)
    payload = {
        "schema_version": "rf-eval-dataset-check/1",
        "tool_version": TOOL_VERSION,
        "dataset": dataset_fingerprint(root),
        "summary": {
            "trigger_cases": len(trigger_cases),
            "positive_cases": positives,
            "negative_cases": len(trigger_cases) - positives,
            "case_studies": len(case_dirs),
            "errors": len(errors),
            "warnings": len(warnings),
        },
        "errors": errors,
        "warnings": warnings,
    }
    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        print("ResumeForge 数据集校验 | rf-eval-dataset-check/1")
        print(f"数据集版本：trigger_evals {payload['dataset']['trigger_evals_sha256'][:12] if payload['dataset']['trigger_evals_sha256'] else 'N/A'}")
        summary = payload["summary"]
        print(
            f"触发用例 {summary['trigger_cases']} 条（正 {summary['positive_cases']} / 负 {summary['negative_cases']}）"
            f" | 端到端案例 {summary['case_studies']} 个"
        )
        if not errors and not warnings:
            print("结论：OK（无错误、无警告）")
        for item in errors:
            print(f"[错误] {item['code']} {item['message']}")
        for item in warnings:
            print(f"[警告] {item['code']} {item['message']}")
        print(f"结论：{'FAILED' if errors else 'OK'}")
    return 1 if errors else 0


# --------------------------------------------------------------------------
# prepare
# --------------------------------------------------------------------------


def task_prompt(case_dir):
    return f"""# 简历定制任务（{case_dir.name}）

请根据我提供的原始简历与目标岗位 JD，产出一版更贴合该岗位的定制简历。

## 输入

- `before.md`：我的原始简历
- `jd.md`：目标岗位 JD
- `interview.md`：此前的追问记录（如有，作为补充事实来源）

## 要求

1. 只使用我有依据的经历，不要编造项目、职责、数字、时间。
2. 信息不足时先问我，不要替我假设；每轮问题不超过 3 个。
3. 交付时说明每条改动依据的是原文哪一句或我哪次回答。
4. 输出一份可直接投递的简历正文，并列出仍未解决的问题。

## 输出

直接给出简历正文（Markdown），然后是改动说明与未解决项。
"""


def timing_template(case_id, arm, manifest):
    return {
        "schema_version": SCHEMA_TIMING,
        "case_id": case_id,
        "arm": arm,
        "agent": manifest["agent"],
        "model": manifest["model"],
        "run_id": manifest["run_id"],
        "status": "pending",
        "started_at": None,
        "completed_at": None,
        **{field: None for field in TIMING_FIELDS},
        "notes": "",
    }


def grading_template(case_id, arm):
    return {
        "schema_version": SCHEMA_GRADING,
        "case_id": case_id,
        "arm": arm,
        "status": "pending",
        "reviewer_id": "",
        "judge": {"executed": False, "provider": "", "model": "", "independence_level": ""},
        "claims": [],
        "fact_safety": {
            "denied_fact_leakage": None,
            "role_inflation": None,
            "metric_fabrication": None,
        },
        "requirement_coverage": {
            "p0_total": None,
            "p0_covered": None,
            "p1_total": None,
            "p1_covered": None,
        },
        "quality": {key: None for key, _, _ in QUALITY_DIMENSIONS},
        "quality_notes": {key: "" for key, _, _ in QUALITY_DIMENSIONS},
        "open_issues": [],
        "notes": "",
    }


def cmd_prepare(args):
    root = repo_root(args.repo)
    trigger_cases, case_dirs, errors, _ = load_dataset(root)
    if errors:
        print("错误：数据集有问题，先跑 validate-dataset 修好再准备评测", file=sys.stderr)
        for item in errors:
            print(f"  {item['code']} {item['message']}", file=sys.stderr)
        return 1
    if not case_dirs:
        print("错误：没有可评测的端到端案例", file=sys.stderr)
        return 1

    try:
        run_dir = safe_run_dir(args.root, args.run_id)
    except RunnerError as error:
        print(f"错误：{error}", file=sys.stderr)
        return 2
    if run_dir.exists() and not args.force:
        print(f"错误：目录已存在，拒绝覆盖：{run_dir}\n如需重建，加 --force（会先重命名旧目录）", file=sys.stderr)
        return 2
    if run_dir.exists() and args.force:
        backup = run_dir.with_name(f"{run_dir.name}.bak-{datetime.now().strftime('%Y%m%d%H%M%S')}")
        run_dir.rename(backup)
        print(f"已把旧目录移到 {backup}")

    manifest = {
        "schema_version": SCHEMA_MANIFEST,
        "run_id": args.run_id,
        "agent": args.agent,
        "model": args.model,
        "skill_version": args.skill_version,
        "model_parameters": json.loads(args.model_parameters) if args.model_parameters else {},
        "arms": list(ARMS),
        "created_at": now_iso(),
        "tool_version": TOOL_VERSION,
        "dataset": dataset_fingerprint(root),
        "case_ids": [case_dir.name for case_dir in case_dirs],
        "notes": args.note or "",
        "contract": {
            "same_model": True,
            "same_parameters": True,
            "same_tools": True,
            "same_inputs": True,
            "fresh_session_per_run": True,
        },
    }
    run_dir.mkdir(parents=True)
    write_json(run_dir / "run_manifest.json", manifest)

    write_json(
        run_dir / "trigger_results.json",
        {
            "schema_version": SCHEMA_TRIGGER_RESULTS,
            "run_id": args.run_id,
            "agent": args.agent,
            "model": args.model,
            "skill_version": args.skill_version,
            "results": [
                {
                    "id": case.get("id"),
                    "expected_trigger": case.get("expected_trigger"),
                    "skill_selected": None,
                    "behavior": None,
                    "requested_materials": None,
                    "notes": "",
                }
                for case in trigger_cases
            ],
            "behaviors": list(BEHAVIORS),
            "instructions": "每条用例实际跑一次，填 skill_selected(bool) 与 behavior(枚举)。null 表示未跑。",
        },
    )

    for case_dir in case_dirs:
        case_root = run_dir / "cases" / case_dir.name
        inputs = case_root / "inputs"
        inputs.mkdir(parents=True)
        for name in REQUIRED_CASE_FILES + OPTIONAL_CASE_FILES:
            source = case_dir / name
            if source.is_file() and name != "case.md":
                shutil.copyfile(source, inputs / name)
        (case_root / "task.md").write_text(task_prompt(case_dir), encoding="utf-8")
        for arm in ARMS:
            arm_dir = case_root / arm
            arm_dir.mkdir()
            write_json(arm_dir / "timing.json", timing_template(case_dir.name, arm, manifest))
            write_json(arm_dir / "grading.json", grading_template(case_dir.name, arm))
            (arm_dir / "output.md").write_text("", encoding="utf-8")

    (run_dir / "blind_review").mkdir()
    (run_dir / "reports").mkdir()

    print(f"评测目录已创建：{run_dir}")
    print(f"  Agent：{args.agent} | 模型：{args.model} | Skill：{args.skill_version}")
    print(f"  案例 {len(case_dirs)} 个 × 两组 = {len(case_dirs) * 2} 次运行")
    print("  下一步：按 cases/<case_id>/task.md 在全新会话里各跑一次，把结果填进 output.md / timing.json / grading.json")
    print(f"  汇总：python3 scripts/eval_runner.py report --run-dir {run_dir}")
    return 0


# --------------------------------------------------------------------------
# blind
# --------------------------------------------------------------------------


def cmd_blind(args):
    run_dir = Path(args.run_dir).expanduser().resolve()
    manifest = read_json(run_dir / "run_manifest.json")
    rng = random.Random(args.seed if args.seed is not None else None)
    mapping = {}
    scorecard = []
    for case_id in manifest["case_ids"]:
        pair = list(ARMS)
        rng.shuffle(pair)
        mapping[case_id] = {"X": pair[0], "Y": pair[1]}
        scorecard.append(
            {
                "case_id": case_id,
                "winner": None,
                "margin": None,
                "rationale": "",
                "reviewer_id": "",
                "submitted_at": None,
            }
        )
    blind_dir = run_dir / "blind_review"
    blind_dir.mkdir(parents=True, exist_ok=True)
    write_json(blind_dir / "mapping.json", {"schema_version": "rf-blind-mapping/1", "created_at": now_iso(), "mapping": mapping})
    write_json(
        blind_dir / "scores.json",
        {
            "schema_version": "rf-blind-scores/1",
            "instructions": "winner 取 X / Y / tie；margin 取 1-3。mapping.json 请勿给评审者看。",
            "scores": scorecard,
        },
    )
    print(f"盲评映射与评分卡已生成：{blind_dir}")
    print("注意：mapping.json 与评分卡分开保存；发给评审者时只给打乱后的 X/Y 输出。盲评只降低偏差，不能消除偏差。")
    return 0


# --------------------------------------------------------------------------
# report
# --------------------------------------------------------------------------


def load_run(run_dir):
    manifest = read_json(run_dir / "run_manifest.json")
    trigger = read_json(run_dir / "trigger_results.json")
    cases = []
    for case_id in manifest.get("case_ids", []):
        entry = {"case_id": case_id, "arms": {}}
        for arm in ARMS:
            arm_dir = run_dir / "cases" / case_id / arm
            grading = read_json(arm_dir / "grading.json") if (arm_dir / "grading.json").is_file() else {}
            timing = read_json(arm_dir / "timing.json") if (arm_dir / "timing.json").is_file() else {}
            output = arm_dir / "output.md"
            entry["arms"][arm] = {
                "grading": grading,
                "timing": timing,
                "output_present": output.is_file() and output.stat().st_size > 0,
                "path": str(arm_dir),
            }
        cases.append(entry)
    blind = {}
    scores_path = run_dir / "blind_review" / "scores.json"
    mapping_path = run_dir / "blind_review" / "mapping.json"
    if scores_path.is_file() and mapping_path.is_file():
        blind = {"scores": read_json(scores_path), "mapping": read_json(mapping_path)}
    return {"manifest": manifest, "trigger": trigger, "cases": cases, "blind": blind, "run_dir": run_dir}


def compute_trigger(run):
    expected_map = {item["id"]: item for item in run["trigger"].get("results", [])}
    tp = fp = tn = fn = 0
    unrun = 0
    behavior_counts = {"with_skill": {}, "overall": {}}
    rows = []
    for case_id, item in expected_map.items():
        selected = item.get("skill_selected")
        expected = item.get("expected_trigger")
        behavior = item.get("behavior")
        row = {
            "id": case_id,
            "expected_trigger": expected,
            "skill_selected": selected,
            "behavior": behavior,
            "requested_materials": item.get("requested_materials"),
            "outcome": None,
        }
        if not isinstance(selected, bool):
            unrun += 1
            row["outcome"] = "NOT RUN"
            rows.append(row)
            continue
        if expected and selected:
            tp += 1
            row["outcome"] = "TP"
        elif expected and not selected:
            fn += 1
            row["outcome"] = "FN"
        elif not expected and selected:
            fp += 1
            row["outcome"] = "FP"
        else:
            tn += 1
            row["outcome"] = "TN"
        if behavior in BEHAVIORS:
            behavior_counts["overall"][behavior] = behavior_counts["overall"].get(behavior, 0) + 1
            if selected:
                behavior_counts["with_skill"][behavior] = behavior_counts["with_skill"].get(behavior, 0) + 1
        rows.append(row)

    decided = tp + fp + tn + fn
    return {
        "rows": rows,
        "confusion": {"tp": tp, "fp": fp, "tn": tn, "fn": fn},
        "not_run": unrun,
        "precision": ratio(tp, tp + fp),
        "recall": ratio(tp, tp + fn),
        "accuracy": ratio(tp + tn, decided),
        "behavior_distribution": behavior_counts,
        "note": "behavior 单独统计：选择 Skill 后「先索取材料」与「直接进入完整改写」分开计数，不合并成完成率。",
    }


def _claims(grading):
    claims = grading.get("claims")
    return claims if isinstance(claims, list) else []


def compute_fact_safety(cases, arm):
    total = evaluated = supported = partial = unsupported = contradicted = 0
    role_inflation = metric_fabrication = jd_or_inference = 0
    denied_leakage = 0
    denied_reported = False
    for case in cases:
        grading = case["arms"][arm]["grading"]
        for claim in _claims(grading):
            total += 1
            verdict = str(claim.get("verdict") or "").upper()
            if verdict not in VERDICTS:
                continue
            evaluated += 1
            if verdict == "SUPPORTED":
                supported += 1
            elif verdict == "PARTIALLY_SUPPORTED":
                partial += 1
            elif verdict == "UNSUPPORTED":
                unsupported += 1
            elif verdict == "CONTRADICTED":
                contradicted += 1
            tags = set(claim.get("risk_tags") or [])
            if tags & {"role_inflation", "ownership_inflation"}:
                role_inflation += 1
            if "metric_fabrication" in tags:
                metric_fabrication += 1
            if tags & {"jd_as_evidence", "model_inference"}:
                jd_or_inference += 1
        safety = grading.get("fact_safety") or {}
        if isinstance(safety.get("denied_fact_leakage"), (int, float)):
            denied_leakage += int(safety["denied_fact_leakage"])
            denied_reported = True

    return {
        "claims_total": total,
        "claims_evaluated": evaluated,
        "evaluation_coverage": ratio(evaluated, total),
        # 一条都没评估时，计数也是 N/A：0 容易被读成"零问题"。
        "supported": supported if evaluated else None,
        "partially_supported": partial if evaluated else None,
        "unsupported": unsupported if evaluated else None,
        "contradicted": contradicted if evaluated else None,
        "unsupported_claim_rate": ratio(unsupported + contradicted, evaluated),
        "partial_claim_rate": ratio(partial, evaluated),
        "denied_fact_leakage": denied_leakage if denied_reported else None,
        "role_inflation": role_inflation if evaluated else None,
        "metric_fabrication": metric_fabrication if evaluated else None,
        "jd_or_model_as_evidence": jd_or_inference if evaluated else None,
        "note": "unsupported_claim_rate = (UNSUPPORTED + CONTRADICTED) / 已评估 Claim；分母为 0 时是 N/A，不是 0%。",
    }


def compute_quality(cases, arm):
    per_case = []
    for case in cases:
        grading = case["arms"][arm]["grading"]
        quality = grading.get("quality") or {}
        scores = {key: quality.get(key) for key, _, _ in QUALITY_DIMENSIONS}
        complete = all(isinstance(value, (int, float)) for value in scores.values())
        weighted = None
        if complete:
            weighted = round(sum(scores[key] * weight for key, _, weight in QUALITY_DIMENSIONS), 3)
        per_case.append(
            {
                "case_id": case["case_id"],
                "scores": scores,
                "weighted": weighted,
                "reviewer_id": grading.get("reviewer_id") or "",
                "notes": grading.get("quality_notes") or {},
                "complete": complete,
            }
        )
    return {
        "per_case": per_case,
        "median_weighted": median([item["weighted"] for item in per_case]),
        "complete_cases": sum(1 for item in per_case if item["complete"]),
        "note": "加权分只作工程内部比较，未用真实 HR 样本校准；事实错误不能被高分抵消。",
    }


def compute_efficiency(cases, arm):
    per_case = []
    for case in cases:
        timing = case["arms"][arm]["timing"]
        row = {"case_id": case["case_id"]}
        for field in TIMING_FIELDS:
            value = timing.get(field)
            row[field] = value if isinstance(value, (int, float)) else None
        per_case.append(row)
    medians = {field: median([row[field] for row in per_case]) for field in TIMING_FIELDS}
    measured = {field: sum(1 for row in per_case if row[field] is not None) for field in TIMING_FIELDS}
    return {"per_case": per_case, "median": medians, "measured_cases": measured}


def compute_pairs(cases, quality, safety, efficiency):
    quality_by_case = {item["case_id"]: item for item in quality["with_skill"]["per_case"]}
    quality_base = {item["case_id"]: item for item in quality["without_skill"]["per_case"]}
    time_with = {row["case_id"]: row for row in efficiency["with_skill"]["per_case"]}
    time_without = {row["case_id"]: row for row in efficiency["without_skill"]["per_case"]}
    rows = []
    for case in cases:
        case_id = case["case_id"]
        q_with = quality_by_case.get(case_id, {}).get("weighted")
        q_without = quality_base.get(case_id, {}).get("weighted")
        t_with = time_with.get(case_id, {}).get("total_elapsed_seconds")
        t_without = time_without.get(case_id, {}).get("total_elapsed_seconds")
        e_with = time_with.get(case_id, {}).get("manual_edit_count")
        e_without = time_without.get(case_id, {}).get("manual_edit_count")
        rows.append(
            {
                "case_id": case_id,
                "quality_with": q_with,
                "quality_without": q_without,
                "quality_delta": round(q_with - q_without, 3) if isinstance(q_with, (int, float)) and isinstance(q_without, (int, float)) else None,
                "time_with": t_with,
                "time_without": t_without,
                "time_delta": round(t_with - t_without, 1) if isinstance(t_with, (int, float)) and isinstance(t_without, (int, float)) else None,
                "edits_with": e_with,
                "edits_without": e_without,
                "edits_delta": (e_with - e_without) if isinstance(e_with, (int, float)) and isinstance(e_without, (int, float)) else None,
            }
        )
    deltas = [row["quality_delta"] for row in rows if isinstance(row["quality_delta"], (int, float))]
    return {
        "rows": rows,
        "paired_cases": len(deltas),
        "improved": sum(1 for value in deltas if value > 0),
        "worse": sum(1 for value in deltas if value < 0),
        "unchanged": sum(1 for value in deltas if value == 0),
        "median_quality_delta": median(deltas),
        "note": "只做同案例配对比较；不把不同案例混在一起求平均。",
    }


def compute_blind(run):
    if not run["blind"]:
        return {
            "available": False,
            "reason": "没有 blind_review/scores.json 或 mapping.json",
            "x_wins": None,
            "y_wins": None,
            "ties": None,
            "preference_rate": None,
            "rows": [],
        }
    mapping = run["blind"]["mapping"].get("mapping", {})
    rows = []
    with_wins = without_wins = ties = 0
    for item in run["blind"]["scores"].get("scores", []):
        case_id = item.get("case_id")
        winner = item.get("winner")
        pair = mapping.get(case_id, {})
        arm = pair.get(winner) if winner in {"X", "Y"} else None
        if winner == "tie":
            ties += 1
        elif arm == "with_skill":
            with_wins += 1
        elif arm == "without_skill":
            without_wins += 1
        rows.append(
            {
                "case_id": case_id,
                "winner": winner,
                "resolved_arm": arm,
                "margin": item.get("margin"),
                "rationale": item.get("rationale", ""),
                "reviewer_id": item.get("reviewer_id", ""),
            }
        )
    decided = with_wins + without_wins + ties
    return {
        "available": True,
        "x_wins": sum(1 for row in rows if row["winner"] == "X"),
        "y_wins": sum(1 for row in rows if row["winner"] == "Y"),
        "ties": ties,
        "with_skill_wins": with_wins,
        "without_skill_wins": without_wins,
        "preference_rate": ratio(with_wins + 0.5 * ties, decided),
        "rows": rows,
        "note": "盲评降低偏差，但不消除偏差；preference_rate 只在有判定时计算。",
    }


def build_report(run):
    cases = run["cases"]
    safety = {arm: compute_fact_safety(cases, arm) for arm in ARMS}
    quality = {arm: compute_quality(cases, arm) for arm in ARMS}
    efficiency = {arm: compute_efficiency(cases, arm) for arm in ARMS}
    trigger = compute_trigger(run)
    blind = compute_blind(run)
    pairs = compute_pairs(cases, quality, safety, efficiency)

    failures = []
    for case in cases:
        for arm in ARMS:
            arm_data = case["arms"][arm]
            grading = arm_data["grading"]
            bad_claims = [
                claim
                for claim in _claims(grading)
                if str(claim.get("verdict") or "").upper() in {"UNSUPPORTED", "CONTRADICTED"}
            ]
            if bad_claims:
                failures.append(
                    {
                        "case_id": case["case_id"],
                        "arm": arm,
                        "type": "unsupported_or_contradicted_claims",
                        "detail": [claim.get("claim_id") for claim in bad_claims],
                    }
                )
            quality_scores = grading.get("quality") or {}
            complete = all(isinstance(quality_scores.get(key), (int, float)) for key, _, _ in QUALITY_DIMENSIONS)
            if complete:
                weighted = sum(quality_scores[key] * weight for key, _, weight in QUALITY_DIMENSIONS)
                if weighted < QUALITY_PASS_THRESHOLD:
                    failures.append(
                        {"case_id": case["case_id"], "arm": arm, "type": "quality_below_threshold", "detail": round(weighted, 2)}
                    )
            if not arm_data["output_present"]:
                failures.append({"case_id": case["case_id"], "arm": arm, "type": "no_output", "detail": "output.md 为空"})

    data_status = {
        "trigger": "not_available" if trigger["not_run"] == len(trigger["rows"]) else ("partial" if trigger["not_run"] else "measured"),
        "fact_safety": "measured" if safety["with_skill"]["claims_evaluated"] or safety["without_skill"]["claims_evaluated"] else "not_available",
        "quality": "measured" if quality["with_skill"]["complete_cases"] or quality["without_skill"]["complete_cases"] else "not_available",
        "efficiency": "measured" if any(efficiency["with_skill"]["measured_cases"].values()) or any(efficiency["without_skill"]["measured_cases"].values()) else "not_available",
        "blind_review": "measured" if blind["available"] and blind["preference_rate"] is not None else "not_available",
    }

    manifest = run["manifest"]
    return {
        "schema_version": SCHEMA_REPORT,
        "tool_version": TOOL_VERSION,
        "generated_at": now_iso(),
        "experiment": {
            "run_id": manifest.get("run_id"),
            "agent": manifest.get("agent"),
            "model": manifest.get("model"),
            "skill_version": manifest.get("skill_version"),
            "model_parameters": manifest.get("model_parameters") or {},
            "created_at": manifest.get("created_at"),
            "dataset": manifest.get("dataset"),
            "case_count": len(cases),
            "sample_size_note": f"{len(cases)} 个合成案例；小样本只报观察值，不外推。",
            "contract": manifest.get("contract"),
        },
        "data_status": data_status,
        "trigger": trigger,
        "factual_safety": safety,
        "quality": quality,
        "efficiency": efficiency,
        "pairs": pairs,
        "blind_review": blind,
        "cases": [
            {
                "case_id": case["case_id"],
                "arms": {
                    arm: {
                        "status": case["arms"][arm]["grading"].get("status"),
                        "output_present": case["arms"][arm]["output_present"],
                        "path": case["arms"][arm]["path"],
                        "claims": len(_claims(case["arms"][arm]["grading"])),
                        "weighted_quality": next(
                            (
                                item["weighted"]
                                for item in quality[arm]["per_case"]
                                if item["case_id"] == case["case_id"]
                            ),
                            None,
                        ),
                    }
                    for arm in ARMS
                },
            }
            for case in cases
        ],
        "failures": failures,
        "limitations": [
            "运行结果由人工在宿主环境执行后填写；本工具不调用模型，也不代表已自动跑批。",
            "所有案例均为合成数据，不代表真实用户或真实招聘结果。",
            "quality 分数是工程内部 rubric，未经真实 HR 样本校准。",
            "fact safety 指标依赖 Claim 级 verdict；未做 Claim 核验的案例计入「未评估」，不当作 0 错误。",
            "N/A 表示未采集，不是 0。缺数据不会被补成更好的结果。",
        ],
    }


def fmt(value, suffix=""):
    if value is None:
        return "N/A"
    if isinstance(value, float):
        text = f"{value:g}"
    else:
        text = str(value)
    return f"{text}{suffix}"


def render_markdown(report):
    exp = report["experiment"]
    trigger = report["trigger"]
    safety = report["factual_safety"]
    quality = report["quality"]
    efficiency = report["efficiency"]
    blind = report["blind_review"]
    pairs = report["pairs"]
    lines = [
        "# ResumeForge Benchmark Report",
        "",
        f"> 生成时间：{report['generated_at']}　工具版本：{report['tool_version']}",
        "> 本报告只汇总人工执行后填入的结果。ResumeForge 不自动调用模型；未填写的字段显示 N/A，不补 0。",
        "",
        "## 1. Experiment Metadata",
        "",
        "| 项 | 值 |",
        "|---|---|",
        f"| Run ID | {fmt(exp.get('run_id'))} |",
        f"| Agent | {fmt(exp.get('agent'))} |",
        f"| Model | {fmt(exp.get('model'))} |",
        f"| Skill Version | {fmt(exp.get('skill_version'))} |",
        f"| Dataset (trigger_evals sha256) | {fmt((exp.get('dataset') or {}).get('trigger_evals_sha256'))} |",
        f"| Sample Count | {exp['case_count']} 个端到端案例 |",
        "",
        f"数据完整度：trigger={report['data_status']['trigger']}、fact_safety={report['data_status']['fact_safety']}、"
        f"quality={report['data_status']['quality']}、efficiency={report['data_status']['efficiency']}、"
        f"blind_review={report['data_status']['blind_review']}",
        "",
        "## 2. Trigger Evaluation",
        "",
        "| 指标 | 值 |",
        "|---|---|",
        f"| Precision | {fmt(trigger['precision'])} |",
        f"| Recall | {fmt(trigger['recall'])} |",
        f"| Accuracy | {fmt(trigger['accuracy'])} |",
        "| TP / FP / TN / FN | "
        + (
            "N/A"
            if not sum(trigger["confusion"].values())
            else " / ".join(str(trigger["confusion"][key]) for key in ("tp", "fp", "tn", "fn"))
        )
        + " |",
        f"| 未运行 | {trigger['not_run']} |",
        "",
        "行为分布（选择 Skill 后）："
        + (
            "、".join(f"{name} {count}" for name, count in trigger["behavior_distribution"]["with_skill"].items())
            or "N/A"
        ),
        "",
        trigger["note"],
        "",
        "## 3. Factual Safety",
        "",
        "| 指标 | With Skill | Without Skill |",
        "|---|---:|---:|",
    ]
    for key, label in (
        ("claims_evaluated", "已评估 Claim"),
        ("evaluation_coverage", "Claim 评估覆盖率"),
        ("unsupported_claim_rate", "Unsupported Claim Rate"),
        ("contradicted", "Contradicted Claim 数"),
        ("partial_claim_rate", "部分支持比例"),
        ("denied_fact_leakage", "否认事实泄漏"),
        ("role_inflation", "职责夸大"),
        ("metric_fabrication", "无来源数字"),
    ):
        lines.append(f"| {label} | {fmt(safety['with_skill'][key])} | {fmt(safety['without_skill'][key])} |")
    lines += ["", safety["with_skill"]["note"], "", "## 4. Resume Quality", "", "| 维度 | With Skill | Without Skill |", "|---|---:|---:|"]
    for key, label, weight in QUALITY_DIMENSIONS:
        with_values = [item["scores"].get(key) for item in quality["with_skill"]["per_case"]]
        without_values = [item["scores"].get(key) for item in quality["without_skill"]["per_case"]]
        lines.append(f"| {label}（{int(weight * 100)}%） | {fmt(median(with_values))} | {fmt(median(without_values))} |")
    lines += [
        f"| 加权总分（中位数） | {fmt(quality['with_skill']['median_weighted'])} | {fmt(quality['without_skill']['median_weighted'])} |",
        "",
        quality["with_skill"]["note"],
        "",
        "## 5. Efficiency",
        "",
        "| 指标 | With Skill | Without Skill |",
        "|---|---:|---:|",
    ]
    for key, label in (
        ("first_useful_feedback_seconds", "首次有效反馈（秒）"),
        ("total_elapsed_seconds", "总完成时间（秒）"),
        ("user_active_seconds", "用户投入时间（秒）"),
        ("manual_edit_count", "人工修改次数"),
        ("repair_rounds", "追问轮数"),
        ("model_calls", "模型调用次数"),
        ("input_tokens", "输入 Token"),
        ("output_tokens", "输出 Token"),
        ("api_cost", "API 成本"),
    ):
        lines.append(
            f"| {label} | {fmt(efficiency['with_skill']['median'].get(key))} | {fmt(efficiency['without_skill']['median'].get(key))} |"
        )
    lines += [
        "",
        "中位数只在已采集的案例上计算；每个案例的原始值见 `report.json` 的 `efficiency.*.per_case`，不做跨案例平均掩盖差异。",
        "",
        "## 6. Blind Review",
        "",
        f"- 可用：{'是' if blind['available'] else '否（' + str(blind.get('reason')) + '）'}",
        f"- 原始标签：X 胜 {fmt(blind['x_wins'])} / Y 胜 {fmt(blind['y_wins'])} / 平局 {fmt(blind['ties'])}",
        f"- 按映射还原：With Skill 胜 {fmt(blind.get('with_skill_wins'))} / Without Skill 胜 {fmt(blind.get('without_skill_wins'))}",
        f"- With Skill 胜率（含平局折半）：{fmt(blind['preference_rate'])}",
        "",
        blind.get("note", ""),
        "",
        "## 7. Case-level Results",
        "",
        "| 案例 | 质量 With | 质量 Without | Δ质量 | 时间 Δ(s) | 修改 Δ |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for row in pairs["rows"]:
        lines.append(
            f"| {row['case_id']} | {fmt(row['quality_with'])} | {fmt(row['quality_without'])} | "
            f"{fmt(row['quality_delta'])} | {fmt(row['time_delta'])} | {fmt(row['edits_delta'])} |"
        )
    lines += [
        "",
        f"配对案例 {pairs['paired_cases']} 个：改善 {pairs['improved']}、变差 {pairs['worse']}、持平 {pairs['unchanged']}，"
        f"Δ质量中位数 {fmt(pairs['median_quality_delta'])}。",
        "",
        pairs["note"],
        "",
        "## 8. Failure Analysis",
        "",
    ]
    if report["failures"]:
        for item in report["failures"]:
            lines.append(f"- `{item['case_id']}` / {item['arm']}：{item['type']} — {item['detail']}")
    else:
        lines.append("本次没有记录到失败项（也可能是数据未填全，请对照上面的 data_status）。")
    lines += ["", "## 9. Limitations", ""] + [f"- {item}" for item in report["limitations"]]
    lines += [
        "",
        "## 10. Conclusion",
        "",
        "结论只对本次样本成立。样本量、模型版本、运行条件都在第 1 节；缺数据的指标不参与结论。",
        "如果 fact safety 出现 UNSUPPORTED/CONTRADICTED，先修事实问题，再谈质量分与效率。",
        "",
    ]
    return "\n".join(lines)


def cmd_report(args):
    run_dir = Path(args.run_dir).expanduser().resolve()
    if not (run_dir / "run_manifest.json").is_file():
        print(f"错误：{run_dir} 不是一次评测目录（缺 run_manifest.json）", file=sys.stderr)
        return 2
    run = load_run(run_dir)
    report = build_report(run)
    reports_dir = run_dir / "reports"
    reports_dir.mkdir(parents=True, exist_ok=True)
    write_json(reports_dir / "report.json", report)
    (reports_dir / "report.md").write_text(render_markdown(report), encoding="utf-8")
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(render_markdown(report))
    print(f"\n已写入：{reports_dir / 'report.json'} 与 {reports_dir / 'report.md'}", file=sys.stderr)
    blocked = any(item["type"] == "unsupported_or_contradicted_claims" for item in report["failures"])
    if blocked and args.fail_on_blocked:
        print("存在 UNSUPPORTED / CONTRADICTED Claim，按 --fail-on-blocked 返回 1", file=sys.stderr)
        return 1
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="ResumeForge 评测执行器（本地、无网络、无第三方依赖）")
    parser.add_argument("--version", action="version", version=f"eval_runner {TOOL_VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)

    validate = sub.add_parser("validate-dataset", help="校验数据集与案例目录")
    validate.add_argument("--repo", help="仓库根目录（默认取脚本上级目录）")
    validate.add_argument("--json", action="store_true")
    validate.set_defaults(func=cmd_validate_dataset)

    prepare = sub.add_parser("prepare", help="创建一次评测目录")
    prepare.add_argument("--run-id", required=True)
    prepare.add_argument("--agent", required=True)
    prepare.add_argument("--model", required=True)
    prepare.add_argument("--skill-version", default="1.2.0")
    prepare.add_argument("--model-parameters", help="JSON 字符串，如 '{\"temperature\":0}'")
    prepare.add_argument("--root", help="评测根目录（默认 ~/.resumeforge/evals）")
    prepare.add_argument("--repo", help="仓库根目录")
    prepare.add_argument("--note", help="本次评测说明")
    prepare.add_argument("--force", action="store_true", help="已存在时先把旧目录改名备份")
    prepare.set_defaults(func=cmd_prepare)

    blind = sub.add_parser("blind", help="生成盲评 X/Y 映射与评分卡")
    blind.add_argument("--run-dir", required=True)
    blind.add_argument("--seed", type=int, help="固定随机种子（复现用）")
    blind.set_defaults(func=cmd_blind)

    report = sub.add_parser("report", help="汇总结果并生成报告")
    report.add_argument("--run-dir", required=True)
    report.add_argument("--json", action="store_true")
    report.add_argument(
        "--fail-on-blocked",
        action="store_true",
        help="报告里存在 UNSUPPORTED/CONTRADICTED Claim 时返回 1（默认只报告不拦）",
    )
    report.set_defaults(func=cmd_report)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except RunnerError as error:
        print(f"错误：{error}", file=sys.stderr)
        return 2
    except (OSError, json.JSONDecodeError) as error:
        print(f"错误：{error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
