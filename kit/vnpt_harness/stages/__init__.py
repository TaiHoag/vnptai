"""Execution stages for VNPT Track 2 Harness v6.0."""

from ._json_utils import extract_first_json_object, extract_last_json_object
from .gui_engine import GUIEngine
from .post_audit import (
    AuditReport,
    promote_staged_outputs_if_needed,
    run_bounded_repair,
    run_post_audit,
    verify_post_commit_readback,
)
from .prober import EnvManifest, run_prober
from .verifier_gate import GateVerdict, PreCommitGate, hash_staged_dir, load_policy_docs, staged_hashes_from_info
from .vision_batch import run_batch_inspect_documents

__all__ = [
    "AuditReport",
    "EnvManifest",
    "GUIEngine",
    "GateVerdict",
    "PreCommitGate",
    "extract_first_json_object",
    "extract_last_json_object",
    "hash_staged_dir",
    "load_policy_docs",
    "promote_staged_outputs_if_needed",
    "run_batch_inspect_documents",
    "run_bounded_repair",
    "run_post_audit",
    "run_prober",
    "staged_hashes_from_info",
    "verify_post_commit_readback",
]
