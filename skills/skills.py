import yaml
from pathlib import Path

from config import SKILLS_DIR


class SkillManager:
    def __init__(self, skills_dir: Path = SKILLS_DIR):
        self.skills_dir = skills_dir
        self._registry: dict[str, dict] = {}
        self._scan()

    def _parse_frontmatter(self, text: str) -> tuple[dict, str]:
        if not text.startswith("---"):
            return {}, text
        parts = text.split("---", 2)
        if len(parts) < 3:
            return {}, text
        try:
            meta = yaml.safe_load(parts[1]) or {}
        except yaml.YAMLError:
            meta = {}
        return meta, parts[2].strip()

    def _scan(self):
        if not self.skills_dir.exists():
            return
        for d in sorted(self.skills_dir.iterdir()):
            if not d.is_dir():
                continue
            manifest = d / "SKILL.md"
            if not manifest.exists():
                continue
            raw = manifest.read_text(encoding='utf-8')
            meta, body = self._parse_frontmatter(raw)
            name = meta.get("name", d.name)
            desc = meta.get("description", raw.split("\n")[0].lstrip("#").strip())
            self._registry[name] = {"name": name, "description": desc, "content": raw}

    def list(self) -> str:
        return "\n".join(
            f"- **{s['name']}**: {s['description']}"
            for s in self._registry.values()
        )

    def load(self, name: str) -> str:
        skill = self._registry.get(name)
        if not skill:
            return f"Skill not found: {name}"
        return skill["content"]


# Singleton instance
skills = SkillManager()

# Backward-compatible aliases
list_skills = skills.list
load_skill = skills.load

