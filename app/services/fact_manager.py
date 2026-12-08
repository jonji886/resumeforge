"""事实库服务：状态机、版本管理、自动准入、导出前准入校验。

C2'（用户 2026-12-05 拍板，零人工确认）：准入依据是 extract_gate 的确定性锚点
机检——机检通过自动准入（auto_admitted），不通过转 pending 留在库外，缺口由
gaps 暴露。人工路径（confirm/reject/update）保留但不再是必经步骤。

C8：用户口头声称做过不构成 High 风险放行；正确路径是改事实 → 新版本 →
自动重跑机检 → 重新生成受影响 Claim → 重新审计。本服务只提供事实侧路径。
禁止用 confidence 驱动准入（守卫测试约束）。
"""

from __future__ import annotations

from app.audit.extract_gate import check_fact
from app.core.errors import (
    FACT_NOT_CONFIRMED, FactNotConfirmedError, InvalidFactVersionError, ResumeForgeError,
)
from app.core.logging import utc_now
from app.domain.facts import (
    ADMISSIBLE_STATUSES, Confirmation, Fact, FactRef, FactSource, FactStatus,
    assert_admissible, can_transition,
)
from app.storage.database import Database
from app.storage.repositories.fact_repo import FactRepository


class FactManager:
    def __init__(self, db: Database):
        self.repo = FactRepository(db)

    def import_facts(self, facts: list[Fact], project_id: str) -> dict[str, list[dict]]:
        """幂等导入 + 自动准入（C2' 零人工确认）。

        确定性分流，无需 LLM 判断：
        - 同 source 同内容 → deduped（跳过）；
        - 同 fact_id 同 source 不同内容 → versioned（走 C3 新版本，重跑机检）；
        - 同 fact_id 不同 source → conflict（上报，不自动改任何存量数据）；
        - 其余 → created。
        created / versioned 的每条事实随后过 extract_gate 机检：
        通过 → auto_admitted（自动准入，可进正式简历）；不通过 → pending
        （留在库内但不进简历，缺口由 gaps 暴露，不打扰用户）。
        """
        from app.core.text import normalize_text

        summary: dict[str, list[dict]] = {
            "created": [], "deduped": [], "versioned": [], "conflicts": [],
            "auto_admitted": [], "gate_blocked": [],
        }
        by_content: dict[tuple[str, str], Fact] = {}
        for existing in self.repo.list(project_id, include_rejected=True):
            by_content.setdefault(
                (existing.source.source_id, normalize_text(existing.content)), existing
            )
        for fact in facts:
            key = (fact.source.source_id, normalize_text(fact.content))
            if key in by_content:
                summary["deduped"].append({"fact_id": fact.fact_id, "reason": "内容与该来源已有事实一致"})
                continue
            existing = self.repo.get(fact.fact_id)
            if existing is not None:
                if existing.source.source_id == fact.source.source_id:
                    new_version = self.update_content(
                        fact.fact_id, fact.content, fact.source
                    )
                    admitted = self._apply_gate(new_version, summary)
                    summary["versioned"].append({
                        "fact_id": fact.fact_id,
                        "version": admitted.version,
                        "status": admitted.status,
                        "reason": "同一来源内容变化，已创建新版本并重跑机检（C3/C8）",
                    })
                else:
                    summary["conflicts"].append({
                        "fact_id": fact.fact_id,
                        "existing_source": existing.source.source_id,
                        "incoming_source": fact.source.source_id,
                        "reason": "fact_id 冲突且来源不同，未自动覆盖，请改用带来源前缀的 ID 或人工处理",
                    })
                continue
            if fact.status != "extracted" or fact.confirmation.method is not None:
                raise ResumeForgeError(
                    FACT_NOT_CONFIRMED, "新建事实必须处于 extracted 且无确认记录"
                )
            self.repo.save_new(fact, project_id)
            stored = self.repo.get(fact.fact_id)
            assert stored is not None
            admitted = self._apply_gate(stored, summary)
            summary["created"].append({"fact_id": fact.fact_id, "status": admitted.status})
            by_content[key] = admitted
        return summary

    def _apply_gate(self, fact: Fact, summary: dict[str, list[dict]]) -> Fact:
        """对单条事实跑确定性机检并落状态。返回落库后的事实。

        通过 → auto_admitted（confirmation.method="machine"，可追溯准入依据）；
        不通过 → pending（不进正式简历，C2'）。禁止参考 confidence。
        """
        result = check_fact(fact.fact_id, fact.content, fact.source.source_text)
        if result.passed:
            admitted = self.repo.set_status(
                fact.fact_id, fact.version, "auto_admitted",
                Confirmation(method="machine", confirmed_at=utc_now(),
                             confirmed_content_version=fact.version),
            )
            summary["auto_admitted"].append({"fact_id": fact.fact_id, "version": fact.version})
            return admitted
        pending = self.repo.set_status(fact.fact_id, fact.version, "pending", fact.confirmation)
        summary["gate_blocked"].append({
            "fact_id": fact.fact_id, "version": fact.version,
            "content": fact.content, "violations": result.violations,
            "source_text": fact.source.source_text,
            "reason": result.reason,
        })
        return pending

    def stale_candidates(self, project_id: str, new_text: str, source_id: str) -> list[dict]:
        """新简历文本中找不到原文支撑的已确认事实（确定性粗筛，供用户复核）。

        口径：已确认事实 content 的归一化形式不再是新材料全文的子串，且来自
        其他来源。只报告不删除——是否失效由用户决定（C8 走 reject/update）。
        """
        from app.core.text import normalize_text

        haystack = normalize_text(new_text)
        stale: list[dict] = []
        for fact in self.admissible_facts(project_id):
            if fact.source.source_id == source_id:
                continue
            if normalize_text(fact.content) not in haystack:
                stale.append({
                    "fact_id": fact.fact_id, "version": fact.version,
                    "content": fact.content[:80], "source_id": fact.source.source_id,
                })
        return stale

    def save_extracted(self, facts: list[Fact], project_id: str) -> list[Fact]:
        for fact in facts:
            if fact.status != "extracted" or fact.confirmation.method is not None:
                raise ResumeForgeError(
                    FACT_NOT_CONFIRMED, "新建事实必须处于 extracted 且无确认记录"
                )
            self.repo.save_new(fact, project_id)
        return facts

    def list_facts(
        self, project_id: str, statuses: list[FactStatus] | None = None, include_rejected: bool = False
    ) -> list[Fact]:
        return self.repo.list(project_id, statuses, include_rejected)

    def show(self, fact_id: str, version: int | None = None) -> Fact:
        fact = self.repo.get(fact_id, version)
        if fact is None:
            raise InvalidFactVersionError(fact_id, version or 1)
        return fact

    def confirm(self, fact_id: str, method: str = "individual") -> Fact:
        if method not in {"individual", "batch"}:
            raise ResumeForgeError(FACT_NOT_CONFIRMED, "确认方式只能是 individual 或 batch")
        fact = self.repo.get(fact_id)
        if fact is None:
            raise InvalidFactVersionError(fact_id, 1)
        if fact.status == ("batch_confirmed" if method == "batch" else "confirmed"):
            return fact
        target: FactStatus = "batch_confirmed" if method == "batch" else "confirmed"
        if not can_transition(fact.status, target):
            raise ResumeForgeError(
                FACT_NOT_CONFIRMED, f"状态 {fact.status} 不能直接确认，请走新版本流程"
            )
        confirmation = Confirmation(
            method=method, confirmed_at=utc_now(), confirmed_content_version=fact.version
        )
        return self.repo.set_status(fact_id, fact.version, target, confirmation)

    def confirm_batch(self, fact_ids: list[str]) -> list[Fact]:
        return [self.confirm(fact_id, "batch") for fact_id in fact_ids]

    def reject(self, fact_id: str) -> Fact:
        fact = self.repo.get(fact_id)
        if fact is None:
            raise InvalidFactVersionError(fact_id, 1)
        if fact.status == "rejected":
            return fact
        if not can_transition(fact.status, "rejected"):
            raise ResumeForgeError(FACT_NOT_CONFIRMED, f"状态 {fact.status} 无法转为 rejected")
        return self.repo.set_status(fact_id, fact.version, "rejected", fact.confirmation)

    def update_content(self, fact_id: str, content: str, source: FactSource) -> Fact:
        current = self.repo.get(fact_id)
        if current is None:
            raise InvalidFactVersionError(fact_id, 1)
        if current.status == "rejected":
            raise ResumeForgeError(FACT_NOT_CONFIRMED, "rejected 事实永久禁用，不能复活")
        return self.repo.create_version(fact_id, content, source, current.confidence)

    def update_and_regate(self, fact_id: str, content: str, source: FactSource) -> tuple[Fact, list[str]]:
        """C8 修复回路的零人工版：修订 → 新版本 → 立即重跑机检。

        校验基准与导入机检不同：导入查"提取是否忠实于锚点句"（source_text），
        修订查"用户的修正说法是否与原始材料一致"——因此对照该事实来源材料的
        **全文**（找不到材料时回退 source_text）。用户口述的数字/职责若在原始
        材料中能找到依据 → 自动准入；找不到 → pending（需人工 confirm 或 reject）。

        机检通过 → auto_admitted（无需人工 confirm）；不通过 → pending 并返回
        违规原因（调用方必须向用户展示，指导其再次修订或 reject）。
        """
        from app.storage.repositories.source_repo import SourceRepository

        new_version = self.update_content(fact_id, content, source)
        baseline = new_version.source.source_text
        resume_source = SourceRepository(self.repo.db).get_resume(new_version.source.source_id)
        if resume_source is not None and resume_source.raw_text:
            baseline = resume_source.raw_text
        result = check_fact(new_version.fact_id, new_version.content, baseline)
        if result.passed:
            admitted = self.repo.set_status(
                new_version.fact_id, new_version.version, "auto_admitted",
                Confirmation(method="machine", confirmed_at=utc_now(),
                             confirmed_content_version=new_version.version),
            )
            return admitted, []
        pending = self.repo.set_status(new_version.fact_id, new_version.version,
                                       "pending", new_version.confirmation)
        return pending, result.violations

    def assert_admissible(self, refs: list[FactRef]) -> list[Fact]:
        """导出前全量校验：未确认事实或不存在版本一律阻断（C2/C9）。"""
        result: list[Fact] = []
        for ref in refs:
            fact = self.repo.get(ref.fact_id, ref.version)
            if fact is None:
                raise InvalidFactVersionError(ref.fact_id, ref.version)
            assert_admissible(fact)
            result.append(fact)
        return result

    def admissible_facts(self, project_id: str) -> list[Fact]:
        return self.repo.list(project_id, statuses=sorted(ADMISSIBLE_STATUSES))  # type: ignore[arg-type]
