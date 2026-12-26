"""Layer [O] Deterministic 3-tier task router and FailureLayer recovery controller."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field

from .budget import BudgetAndTimeGovernor

if TYPE_CHECKING:
    from ..casebank.retriever import CaseCard, CasebankRetriever
    from ..stages.verifier_gate import GateVerdict
    from ..stages.prober import EnvManifest

TaskType = Literal["CLI_DATA", "BIZ_HTTP", "EXCEL_CALC", "INVOICE_OCR", "GUI_HTTP", "GUI_X11", "FS_AUDIT", "MIXED"]
Difficulty = Literal["EASY", "MEDIUM", "HARD"]
ModelTier = Literal["v-flash", "v-swift", "v-pro"]
EffortLevel = Literal["low", "medium", "xhigh"] | None
RecoveryAction = Literal["CONTINUE", "ESCALATE_TIER", "RE_EXTRACT", "REPLAN_POLICY", "FORCE_FINALIZE"]

_IMG_EXTS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"})
_POLICY_EXTS = frozenset({".pdf", ".docx"})
_XLSX_EXTS = frozenset({".xlsx", ".xls"})
MAX_MAIN_LOOP_PRO_RESCUES = 3
PRO_RESCUE_MAX_TOKENS = 3072
_CARD_TASK: dict[str, TaskType] = {
    "gui_workflow": "GUI_HTTP", "http_portal": "BIZ_HTTP", "xml_reconcile": "MIXED",
    "tabular_ooxml": "EXCEL_CALC", "doc_vision_ocr": "INVOICE_OCR", "fs_logs_config": "FS_AUDIT",
}
_COMPLEX_KW = (
    "quy chế", "điều chỉnh", "thể lệ", "đối chiếu", "chênh lệch", "ngoại lệ",
    "phạt", "chốt sổ", "thẩm quyền", "hiệu lực", "hoàn tiền", "phụ lục", "reconcile", "override",
)


class RouteDecision(BaseModel):
    """Deterministic pre-loop execution route."""

    topology: str = "CLI_DATA"
    task_type: TaskType = "CLI_DATA"
    difficulty: Difficulty = "MEDIUM"
    is_multi_service: bool = False
    has_heavy_scans: bool = False
    initial_tier: ModelTier = "v-swift"
    needs_upfront_policy: bool = False
    compiler_effort: Literal["low", "medium", "xhigh"] = "medium"
    extract_turn_budget: int = 16
    allow_flash_triage: bool = True
    require_stage5_critic: bool = True
    case_card_ids: list[str] = Field(default_factory=list)
    reason: str = ""


class RecoveryDecision(BaseModel):
    """Recovery action triggered by errors, livelock, phase change, or Stage 5 Gate rejection."""

    action: RecoveryAction
    target_tier: ModelTier = "v-swift"
    enable_thinking: bool = False
    reasoning_effort: EffortLevel = None
    notice: str = ""
    reason: str = ""
    failure_layer: str = "NONE"


class DecisionRouter:
    """Deterministic 3-tier router (v-flash triage/OCR, v-swift main, v-pro compiler/critic)."""

    def __init__(self, *, governor: BudgetAndTimeGovernor, retriever: CasebankRetriever | None = None) -> None:
        self.governor = governor
        if retriever is None:
            from ..casebank.retriever import CasebankRetriever as _CasebankRetriever
            self.retriever = _CasebankRetriever()
        else:
            self.retriever = retriever

    def route_initial(self, instruction: str, manifest: EnvManifest) -> tuple[RouteDecision, list[CaseCard]]:
        """Deterministic 0-LLM routing and Casebank card selection."""
        cards = self.retriever.retrieve(manifest, instruction, max_cards=2, min_score=50)
        card_ids = [c.id for c in cards]
        hosts = {str(h).strip().lower() for h in (manifest.hosts or []) if h}
        is_multi_service = len(hosts) >= 2
        scanned = list(manifest.scanned_pdfs or [])
        n_imgs = sum(1 for f in (manifest.input_files or []) if str(f.get("ext", "")).lower() in _IMG_EXTS)
        has_heavy_scans = len(scanned) >= 2 or n_imgs >= 3 or (len(scanned) + n_imgs) >= 3
        has_policy = bool(manifest.policy_docs) or any(
            str(f.get("ext", "")).lower() in _POLICY_EXTS for f in (manifest.input_files or [])
        )
        has_kw = any(k in (instruction or "").lower() for k in _COMPLEX_KW)

        if manifest.topology in ("GUI_X11", "GUI_HTTP"):
            task_type: TaskType = manifest.topology  # type: ignore[assignment]
            reason = f"{manifest.topology} topology."
        elif manifest.topology == "BIZ_HTTP" or hosts:
            multi_modal = is_multi_service or any(c.id in ("xml_reconcile", "doc_vision_ocr") for c in cards)
            task_type = "MIXED" if multi_modal else "BIZ_HTTP"
            reason = f"HTTP topology (hosts={len(hosts)}, multi_modal={multi_modal})."
        elif len(cards) >= 2 and abs(cards[0].score - cards[1].score) <= 12:
            task_type, reason = "MIXED", f"Comparable modalities: {card_ids}."
        elif cards:
            task_type, reason = _CARD_TASK.get(cards[0].id, "CLI_DATA"), f"Matched card '{cards[0].id}'."
        else:
            task_type = "INVOICE_OCR" if has_heavy_scans else "CLI_DATA"
            reason = "First-principles route."

        if (
            task_type == "MIXED" or is_multi_service or has_heavy_scans or manifest.is_gui
            or len(manifest.policy_docs) >= 2 or manifest.input_hash_count >= 15
            or (has_kw and (has_policy or len(manifest.input_files) >= 4))
        ):
            difficulty: Difficulty = "HARD"
        elif (
            not has_policy and not scanned and manifest.input_hash_count <= 3
            and len((instruction or "").strip()) < 400 and not has_kw
        ):
            difficulty = "EASY"
        else:
            difficulty = "MEDIUM"

        # Never downgrade compiler_effort to "low" on policy/financial/multi-file tasks.
        keep_med = has_kw or has_policy or task_type in ("BIZ_HTTP", "EXCEL_CALC", "MIXED") or manifest.input_hash_count >= 4
        compiler_effort: Literal["low", "medium", "xhigh"] = "medium" if (keep_med or difficulty != "EASY") else "low"
        if manifest.is_gui:
            extract_budget, require_critic, allow_flash = 40, False, has_heavy_scans
        elif difficulty == "HARD":
            extract_budget, require_critic, allow_flash = 14, True, has_heavy_scans or task_type in ("FS_AUDIT", "INVOICE_OCR")
        else:
            extract_budget, require_critic, allow_flash = (18 if difficulty == "MEDIUM" else 12), True, True

        has_http_portal = bool(manifest.topology == "BIZ_HTTP" or hosts)
        has_xlsx = bool(manifest.xlsx_docs) or any(
            str(f.get("ext", "")).lower() in _XLSX_EXTS for f in (manifest.input_files or [])
        )
        needs_policy = (
            (not manifest.is_gui)
            and has_policy
            and (has_http_portal or difficulty == "HARD" or has_xlsx)
        )
        return RouteDecision(
            topology=manifest.topology, task_type=task_type, difficulty=difficulty,
            is_multi_service=is_multi_service, has_heavy_scans=has_heavy_scans, initial_tier="v-swift",
            needs_upfront_policy=needs_policy, compiler_effort=compiler_effort,
            extract_turn_budget=extract_budget, allow_flash_triage=allow_flash,
            require_stage5_critic=require_critic, case_card_ids=card_ids, reason=reason,
        ), cards

    @property
    def pro_rescue_turns(self) -> int:
        return self.governor.pro_rescue_turns

    def can_pro_rescue(self) -> bool:
        return self.governor.can_pro_rescue()

    def consume_pro_rescue(self) -> None:
        self.governor.consume_pro_rescue()

    @staticmethod
    def select_turn_tier(
        *,
        route: RouteDecision | None = None,
        step_idx: int = 0,
        consecutive_errors: int = 0,
        consecutive_semantic_errors: int = 0,
        livelock_alert: str | None = None,
        approx_prompt_chars: int = 0,
        recovery_override: RecoveryDecision | None = None,
        allow_pro_escalation: bool = True,
        commit_mode: str = "readonly",
        has_pending_mutations: bool = False,
        livelock_count: int = 0,
        pro_rescue_turns: int = 0,
        max_pro_rescues: int = MAX_MAIN_LOOP_PRO_RESCUES,
    ) -> tuple[str, bool, str | None]:
        """Main-loop turn selection: v-flash (triage/mechanical commit), v-swift (main), or capped v-pro rescue.

        Main-loop v-pro rescue (reasoning_effort='low', max_tokens=3072) is strictly capped at `max_pro_rescues`
        (default 3) turns per trial and activates ONLY on demonstrable stuck states (livelock_count >= 2,
        consecutive_errors >= 3, or post-gate-rejection rescue override).
        """
        hard_livelock = bool(livelock_alert) and not str(livelock_alert).startswith("BATCHING NUDGE")
        pro_ok = bool(allow_pro_escalation) and (pro_rescue_turns < max_pro_rescues)

        if recovery_override is not None:
            if recovery_override.target_tier == "v-pro":
                if pro_ok:
                    return "v-pro", False, (recovery_override.reasoning_effort or "low")
                return "v-swift", True, None
            thinking = bool(recovery_override.enable_thinking or hard_livelock)
            return recovery_override.target_tier, thinking, None

        if pro_ok and (livelock_count >= 2 or consecutive_errors >= 3):
            return "v-pro", False, "low"

        if hard_livelock:
            return "v-swift", True, None

        is_gui = bool(route and route.topology in ("GUI_X11", "GUI_HTTP"))
        allow_flash = True if route is None else route.allow_flash_triage
        if consecutive_errors == 0 and consecutive_semantic_errors == 0:
            if commit_mode == "full_commit" and not has_pending_mutations and not is_gui:
                return "v-flash", False, None
            if (
                allow_flash
                and route is not None
                and step_idx == 0
                and not is_gui
                and (route.difficulty == "EASY" or route.has_heavy_scans)
            ):
                return "v-flash", False, None
            if allow_flash and approx_prompt_chars >= 90_000:
                return "v-flash", False, None
        return "v-swift", False, None

    def decide_gate_recovery(
        self, verdict: GateVerdict, *, manifest: EnvManifest, can_retry: bool | None = None, critic_id: str = ""
    ) -> RecoveryDecision:
        """Zero-LLM surgical recovery mapped from Stage 5 FailureLayer."""
        fl = verdict.failure_layer
        retry_ok = self.governor.can_retry_gate() if can_retry is None else can_retry
        if self.governor.phase() in ("FINALIZE", "EMERGENCY_FLUSH") or not retry_ok:
            return RecoveryDecision(
                action="FORCE_FINALIZE", failure_layer=fl, reason="Gate retry budget exhausted or FINALIZE.",
                notice=f"STAGE 5 GATE: REJECT (EXHAUSTED, {self.governor.remaining_sec():.0f}s left).\nDefect: {verdict.defect}\nWrite safe /app/output/* only (NO external mutations), then call finish_task.",
            )
        hdr = f"STAGE 5 GATE: REJECT ({self.governor.gate_retries}/{self.governor.max_gate_retries}, layer={fl}{f', critic={critic_id}' if critic_id else ''}).\nDefect: {verdict.defect}\nFix: {verdict.fix_hint}\n"
        if fl == "FORMAT":
            return RecoveryDecision(action="CONTINUE", failure_layer=fl, reason="Format defect.", notice=hdr + "ROUTE [FORMAT]: Patch schema/types/paths only.")
        if fl == "EXTRACTION":
            return RecoveryDecision(action="RE_EXTRACT", failure_layer=fl, reason="Extraction defect.", notice=hdr + "ROUTE [EXTRACTION]: Re-inspect raw source first.")
        if fl == "GUI_GROUNDING":
            hint = f" Prefer box_id={verdict.corrected_box_id}." if verdict.corrected_box_id is not None else (f" Consider xy={verdict.corrected_xy}." if verdict.corrected_xy is not None else "")
            return RecoveryDecision(action="CONTINUE", failure_layer=fl, reason="GUI grounding miss.", notice=hdr + f"ROUTE [GUI_GROUNDING]: Re-target control.{hint}")
        if fl == "POLICY_SOLVER":
            if self.governor.can_pro_rescue():
                return RecoveryDecision(
                    action="REPLAN_POLICY",
                    target_tier="v-pro",
                    enable_thinking=False,
                    reasoning_effort="low",
                    failure_layer=fl,
                    reason="Policy logic defect (capped v-pro rescue).",
                    notice=hdr + "ROUTE [POLICY_SOLVER]: Capped v-pro rescue turn; repair policy logic or call compile_policy_solver.",
                )
            return RecoveryDecision(
                action="REPLAN_POLICY",
                target_tier="v-swift",
                enable_thinking=True,
                reasoning_effort=None,
                failure_layer=fl,
                reason="Policy logic defect (pro rescue cap reached).",
                notice=hdr + "ROUTE [POLICY_SOLVER]: Thinking enabled on v-swift; call compile_policy_solver (v-pro) to repair policy logic.",
            )
        scope = "Commit only in-scope GUI items." if manifest.is_gui else "Obey read-only input/mutation guards."
        if fl == "SCOPE_VIOLATION" and self.governor.can_pro_rescue():
            return RecoveryDecision(
                action="CONTINUE",
                target_tier="v-pro",
                enable_thinking=False,
                reasoning_effort="low",
                failure_layer=fl,
                reason="Gate rejection (SCOPE_VIOLATION, capped v-pro rescue).",
                notice=hdr + f"ROUTE [{fl}]: {scope}",
            )
        return RecoveryDecision(action="CONTINUE", enable_thinking=(fl == "SCOPE_VIOLATION"), failure_layer=fl, reason=f"Gate rejection ({fl}).", notice=hdr + f"ROUTE [{fl}]: {scope}")

    def decide_loop_recovery(
        self, *, phase: str, livelock_alert: str | None, consecutive_errors: int,
        consecutive_semantic_errors: int, commit_unlocked: bool, step_idx: int, max_steps: int,
        manifest: EnvManifest, pending_external_mutations: bool = False,
        route: RouteDecision | None = None, solver_compiled: bool = False,
        livelock_count: int = 0,
    ) -> RecoveryDecision | None:
        """In-loop controller; returns None on healthy turns."""
        if phase == "FINALIZE" and commit_unlocked and pending_external_mutations and self.governor.remaining_sec() > 30.0 and not self.governor.token_budget_exceeded():
            return RecoveryDecision(action="CONTINUE", reason="FINALIZE commit grace.", notice="COMMIT GRACE: Run approved external_mutations now and call finish_task.")
        if phase in ("FINALIZE", "EMERGENCY_FLUSH") or self.governor.token_budget_exceeded():
            return RecoveryDecision(action="FORCE_FINALIZE", reason=f"Phase={phase} or budget exceeded.", notice=f"Governor entered {phase}; finalizing cleanly.")
        converge = ""
        if phase == "CONVERGE":
            converge = (f"CONVERGE ({self.governor.remaining_sec():.0f}s left): Save answer in app and call finish_task."
                        if (manifest.is_gui and not manifest.requires_output_files)
                        else f"CONVERGE ({self.governor.remaining_sec():.0f}s left): Submit action plan, write outputs, call finish_task.")
        hard_livelock = bool(livelock_alert) and not str(livelock_alert).startswith("BATCHING NUDGE")
        stuck_for_pro = bool(livelock_count >= 2 or consecutive_errors >= 3)
        if hard_livelock or stuck_for_pro or consecutive_semantic_errors >= 2:
            pivot = "Call compile_policy_solver NOW." if (route and route.needs_upfront_policy and not solver_compiled) else ""
            if stuck_for_pro and self.governor.can_pro_rescue():
                return RecoveryDecision(
                    action="ESCALATE_TIER",
                    target_tier="v-pro",
                    enable_thinking=False,
                    reasoning_effort="low",
                    reason="Stuck livelock/errors (capped v-pro rescue).",
                    notice="\n\n".join(p for p in (converge, livelock_alert or "", pivot) if p),
                )
            if self.governor.can_escalate_loop():
                return RecoveryDecision(
                    action="ESCALATE_TIER",
                    target_tier="v-swift",
                    enable_thinking=True,
                    reasoning_effort=None,
                    reason="Livelock/repeated errors (v-swift thinking).",
                    notice="\n\n".join(p for p in (converge, livelock_alert or "", pivot) if p),
                )
            return RecoveryDecision(
                action="CONTINUE",
                target_tier="v-swift",
                enable_thinking=hard_livelock,
                reasoning_effort=None,
                reason="Escalation cap reached (v-swift).",
                notice="\n\n".join(p for p in (converge, livelock_alert or "", pivot, "ESCALATION CAP: pivot now.") if p),
            )
        if converge:
            return RecoveryDecision(action="CONTINUE", reason="CONVERGE phase.", notice=converge)
        if (
            not commit_unlocked
            and route
            and route.needs_upfront_policy
            and not solver_compiled
            and not manifest.is_gui
        ):
            budget_turns = max(4, int(route.extract_turn_budget or 16))
            nudge_start = min(8, budget_turns)
            if step_idx >= nudge_start and (step_idx - nudge_start) % 4 == 0:
                over_budget = step_idx >= budget_turns
                budget_tag = f" [extract_turn_budget={budget_turns} exceeded]" if over_budget else ""
                return RecoveryDecision(
                    action="CONTINUE",
                    reason="Extraction turn budget reached." if over_budget else "Proactive policy solver nudge.",
                    notice=(
                        f"POLICY SOLVER NUDGE (step {step_idx + 1}/{max_steps}{budget_tag}): "
                        "Stop hand-iterating scripts. Call `compile_policy_solver` NOW with your "
                        "`/tmp/work/extracted/` paths so `v-pro` compiles and runs `/tmp/work/policy_solver.py` in one pass."
                    ),
                )
        if not commit_unlocked and ((manifest.is_gui and step_idx >= 40) or (not manifest.is_gui and step_idx >= 28)):
            return RecoveryDecision(action="CONTINUE", reason="Step threshold reached.", notice=f"STEP GOVERNOR ({step_idx + 1}/{max_steps}): Consolidate and commit/finish_task.")
        return None
