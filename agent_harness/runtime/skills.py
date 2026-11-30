from pathlib import Path
import yaml
from .paths import inside, linked, text_file, walk
from ..errors import HarnessError

BUNDLED_SKILLS = Path(__file__).resolve().parents[1] / "bundled_skills"

class SkillRegistry:
    max_skills = 200

    def __init__(self, root, *, bundled=None):
        self.root = Path(root).resolve()
        self.bundled = Path(bundled).resolve() if bundled is not None else None
        self.skills, self.warnings = {}, []
        self.refresh()

    @classmethod
    def installed(cls, root):
        return cls(root, bundled=BUNDLED_SKILLS)

    def _scan(self, root, source):
        skills, warnings = {}, []
        if not root.exists():
            return skills, warnings
        for folder in sorted(root.iterdir()):
            if not folder.is_dir() or linked(folder):
                continue
            try:
                p = inside(root, folder.name + "/SKILL.md", True)
                _, content = text_file(p)
                meta = {}
                if content.startswith("---"):
                    parts = content.split("---", 2)
                    if len(parts) != 3:
                        raise ValueError("frontmatter")
                    meta = yaml.safe_load(parts[1]) or {}
                    if not isinstance(meta, dict):
                        raise ValueError("metadata")
                lines = content.splitlines()
                name = meta.get("name") or next((s.lstrip("# ").strip() for s in lines if s.startswith("#")), folder.name)
                description = meta.get("description") or next((s for s in lines if s.strip() and not s.startswith("#")), "")
                skills[folder.name] = {"id": folder.name, "name": str(name),
                                           "description": str(description)[:1000], "root": folder, "source": source}
            except Exception:
                warnings.append({"id": folder.name, "error": "Missing or invalid SKILL.md"})
            if len(skills) >= self.max_skills:
                warnings.append({"error": "Skill catalog capped at 200 entries"})
                break
        return skills, warnings

    def refresh(self):
        local, warnings = self._scan(self.root, "installed")
        if self.bundled is None:
            self.skills, self.warnings = local, warnings
            return
        supplied, bundle_warnings = self._scan(self.bundled, "bundled")
        local_ids = {name.casefold() for name in local}
        extras = {name: entry for name, entry in supplied.items() if name.casefold() not in local_ids}
        self.skills, self.warnings = {**local, **extras}, warnings + bundle_warnings

    def list_skills(self):
        return {"skills": [{k: v for k,v in s.items() if k != "root"} for s in self.skills.values()],
                "warnings": self.warnings}

    def find_skills(self, query="", offset=0):
        term = query.casefold()
        matches = [s for s in self.skills.values()
                   if any(term in s[key].casefold() for key in ("id", "name", "description"))]
        page = [{"id": s["id"], "name": s["name"][:160], "description": s["description"][:240]}
                for s in matches[offset:offset + 10]]
        end = offset + len(page)
        return {"skills": page, "next_offset": end if end < len(matches) else None,
                "warnings": self.warnings[:10]}

    def get(self, skill_id):
        if skill_id not in self.skills:
            raise HarnessError("unknown_skill", "Unknown skill id. Use list_skills.", "tool")
        return self.skills[skill_id]

    def read_skill(self, skill_id):
        s = self.get(skill_id)
        raw, content = text_file(inside(s["root"], "SKILL.md", True))
        resources = [p.relative_to(s["root"]).as_posix() for p in walk(s["root"])]
        import hashlib
        return {"skill_id": skill_id, "sha256":hashlib.sha256(raw).hexdigest(), "instructions": content[:30000],
                "truncated": len(content)>30000, "resources": resources[:200],
                "usage": "Resource paths are relative to this Skill. Available actions follow the current tool list."}

    def read_skill_resource(self, skill_id, path):
        s = self.get(skill_id)
        raw, content = text_file(inside(s["root"], path, True))
        import hashlib
        return {"skill_id": skill_id, "path": path, "sha256":hashlib.sha256(raw).hexdigest(), "content": content[:30000],
                "truncated": len(content)>30000}

    def executable(self, skill_id, path, suffix):
        base = self.get(skill_id)["root"]
        p = inside(base, path, True)
        allowed = "scripts" if suffix == ".py" else "notebooks"
        if p.suffix != suffix or not p.is_relative_to(base / allowed):
            raise HarnessError("skill_path_denied", f"Use a {suffix} file under the skill's {allowed}/ directory.", "tool")
        return p

    def write_skill_file(self, skill_id, path, content, expected_sha256=""):
        import re
        from .files import FileTools
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", skill_id):
            raise HarnessError("invalid_skill_id", "Use letters, numbers, hyphens or underscores for the skill id.", "tool")
        if any(entry.get("source") == "bundled" and name.casefold() == skill_id.casefold()
               for name, entry in self.skills.items()):
            raise HarnessError("bundled_skill", "Choose a new id for a local adaptation of a bundled Skill.", "tool")
        relative = Path(path)
        if path != "SKILL.md" and (len(relative.parts) < 2 or relative.parts[0] not in ("scripts", "notebooks", "references")):
            raise HarnessError("skill_path_denied", "Write SKILL.md or a file under scripts/, notebooks/ or references/.", "tool")
        # Resolve against the registry root first, including new folders and traversal checks.
        inside(self.root, skill_id + "/" + path)
        base = self.root / skill_id
        if path != "SKILL.md" and skill_id not in self.skills:
            raise HarnessError("unknown_skill", "Create a valid SKILL.md first.", "tool")
        if path == "SKILL.md":
            if not content.strip():
                raise HarnessError("invalid_skill", "Skill instructions cannot be empty.", "tool")
            if content.startswith("---"):
                parts = content.split("---", 2)
                try:
                    if len(parts) != 3 or not isinstance(yaml.safe_load(parts[1]), dict):
                        raise ValueError()
                except (ValueError, yaml.YAMLError):
                    raise HarnessError("invalid_skill", "The YAML frontmatter must be a valid mapping.", "tool")
        result = FileTools(base, self.root.parent / ".harness").write_file(path, content, expected_sha256)
        self.refresh()
        return {**result, "skill_id":skill_id, "scope":"skill", "registered":skill_id in self.skills}
