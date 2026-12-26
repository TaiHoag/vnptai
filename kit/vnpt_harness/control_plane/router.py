"""Layer [O] v6.0 Pro-First Deterministic Task Router & Recovery Controller.

Design invariants (accuracy & consistency first):
- `v-pro` is ALWAYS the main-loop brain (zero split-brain `v-swift` flailing).
- `v-flash` is STRICTLY banned from the main loop and from all mutation/commit steps
  (reserved exclusively for stateless read-only parallel leaf extraction tools).
- Adaptive `reasoning_effort` on `v-pro`: `medium` for planning, solving, debugging,
  and GUI decisions; `low` only for trivial mechanical turns; `xhigh` for 2nd-retry
  hard policy/logic recovery.
"""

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
MAX_MAIN_LOOP_PRO_RESCUES = 60  # Compatibility export; v6 uses v-pro natively.
PRO_RESCUE_MAX_TOKENS = 12288

_CARD_TASK: dict[str, TaskType] = {
    "gui_workflow": "GUI_HTTP",
    "http_portal": "BIZ_HTTP",
    "xml_reconcile": "MIXED",
    "tabular_ooxml": "EXCEL_CALC",
    "doc_vision_ocr": "INVOICE_OCR",
    "fs_logs_config": "FS_AUDIT",
}
_COMPLEX_KW = (
    "quy chế",
    "quy ước",
    "chính sách",
    "điều chỉnh",
    "thể lệ",
    "đối chiếu",
    "chênh lệch",
    "ngoại lệ",
    "phạt",
    "chốt sổ",
    "thẩm quyền",
    "hiệu lực",
    "hoàn tiền",
    "phụ lục",
    "bổ sung",
    "đính chính",
    "reconcile",
    "override",
    "addendum",
)


class RouteDecision(BaseModel):
    """Deterministic pre-loop execution route (v6 Pro-First)."""

    topology: str = "CLI_DATA"
    task_type: TaskType = "CLI_DATA"
    difficulty: Difficulty = "MEDIUM"
    is_multi_service: bool = False
    has_heavy_scans: bool = False
    has_policy: bool = False
    initial_tier: ModelTier = "v-pro"
    default_effort: Literal["low", "medium", "xhigh"] = "medium"
    needs_upfront_policy: bool = False  # Retained for telemetry compatibility (no Stage 4 redirect).
    compiler_effort: Literal["low", "medium", "xhigh"] = "medium"
    extract_turn_budget: int = 12
    allow_flash_triage: bool = False  # Never use v-flash in main loop.
    require_stage5_critic: bool = True
    case_card_ids: list[str] = Field(default_factory=list)
    reason: str = ""


class RecoveryDecision(BaseModel):
    """Recovery action triggered by errors, livelock, phase change, or Stage 2 Gate rejection."""

    action: RecoveryAction
    target_tier: ModelTier = "v-pro"
    enable_thinking: bool = False
    reasoning_effort: EffortLevel = "medium"
    notice: str = ""
    reason: str = ""
    failure_layer: str = "NONE"


class DecisionRouter:
    """Pro-First v6.0 router optimizing for accuracy, consistency, and minimal turns."""

    def __init__(self, *, governor: BudgetAndTimeGovernor, retriever: CasebankRetriever | None = None) -> None:
        self.governor = governor
        if retriever is None:
            from ..casebank.retriever import CasebankRetriever as _CasebankRetriever

            self.retriever = _CasebankRetriever()
        else:
            self.retriever = retriever

    def route_initial(self, instruction: str, manifest: EnvManifest) -> tuple[RouteDecision, list[CaseCard]]:
        """Deterministic 0-LLM routing and compact modality card selection."""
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
        has_xlsx = bool(manifest.xlsx_docs) or any(
            str(f.get("ext", "")).lower() in _XLSX_EXTS for f in (manifest.input_files or [])
        )

        if manifest.topology in ("GUI_X11", "GUI_HTTP"):
            task_type: TaskType = manifest.topology  # type: ignore[assignment]
            reason = f"{manifest.topology} visual-action topology."
        elif manifest.topology == "BIZ_HTTP" or hosts:
            multi_modal = is_multi_service or any(c.id in ("xml_reconcile", "doc_vision_ocr") for c in cards)
            task_type = "MIXED" if multi_modal else "BIZ_HTTP"
            reason = f"HTTP topology (hosts={len(hosts)}, multi_modal={multi_modal})."
        elif len(cards) >= 2 and abs(cards[0].score - cards[1].score) <= 12:
            task_type, reason = "MIXED", f"Comparable modalities: {card_ids}."
        elif cards:
            task_type, reason = _CARD_TASK.get(cards[0].id, "CLI_DATA"), f"Matched modality '{cards[0].id}'."
        else:
            task_type = "INVOICE_OCR" if has_heavy_scans else "CLI_DATA"
            reason = "First-principles Pro-First route."

        if (
            task_type == "MIXED"
            or is_multi_service
            or has_heavy_scans
            or manifest.is_gui
            or len(manifest.policy_docs) >= 2
            or manifest.input_hash_count >= 12
            or (has_kw and (has_policy or len(manifest.input_files) >= 4))
        ):
            difficulty: Difficulty = "HARD"
        elif (
            not has_policy
            and not scanned
            and not hosts
            and manifest.input_hash_count <= 2
            and len((instruction or "").strip()) < 900
            and not has_kw
        ):
            difficulty = "EASY"
        else:
            difficulty = "MEDIUM"

        # Require independent v-pro medium Policy Auditor whenever policy docs, HTTP portals,
        # multi-file logic, or non-trivial tasks are involved. (Skip only on pure simple single-file tasks
        # with no policy docs and no external mutations.)
        require_critic = (
            not manifest.is_gui
            and (has_policy or manifest.topology == "BIZ_HTTP" or difficulty != "EASY" or has_kw or has_xlsx)
        )
        default_effort: Literal["low", "medium", "xhigh"] = "low" if (difficulty == "EASY" and not has_policy) else "medium"

        return (
            RouteDecision(
                topology=manifest.topology,
                task_type=task_type,
                difficulty=difficulty,
                is_multi_service=is_multi_service,
                has_heavy_scans=has_heavy_scans,
                has_policy=has_policy,
                initial_tier="v-pro",
                default_effort=default_effort,
                needs_upfront_policy=False,  # v6: unified v-pro writes solver directly.
                compiler_effort="medium",
                extract_turn_budget=35 if manifest.is_gui else 12,
                allow_flash_triage=False,
                require_stage5_critic=require_critic,
                case_card_ids=card_ids,
                reason=reason,
            ),
            cards,
        )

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
        last_tool_name: str = "",
    ) -> tuple[str, bool, str | None]:
        """v6 Pro-First turn selection: ALWAYS `v-pro`, with smart latency-aware `reasoning_effort`.

        NEVER returns `v-flash`. Uses `medium` on Turn 0, error/livelock/gate recovery, GUI decisions,
        and synthesis checkpoints; uses crisp `low` (~4-7s) on routine sequential inspection turns so
        complex tasks stay well under the 600s wall clock while preserving full `v-pro` accuracy.
        """
        _ = (approx_prompt_chars, allow_pro_escalation, pro_rescue_turns, max_pro_rescues)
        hard_livelock = bool(livelock_alert) and not str(livelock_alert).startswith("BATCHING NUDGE")

        # 1. Explicit recovery override (e.g. post-gate-rejection medium/xhigh).
        if recovery_override is not None:
            eff = recovery_override.reasoning_effort or "medium"
            return "v-pro", False, eff

        # 2. Any error, semantic warning, or livelock -> strong `medium` reasoning.
        if hard_livelock or consecutive_errors >= 1 or consecutive_semantic_errors >= 1 or livelock_count >= 1:
            return "v-pro", False, "medium"

        # 3. Post-commit wrap-up: pending mutations keep `medium`; finished wrap-up uses fast `low`.
        is_gui = bool(route and route.topology in ("GUI_X11", "GUI_HTTP"))
        if commit_mode == "full_commit" and not is_gui:
            return "v-pro", False, ("medium" if has_pending_mutations else "low")

        # 4. GUI tasks: full `medium` visual reasoning by default; fast `low` only after pure reversible scroll/nav batches.
        if is_gui:
            if last_tool_name == "gui_act_reversible" and step_idx > 0:
                return "v-pro", False, "low"
            return "v-pro", False, "medium"

        # 5. Standard CLI / BIZ_HTTP turns:
        #    Turn 0 (initial plan) -> `medium`.
        #    Simple EASY no-policy tasks -> `low` after Turn 0.
        #    Policy/Medium/Hard tasks -> `low` on routine rapid shell/bookmark reads, upgrading to `medium`
        #    after visual extraction (`inspect_image`/`batch_inspect_documents`/`summarize_large_doc`) or
        #    on synthesis cadence (every 3rd step) so solver authoring & plan submission get full `medium` reasoning!
        if step_idx == 0:
            return "v-pro", False, "medium"
        if route is not None and route.default_effort == "low":
            return "v-pro", False, "low"
        if last_tool_name in ("inspect_image", "batch_inspect_documents", "summarize_large_doc"):
            return "v-pro", False, "medium"
        if step_idx % 5 == 0:
            return "v-pro", False, "medium"
        return "v-pro", False, "low"

    def decide_gate_recovery(
        self,
        verdict: GateVerdict,
        *,
        manifest: EnvManifest,
        can_retry: bool | None = None,
        critic_id: str = "",
    ) -> RecoveryDecision:
        """Surgical recovery mapped from Stage 2 Gate rejection (medium on retry 1, xhigh on retry 2)."""
        fl = verdict.failure_layer
        retry_ok = self.governor.can_retry_gate() if can_retry is None else can_retry
        if self.governor.phase() in ("FINALIZE", "EMERGENCY_FLUSH") or not retry_ok:
            return RecoveryDecision(
                action="FORCE_FINALIZE",
                target_tier="v-pro",
                reasoning_effort="low",
                failure_layer=fl,
                reason="Gate retry budget exhausted or FINALIZE.",
                notice=(
                    f"PRE-COMMIT GATE: REJECT (EXHAUSTED, {self.governor.remaining_sec():.0f}s left).\n"
                    f"Defect: {verdict.defect}\n"
                    "External mutations remain BLOCKED. Fix/write ONLY verified /app/output/* deliverables "
                    "(never copy empty/broken placeholders), then call finish_task."
                ),
            )

        # Escalate to `xhigh` on 2nd retry for policy/extraction defects if time permits!
        use_xhigh = (
            self.governor.gate_retries >= 2
            and fl in ("POLICY_SOLVER", "EXTRACTION")
            and self.governor.can_escalate_xhigh()
        )
        if use_xhigh:
            self.governor.consume_xhigh_escalation()
        effort: Literal["low", "medium", "xhigh"] = "xhigh" if use_xhigh else "medium"

        hdr = (
            f"PRE-COMMIT GATE: REJECT ({self.governor.gate_retries}/{self.governor.max_gate_retries}, "
            f"layer={fl}{f', critic={critic_id}' if critic_id else ''}).\n"
            f"Defect: {verdict.defect}\n"
            f"Fix: {verdict.fix_hint}\n"
        )
        if fl == "FORMAT":
            return RecoveryDecision(
                action="CONTINUE",
                target_tier="v-pro",
                reasoning_effort="medium",
                failure_layer=fl,
                reason="Format/schema defect.",
                notice=hdr + "Fix exact file paths, JSON/CSV/XLSX schema, or encoding in /tmp/work/staged_output/ and resubmit.",
            )
        if fl == "EXTRACTION":
            return RecoveryDecision(
                action="RE_EXTRACT",
                target_tier="v-pro",
                reasoning_effort=effort,
                failure_layer=fl,
                reason="Extraction/parsing defect.",
                notice=hdr + "Inspect the raw source file/HTML/image directly, fix your parser in /tmp/work/solver.py, re-run, verify non-zero parsed values, and resubmit.",
            )
        if fl == "GUI_GROUNDING":
            hint = (
                f" Consider xy={verdict.corrected_xy}."
                if verdict.corrected_xy is not None
                else ""
            )
            return RecoveryDecision(
                action="CONTINUE",
                target_tier="v-pro",
                reasoning_effort="medium",
                failure_layer=fl,
                reason="GUI grounding miss.",
                notice=hdr + f"Use gui_crop_zoom around the target control to read exact ruler coordinates.{hint}",
            )
        return RecoveryDecision(
            action="REPLAN_POLICY",
            target_tier="v-pro",
            reasoning_effort=effort,
            failure_layer=fl,
            reason=f"Policy/scope defect ({fl}, effort={effort}).",
            notice=hdr + "Patch /tmp/work/solver.py to enforce the exact cited clause, verify diagnostics on every record, and re-call submit_action_plan.",
        )

    def decide_loop_recovery(
        self,
        *,
        phase: str,
        livelock_alert: str | None,
        consecutive_errors: int,
        consecutive_semantic_errors: int,
        commit_unlocked: bool,
        step_idx: int,
        max_steps: int,
        manifest: EnvManifest,
        pending_external_mutations: bool = False,
        route: RouteDecision | None = None,
        solver_compiled: bool = False,
        livelock_count: int = 0,
    ) -> RecoveryDecision | None:
        """In-loop controller; returns None on healthy turns."""
        _ = (route, solver_compiled)
        if (
            phase == "FINALIZE"
            and commit_unlocked
            and pending_external_mutations
            and self.governor.remaining_sec() > 30.0
            and not self.governor.token_budget_exceeded()
        ):
            return RecoveryDecision(
                action="CONTINUE",
                target_tier="v-pro",
                reasoning_effort="low",
                reason="FINALIZE commit grace.",
                notice="COMMIT GRACE: Finish executing approved mutations/readback and call finish_task now.",
            )
        if phase in ("FINALIZE", "EMERGENCY_FLUSH") or self.governor.token_budget_exceeded():
            return RecoveryDecision(
                action="FORCE_FINALIZE",
                target_tier="v-pro",
                reasoning_effort="low",
                reason=f"Phase={phase} or token budget exceeded.",
                notice=f"Governor entered {phase}; finalize cleanly now.",
            )

        converge = ""
        if phase == "CONVERGE":
            converge = (
                f"CONVERGE ({self.governor.remaining_sec():.0f}s left): Complete remaining in-scope GUI commits, verify on-screen state, and call finish_task."
                if (manifest.is_gui and not manifest.requires_output_files)
                else f"CONVERGE ({self.governor.remaining_sec():.0f}s left): Finalize /tmp/work/solver.py, call submit_action_plan, verify commit, and call finish_task."
            )

        hard_livelock = bool(livelock_alert) and not str(livelock_alert).startswith("BATCHING NUDGE")
        if hard_livelock or consecutive_errors >= 2 or consecutive_semantic_errors >= 2:
            use_xhigh = (livelock_count >= 2 or consecutive_errors >= 3) and self.governor.can_escalate_xhigh()
            if use_xhigh:
                self.governor.consume_xhigh_escalation()
            eff: Literal["low", "medium", "xhigh"] = "xhigh" if use_xhigh else "medium"
            return RecoveryDecision(
                action="ESCALATE_TIER",
                target_tier="v-pro",
                reasoning_effort=eff,
                reason=f"Livelock/error recovery (v-pro {eff}).",
                notice="\n\n".join(
                    p
                    for p in (
                        converge,
                        livelock_alert or "",
                        "STOP repeating failing patterns. Diagnose the root cause from the raw data/traceback, patch /tmp/work/solver.py cleanly, and move forward.",
                    )
                    if p
                ),
            )

        if converge:
            return RecoveryDecision(
                action="CONTINUE",
                target_tier="v-pro",
                reasoning_effort="medium",
                reason="CONVERGE phase.",
                notice=converge,
            )

        if not commit_unlocked and ((manifest.is_gui and step_idx >= 36) or (not manifest.is_gui and step_idx >= 22)):
            return RecoveryDecision(
                action="CONTINUE",
                target_tier="v-pro",
                reasoning_effort="medium",
                reason="Step threshold reached.",
                notice=f"STEP GOVERNOR ({step_idx + 1}/{max_steps}): Consolidate verified outputs and call submit_action_plan / finish_task.",
            )
        return None
