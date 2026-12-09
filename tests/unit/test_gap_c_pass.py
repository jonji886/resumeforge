"""C 组（P1 真实试跑缺陷修复）回归测试。

钉住六条行为：
1. JD 标题行不进 requirements（analyze_jd_basic）；
2. 旧库中的标题行 REQ 不出追问问题（build_questions 二次过滤，同一实现）；
3. 枚举"或"结构命中任一候选即视为覆盖（消灭学历类假缺口）；
4. 学历/年限类 gap_type 分类为 education/experience，问题话术可直接回答；
5. 每题带确定性选项（技术 token / 固定刻度），选项短答案不被判 vague；
6. 推导端顿号不切分句（"参与 A、B" 不丢 B 的职责级）。
"""

from __future__ import annotations

from app.core.claim_derive import derive_claims
from app.domain.facts import Confirmation, Fact, FactSource
from app.core.logging import utc_now
from app.interview.engine import build_options, build_questions, record_answer, InterviewSession
from app.services.gap_analyzer import identify_gaps
from app.services.jd_analyzer import analyze_jd_basic, is_heading_line


def _fact(fid: str, content: str) -> Fact:
    return Fact(
        fact_id=fid, version=1, content=content, category="work_experience",
        status="auto_admitted",
        confirmation=Confirmation(method="machine", confirmed_at=utc_now(),
                                  confirmed_content_version=1),
        source=FactSource(type="resume_source", source_id="SRC_C",
                          source_text=content, source_span="段落1:0-1"),
        created_at=utc_now(), updated_at=utc_now(),
    )


# ---------- 1/2. 标题行过滤 ----------

def test_heading_lines_not_turned_into_requirements():
    jd = analyze_jd_basic(
        "任职资格要求\n\n必备资格\n- 本科学历及以上\n- 5年及以上交付经验\n理想资格\n- 有咨询公司经验优先",
        "JD_C1", None)
    texts = [r.requirement_text for r in jd.requirements]
    assert "任职资格要求" not in texts
    assert "必备资格" not in texts
    assert "理想资格" not in texts
    assert any("本科" in t for t in texts)


def test_heading_filter_is_conservative():
    # 含英文 token / 数字 / 超长 → 真实要求，不得误杀
    assert not is_heading_line("精通 Python")
    assert not is_heading_line("3年以上")
    assert not is_heading_line("岗位职责：负责客户现场交付与技术方案评审")
    assert is_heading_line("任职资格要求")
    assert is_heading_line("必备资格")


def test_build_questions_skips_legacy_heading_requirements():
    """旧 JD 已入库不重析：追问生成端用同一实现兜住（C12）。"""
    from app.domain.jd import Gap, JDRequirement
    legacy = JDRequirement(
        requirement_id="REQ_001", requirement_text="任职资格要求",
        requirement_type="core_capability", importance="medium", source_text="任职资格要求")
    gap = Gap(gap_id="GAP_REQ_001", requirement_id="REQ_001",
              gap_type="technical_capability", reason="覆盖率 0%", priority="medium")
    assert build_questions([gap], [legacy]) == []


# ---------- 3. 枚举"或"覆盖 ----------

def test_enumeration_any_hit_counts_as_covered():
    jd = analyze_jd_basic(
        "本科学历及以上，计算机、软件工程、人工智能、信息管理等相关专业", "JD_C2", None)
    facts = [_fact("F1", "本科，信息管理与信息系统专业")]
    gaps = identify_gaps(facts, [], jd)
    assert gaps == []  # 命中"信息管理"即满足，不再产生假缺口


def test_enumeration_no_hit_still_gap():
    jd = analyze_jd_basic(
        "计算机、软件工程、人工智能、信息管理等相关专业", "JD_C3", None)
    facts = [_fact("F1", "本科，市场营销专业")]
    assert identify_gaps(facts, [], jd)  # 一个都没命中 → 仍是缺口


# ---------- 4/5. gap_type 分类 + 选项 ----------

def test_education_experience_classification_and_answerable_questions():
    jd = analyze_jd_basic(
        "本科学历及以上，计算机等相关专业\n5年及以上解决方案交付经验", "JD_C4", None)
    gaps = identify_gaps([], [], jd)  # 空事实库 → 全缺口
    types = {g.gap_type for g in gaps}
    assert "education" in types and "experience" in types
    questions = build_questions(gaps, jd.requirements)
    by_type = {q.gap_type: q for q in questions}
    assert "最高学历" in by_type["education"].question
    assert "工作年限" in by_type["experience"].question
    assert by_type["education"].options  # 可直接点选
    assert any("5 年" in opt for opt in by_type["experience"].options)


def test_technical_options_extracted_from_requirement_text():
    options = build_options(
        "熟悉大模型核心技术栈：RAG、Agent、向量数据库、Prompt工程",
        "technical_capability")
    assert "RAG" in options and "Agent" in options and "Prompt" in options
    assert "向量数据库" in options
    assert len(options) <= 8


def test_prose_requirement_gets_generic_scale_not_garbage_tokens():
    # P1 真实 JD 散文条目：旧实现会产出"熟练掌握/至少一门后端"垃圾选项
    options = build_options(
        "优秀的沟通表达与逻辑思维能力，能够高效对接客户从一线执行层到高管层的各类人员",
        "technical_capability")
    assert options == ["有直接经验（在下面补充细节）", "部分参与", "没有相关经验"]
    # 英文 token 仍能抽出（Python/Java/Go 斜杠拆分）
    mixed = build_options("扎实的编程基础，熟练掌握Python/Java/Go至少一门后端语言",
                          "technical_capability")
    assert mixed == ["Python", "Java", "Go"]


def test_option_short_answer_not_vague():
    from app.domain.jd import Gap, JDRequirement
    requirement = JDRequirement(
        requirement_id="REQ_001", requirement_text="本科学历及以上",
        requirement_type="hard_condition", importance="medium", source_text="本科学历及以上")
    gap = Gap(gap_id="GAP_REQ_001", requirement_id="REQ_001", gap_type="education",
              reason="覆盖率 0%", priority="medium")
    question = build_questions([gap], [requirement])[0]
    session = InterviewSession(session_id="SC1", questions=[question])
    answered = record_answer(session, question.question_id, "满足（列出学历/专业）")
    assert answered.status == "answered"  # 选项文本不是敷衍回答


# ---------- 6. 顿号不切碎 ----------

def test_enumerated_objects_keep_one_claim_and_level():
    facts = [_fact("F1", "参与客户 Demo、POC、上线支持和问题整改")]
    claims = derive_claims("参与客户 Demo、POC、上线支持和问题整改。", facts, ["F1"])
    assert len(claims) == 1  # 顿号不切 → 不产生 "POC" 独立 claim
    assert claims[0].responsibility_level == "participate"
