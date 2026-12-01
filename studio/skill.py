"""Copy the packaged infographic skill into $STUDIO_DATA and load its prompt."""

from __future__ import annotations

import hashlib
import json
import logging
import shutil
from pathlib import Path

logger = logging.getLogger("studio")

PACKAGE_SKILL_DIR = Path(__file__).resolve().parent / "skills" / "infographic"
REFERENCE_RELATIVE = Path("references") / "design-and-rendering.md"
SYSTEM_PROMPT_SEPARATOR = "\n\n---\n\n"


def skill_sha256(root: Path) -> str:
    digest = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        relative = path.relative_to(root).as_posix().encode("utf-8")
        digest.update(relative)
        digest.update(b"\0")
        digest.update(path.read_bytes())
    return digest.hexdigest()


def sync_infographic_skill(data_dir: Path) -> str | None:
    src = PACKAGE_SKILL_DIR
    if not (src / "SKILL.md").is_file():
        logger.warning(
            json.dumps(
                {
                    "service": "studio",
                    "event": "skill_sync",
                    "skill": "infographic",
                    "error": "packaged skill is missing",
                }
            )
        )
        return None
    dest = data_dir / "skills" / "infographic"
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(src, dest)
    digest = skill_sha256(dest)
    logger.info(
        json.dumps(
            {
                "service": "studio",
                "event": "skill_sync",
                "skill": "infographic",
                "sha256": digest,
                "dest": str(dest),
            }
        )
    )
    return digest


def build_system_prompt(skill: str, reference: str) -> str:
    return f"{skill.rstrip()}{SYSTEM_PROMPT_SEPARATOR}{reference.lstrip()}"


def load_skill_and_skeleton(data_dir: Path) -> tuple[str, str]:
    root = data_dir / "skills" / "infographic"
    skill_path = root / "SKILL.md"
    skeleton_path = root / "assets" / "poster-template.html"
    reference_path = root / REFERENCE_RELATIVE
    if (
        not skill_path.is_file()
        or not skeleton_path.is_file()
        or not reference_path.is_file()
    ):
        raise FileNotFoundError("Infographic skill is not installed under the data dir.")
    return (
        build_system_prompt(
            skill_path.read_text(encoding="utf-8"),
            reference_path.read_text(encoding="utf-8"),
        ),
        skeleton_path.read_text(encoding="utf-8"),
    )
