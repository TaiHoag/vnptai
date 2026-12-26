"""Domain-general static Casebank retriever driven by EnvManifest topology and modalities."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..stages.prober import EnvManifest

_CASEBANK_DIR = Path(__file__).resolve().parent
_INDEX_PATH = _CASEBANK_DIR / "index.json"


@dataclass
class CaseCard:
    """A single offline-curated, domain-general modality card."""

    id: str
    task_type: str
    difficulty: str
    priority: int
    file: str
    content: str
    verify_checks: list[str] = field(default_factory=list)
    score: int = 0


def load_casebank_index(index_path: Path | None = None) -> list[dict[str, Any]]:
    """Load the bundled read-only Casebank index JSON."""
    path = index_path or _INDEX_PATH
    if not path.is_file():
        return []
    raw = json.loads(path.read_text(encoding="utf-8"))
    return raw if isinstance(raw, list) else []


def _extract_ext(file_entry: dict[str, Any]) -> str:
    ext = str(file_entry.get("ext", "")).lower().strip()
    if ext:
        return ext if ext.startswith(".") else f".{ext}"
    name = str(file_entry.get("path") or file_entry.get("name") or "").lower()
    if "." in name:
        return f".{name.rsplit('.', 1)[1]}"
    return ""


def _infer_capabilities(manifest: EnvManifest, exts: set[str], input_dirs: list[str]) -> set[str]:
    """Derive generic boolean capability flags from EnvManifest fields."""
    caps: set[str] = set()
    raw_caps = getattr(manifest, "capabilities", None) or {}
    if isinstance(raw_caps, dict):
        for key, val in raw_caps.items():
            if val:
                caps.add(str(key).lower())

    topology = str(getattr(manifest, "topology", "") or "").upper()
    if topology == "GUI_HTTP" or bool(getattr(manifest, "gui_http", False)):
        caps.add("gui_http")
    if topology == "GUI_X11" or bool(getattr(manifest, "gui_x11", False)):
        caps.add("gui_x11")
    if topology == "BIZ_HTTP":
        caps.add("has_http_portal")

    hosts = [str(h).lower() for h in (getattr(manifest, "hosts", None) or [])]
    non_gui_local_hosts = [h for h in hosts if h.endswith(".local") and not h.startswith("gui.")]
    if len(set(non_gui_local_hosts)) >= 2:
        caps.add("is_multi_service")
    if non_gui_local_hosts and topology not in ("GUI_HTTP", "GUI_X11"):
        caps.add("has_http_portal")

    if exts & {".xml"}:
        caps.add("has_xml")
    if exts & {".xlsx", ".xlsm", ".xls"} or bool(getattr(manifest, "xlsx_docs", None)):
        caps.add("has_xlsx")
    if exts & {".xlsx", ".xlsm", ".xls", ".csv", ".tsv"}:
        caps.add("has_tabular")
    if exts & {".docx"}:
        caps.add("has_docx")
    if exts & {".gz", ".zip", ".tar", ".tgz"}:
        caps.add("has_archives")
    if exts & {".log", ".1", ".2"}:
        caps.add("has_logs")
    if exts & {".conf", ".ini", ".env", ".service", ".jobs"}:
        caps.add("has_configs")

    img_exts = {".png", ".jpg", ".jpeg", ".webp", ".tif", ".tiff", ".bmp"}
    img_count = sum(1 for f in (getattr(manifest, "input_files", None) or []) if _extract_ext(f) in img_exts)
    scanned_count = len(getattr(manifest, "scanned_pdfs", None) or [])
    if img_count > 0:
        caps.add("has_images")
    if scanned_count > 0:
        caps.add("has_scanned_pdfs")
    if img_count + scanned_count >= 3:
        caps.add("has_heavy_scans")

    if len(input_dirs) > 1:
        caps.add("multi_dir")

    return caps


class CasebankRetriever:
    """Deterministic modality pre-filter and card loader backed by bundled package files."""

    def __init__(self, base_dir: Path | None = None) -> None:
        self.base_dir = Path(base_dir) if base_dir else _CASEBANK_DIR
        self.index_path = self.base_dir / "index.json"
        self.entries: list[dict[str, Any]] = load_casebank_index(self.index_path)
        self._by_id: dict[str, dict[str, Any]] = {
            str(entry["id"]): entry for entry in self.entries if entry.get("id")
        }

    def _build_card(self, entry: dict[str, Any], score: int = 0) -> CaseCard | None:
        rel_file = str(entry.get("file", "")).strip()
        if not rel_file:
            return None
        card_path = self.base_dir / rel_file
        if not card_path.is_file():
            return None
        return CaseCard(
            id=str(entry.get("id", "")),
            task_type=str(entry.get("task_type", "CLI_DATA")),
            difficulty=str(entry.get("difficulty", "MEDIUM")),
            priority=int(entry.get("priority", 0)),
            file=rel_file,
            content=card_path.read_text(encoding="utf-8").strip(),
            verify_checks=[str(c) for c in (entry.get("verify_checks") or [])],
            score=score,
        )

    def score_candidates(self, manifest: EnvManifest, instruction: str) -> list[tuple[int, dict[str, Any]]]:
        """Score every Casebank modality card against `manifest` and generic instruction cues.

        Zero task IDs, hardcoded example filenames, or portal URL skins are used.
        """
        low_instr = (instruction or "").lower()
        topology = str(getattr(manifest, "topology", "") or "").upper()
        input_files = list(getattr(manifest, "input_files", None) or [])
        exts = {_extract_ext(f) for f in input_files if _extract_ext(f)}
        input_dirs = [str(d).rstrip("/") for d in (getattr(manifest, "input_dirs", None) or []) if str(d).strip()]
        non_default_dirs = [d for d in input_dirs if d != "/app/files"]
        hosts = [str(h).lower() for h in (getattr(manifest, "hosts", None) or [])]
        non_gui_local_hosts = [h for h in hosts if h.endswith(".local") and not h.startswith("gui.")]
        has_session = bool(getattr(manifest, "has_session_cookie", False))
        scanned_pdfs = list(getattr(manifest, "scanned_pdfs", None) or [])
        xlsx_docs = list(getattr(manifest, "xlsx_docs", None) or [])
        file_count = max(len(input_files), int(getattr(manifest, "input_hash_count", 0) or 0))
        caps = _infer_capabilities(manifest, exts, input_dirs)

        is_gui_topology = topology in ("GUI_HTTP", "GUI_X11") or bool(getattr(manifest, "gui_http", False)) or bool(getattr(manifest, "gui_x11", False))

        scored: list[tuple[int, dict[str, Any]]] = []
        for entry in self.entries:
            triggers = entry.get("triggers") or {}
            base_prio = int(entry.get("priority", 50))
            score = 0

            # 1. Topology match
            trig_topos = {str(t).upper() for t in (triggers.get("topologies") or [])}
            if topology and topology in trig_topos:
                score = max(score, base_prio + 10)

            # 2. Capability flags (derived + manifest.capabilities)
            trig_caps = {str(c).lower() for c in (triggers.get("capabilities") or [])}
            if trig_caps and (caps & trig_caps):
                # Avoid pulling http_portal solely due to unrelated metadata on pure GUI tasks
                if entry.get("id") == "http_portal" and is_gui_topology and "is_multi_service" not in caps:
                    pass
                else:
                    score = max(score, base_prio + 5)

            # 3. Generic .local host mode (no hardcoded hostnames)
            local_mode = str(triggers.get("local_host_mode", "none")).lower()
            if local_mode == "non_gui_local" and non_gui_local_hosts and not is_gui_topology:
                score = max(score, base_prio)

            # 4. Session cookie capability
            if triggers.get("requires_session") and has_session and not is_gui_topology:
                score = max(score, base_prio)

            # 5. File extensions
            trig_exts = {str(e).lower() for e in (triggers.get("exts") or [])}
            if trig_exts and (exts & trig_exts):
                score = max(score, base_prio)

            # 6. Multi-directory / non-default input directory layout
            if triggers.get("multi_dir") and (len(input_dirs) > 1 or bool(non_default_dirs)):
                score = max(score, base_prio)

            # 7. Scanned PDFs and XLSX docs flags
            if triggers.get("scanned_pdf") and bool(scanned_pdfs):
                score = max(score, base_prio)
            if triggers.get("xlsx_docs") and bool(xlsx_docs):
                score = max(score, base_prio)

            # 8. High file-count threshold (generic batch ops signal)
            min_files = int(triggers.get("min_input_files", 0) or 0)
            if min_files > 0 and file_count >= min_files:
                score = max(score, base_prio - 2)

            # 9. Generic modality keywords (strictly domain-general terms)
            trig_kws = [str(k).lower() for k in (triggers.get("keywords") or [])]
            if trig_kws and any(k in low_instr for k in trig_kws):
                score = max(score, base_prio - 4)

            if score > 0:
                scored.append((score, entry))

        scored.sort(key=lambda item: (-item[0], -int(item[1].get("priority", 0)), str(item[1].get("id", ""))))
        return scored

    def retrieve(
        self,
        manifest: EnvManifest,
        instruction: str,
        *,
        max_cards: int = 2,
        min_score: int = 50,
    ) -> list[CaseCard]:
        """Return up to `max_cards` matching CaseCards, or [] if nothing meets `min_score`."""
        if max_cards <= 0:
            return []
        candidates = self.score_candidates(manifest, instruction)
        chosen: list[CaseCard] = []
        seen: set[str] = set()
        for score, entry in candidates:
            if score < min_score:
                continue
            cid = str(entry.get("id", ""))
            if not cid or cid in seen:
                continue
            card = self._build_card(entry, score=score)
            if card is None:
                continue
            chosen.append(card)
            seen.add(cid)
            if len(chosen) >= max_cards:
                break
        return chosen

    @staticmethod
    def collect_verify_checks(cards: list[CaseCard], *, max_checks: int = 8) -> list[str]:
        """Deduplicate verification checks across selected cards to feed Context [C] and Gate [V]."""
        checks: list[str] = []
        seen: set[str] = set()
        for card in cards:
            for chk in card.verify_checks:
                norm = chk.strip()
                if norm and norm not in seen:
                    checks.append(norm)
                    seen.add(norm)
                    if len(checks) >= max_checks:
                        return checks
        return checks
