"""Skills-file loading (GEN-092, SPEC §9.2).

The skills file is the agent's loaded procedure: research loop,
tool descriptions, evidence/conflict rules, and stopping rules.
It is versioned like a prompt (frontmatter ``version`` plus a
content hash), injected as the system prompt for LLM steps, and
recorded with findings so a proposal can be traced to the exact
procedure text that produced it. Changing the file changes agent
behaviour without code changes — that is the point of GEN-092,
and a test proves the edited text reaches the prompt.

Location: ``skills/genealogy-research/SKILL.md`` at the project
root (the D7 test plan's path). The loader also accepts an
explicit path (tests, owner experiments) and falls back to a
package-relative copy so an installed tree still finds it.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

__all__ = [
    "LoadedSkill",
    "SkillLoadError",
    "default_skill_candidates",
    "find_skill_file",
    "load_skill",
]

SKILL_RELATIVE_PATH = Path("skills") / "genealogy-research" / "SKILL.md"


class SkillLoadError(RuntimeError):
    """The skills file is missing or malformed; fail clearly."""


@dataclass(frozen=True)
class LoadedSkill:
    """One loaded, versioned skills file."""

    name: str
    version: str
    description: str
    text: str
    path: Path
    sha256: str

    def system_prompt(self) -> str:
        """The skills text as a system prompt, version-stamped."""
        return (
            f"[skills:{self.name}@{self.version} sha256:{self.sha256[:12]}]\n"
            f"{self.text.strip()}"
        )

    def audit_dict(self) -> dict[str, str]:
        return {
            "name": self.name,
            "version": self.version,
            "sha256": self.sha256,
        }


def default_skill_candidates() -> list[Path]:
    """Where the shipped skills file may live, in search order."""
    package_dir = Path(__file__).resolve().parent.parent
    return [
        Path.cwd() / SKILL_RELATIVE_PATH,
        package_dir.parent / SKILL_RELATIVE_PATH,
        package_dir / SKILL_RELATIVE_PATH,
    ]


def find_skill_file(path: str | Path | None = None) -> Path:
    """Resolve the skills file or raise a clear error."""
    if path is not None:
        candidate = Path(path)
        if candidate.is_dir():
            candidate = candidate / "genealogy-research" / "SKILL.md"
        if candidate.is_file():
            return candidate
        raise SkillLoadError(f"skills file not found: {candidate}")
    for candidate in default_skill_candidates():
        if candidate.is_file():
            return candidate
    searched = ", ".join(str(c) for c in default_skill_candidates())
    raise SkillLoadError(
        f"skills file not found (searched: {searched}); "
        "the pipeline architecture needs skills/genealogy-research/SKILL.md"
    )


def _split_frontmatter(raw: str, path: Path) -> tuple[dict[str, Any], str]:
    if not raw.startswith("---"):
        raise SkillLoadError(
            f"skills file {path} has no YAML frontmatter "
            "(name/version/description are required for versioning)"
        )
    parts = raw.split("---", 2)
    if len(parts) < 3:
        raise SkillLoadError(f"skills file {path} has unterminated frontmatter")
    try:
        meta = yaml.safe_load(parts[1]) or {}
    except yaml.YAMLError as exc:
        raise SkillLoadError(
            f"skills file {path} frontmatter is not valid YAML: {exc}"
        ) from exc
    if not isinstance(meta, dict):
        raise SkillLoadError(f"skills file {path} frontmatter must be a mapping")
    return meta, parts[2].strip()


def load_skill(path: str | Path | None = None) -> LoadedSkill:
    """Load and version-check the genealogy-research skills file."""
    skill_path = find_skill_file(path)
    raw = skill_path.read_text(encoding="utf-8-sig")
    meta, body = _split_frontmatter(raw, skill_path)
    name = str(meta.get("name") or "").strip()
    version = str(meta.get("version") or "").strip()
    description = str(meta.get("description") or "").strip()
    if not name or not version:
        raise SkillLoadError(
            f"skills file {skill_path} frontmatter must set name and version"
        )
    if not body:
        raise SkillLoadError(f"skills file {skill_path} has an empty body")
    return LoadedSkill(
        name=name,
        version=version,
        description=description,
        text=body,
        path=skill_path,
        sha256=hashlib.sha256(raw.encode("utf-8")).hexdigest(),
    )
