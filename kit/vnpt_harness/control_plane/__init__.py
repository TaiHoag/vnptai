"""Cross-cutting v5 control plane: ETCLOVG layers (budget, guards, tools, context, routing, trace)."""

from .budget import BudgetAndTimeGovernor, TokenStats
from .container_io import download_text_or_bytes, exec_safe, upload_text
from .context_builder import build_system_prompt, format_manifest_block
from .dispatcher import (
    BudgetExceededError,
    ContextOverflowError,
    DispatchResult,
    ModelDispatcher,
    ServiceUnavailableError,
)
from .guards import (
    DEFAULT_PROTECTED_DIR_NAMES,
    INPUT_WRITE_RE,
    OUTPUT_WRITE_RE,
    READONLY_BLOCK_RE,
    CommitMode,
    build_input_write_re,
    check_file_patch,
    check_file_write,
    check_manual_xlsx_xml_hack,
    check_python_writes_to_prefix,
    check_shell_command,
    check_solver_readonly,
    extract_expected_output_paths,
    instruction_is_read_only,
    is_protected_input_path,
    is_staged_output_solver_write,
    strip_python_comments_for_guard,
)
from .memory import MemoryAndLivelockPlane, estimate_prompt_tokens, truncate_newest_turn
from .router import (
    MAX_MAIN_LOOP_PRO_RESCUES,
    PRO_RESCUE_MAX_TOKENS,
    DecisionRouter,
    RecoveryDecision,
    RouteDecision,
)
from .tools import build_base_tools, estimate_prompt_chars, measure_messages, suppress_binary_stdout
from .trajectory import TrajectoryLogger

__all__ = [
    "BudgetAndTimeGovernor",
    "BudgetExceededError",
    "CommitMode",
    "ContextOverflowError",
    "DEFAULT_PROTECTED_DIR_NAMES",
    "DecisionRouter",
    "DispatchResult",
    "INPUT_WRITE_RE",
    "MAX_MAIN_LOOP_PRO_RESCUES",
    "MemoryAndLivelockPlane",
    "ModelDispatcher",
    "OUTPUT_WRITE_RE",
    "PRO_RESCUE_MAX_TOKENS",
    "READONLY_BLOCK_RE",
    "RecoveryDecision",
    "RouteDecision",
    "ServiceUnavailableError",
    "TokenStats",
    "TrajectoryLogger",
    "build_base_tools",
    "build_input_write_re",
    "build_system_prompt",
    "check_file_patch",
    "check_file_write",
    "check_manual_xlsx_xml_hack",
    "check_python_writes_to_prefix",
    "check_shell_command",
    "check_solver_readonly",
    "download_text_or_bytes",
    "estimate_prompt_chars",
    "estimate_prompt_tokens",
    "exec_safe",
    "extract_expected_output_paths",
    "format_manifest_block",
    "instruction_is_read_only",
    "is_protected_input_path",
    "is_staged_output_solver_write",
    "measure_messages",
    "strip_python_comments_for_guard",
    "suppress_binary_stdout",
    "truncate_newest_turn",
    "upload_text",
]
