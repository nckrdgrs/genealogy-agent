"""D7 LLM architectures (Sprint 7a seam/pipeline, 7b rest).

All three architectures (tool-calling, pipeline, hybrid) sit
behind :class:`ResearchArchitecture` and are selected via
``llm.architecture`` config. The 7b harness
(``genealogy d7-harness``) compares them on the golden fixture;
the shipped default is ``hybrid`` (owner chose it directly
2026-12-08, Sprint 8 — not from harness evidence); ``test``
remains selectable as the legacy worker.
"""

from genealogy_agent.architectures.base import (
    ARCHITECTURE_NAMES,
    IMPLEMENTED_ARCHITECTURES,
    ArchitectureContext,
    ArchitectureNotImplementedError,
    BudgetExceeded,
    ResearchArchitecture,
    TaskBudget,
    TaskServices,
    architecture_status,
    get_architecture,
)
from genealogy_agent.architectures.hybrid import HybridArchitecture
from genealogy_agent.architectures.pipeline import PipelineArchitecture
from genealogy_agent.architectures.skills import (
    LoadedSkill,
    SkillLoadError,
    find_skill_file,
    load_skill,
)
from genealogy_agent.architectures.tool_calling import (
    ToolCallingArchitecture,
)
from genealogy_agent.architectures.verifier import (
    VerificationResult,
    verify_extracted_claim,
)

__all__ = [
    "ARCHITECTURE_NAMES",
    "IMPLEMENTED_ARCHITECTURES",
    "ArchitectureContext",
    "ArchitectureNotImplementedError",
    "BudgetExceeded",
    "HybridArchitecture",
    "LoadedSkill",
    "PipelineArchitecture",
    "ResearchArchitecture",
    "SkillLoadError",
    "TaskBudget",
    "ToolCallingArchitecture",
    "TaskServices",
    "VerificationResult",
    "architecture_status",
    "find_skill_file",
    "get_architecture",
    "load_skill",
    "verify_extracted_claim",
]
