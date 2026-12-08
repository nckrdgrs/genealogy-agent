"""D7 LLM architectures (Sprint 7a: seam, skills, pipeline).

All three architectures (tool-calling, pipeline, hybrid) sit
behind :class:`ResearchArchitecture` and are selected via
``llm.architecture`` config. 7a ships the pipeline; 7b adds
tool-calling + hybrid + the harness that picks the default.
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
from genealogy_agent.architectures.pipeline import PipelineArchitecture
from genealogy_agent.architectures.skills import (
    LoadedSkill,
    SkillLoadError,
    find_skill_file,
    load_skill,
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
    "LoadedSkill",
    "PipelineArchitecture",
    "ResearchArchitecture",
    "SkillLoadError",
    "TaskBudget",
    "TaskServices",
    "VerificationResult",
    "architecture_status",
    "find_skill_file",
    "get_architecture",
    "load_skill",
    "verify_extracted_claim",
]
