from hashlib import sha256
from pathlib import Path
import yaml
from .paths import inside, linked, text_file, walk
from ..errors import HarnessError

BUNDLED_SKILLS = Path(__file__).resolve().parents[1] / "bundled_skills"
SKILL_PAGE_SIZE = 30000


def skill_metadata(content):
    lines = content.splitlines(keepends=True)
    if not lines or lines[0].rstrip() != "---":
        return {}
    end = next((index for index, line in enumerate(lines[1:], 1) if line.rstrip() == "---"), None)
    if end is None:
        raise ValueError("Unclosed Skill frontmatter.")
    metadata = yaml.safe_load("".join(lines[1:end]))
    if not isinstance(metadata, dict) or any(
            key in metadata and not isinstance(metadata[key], str) for key in ("name", "description")):
        raise ValueError("Skill frontmatter must have a metadata mapping with text names and descriptions.")
    return metadata


def _skill_page(path, offset, limit, expected_sha256):
    raw, text = text_file(path)
    digest = sha256(raw).hexdigest()
    if expected_sha256 is not None and digest != expected_sha256:
        raise HarnessError("file_conflict", "The Skill file changed between pages. Read it again from the beginning.", "tool")
    if not 0 <= offset <= len(text) or not 1 <= limit <= SKILL_PAGE_SIZE:
        raise HarnessError("invalid_range", "Use a valid Skill file offset and a page size up to 30,000 characters.", "tool")
    stop = offset + limit
    return text[offset:stop], {"sha256": digest, "offset": offset, "next_offset": stop if stop < len(text) else None,
                               "truncated": bool(offset or stop < len(text))}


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
                meta = skill_metadata(content)
                lines = content.splitlines()
                name = meta.get("name") or next((s.lstrip("# ").strip() for s in lines if s.startswith("#")), folder.name)
                description = meta.get("description") or next((s for s in lines if s.strip() and not s.startswith("#")), "")
                skills[folder.name] = {"id": folder.name, "name": str(name),
                                           "description": str(description)[:1000], "root": folder, "source": source}
                if not meta.get("name") or not meta.get("description"):
                    skills[folder.name]["legacy_metadata"] = True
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

    def read_skill(self, skill_id, offset=0, limit=SKILL_PAGE_SIZE, expected_sha256=None):
        s = self.get(skill_id)
        text, page = _skill_page(inside(s["root"], "SKILL.md", True), offset, limit, expected_sha256)
        resources = [p.relative_to(s["root"]).as_posix() for p in walk(s["root"])]
        return {"skill_id": skill_id, "instructions": text, **page, "resources": resources[:200],
                "usage": "Resource paths are relative to this Skill. Available actions follow the current tool list."}

    def read_skill_resource(self, skill_id, path, offset=0, limit=SKILL_PAGE_SIZE, expected_sha256=None):
        s = self.get(skill_id)
        text, page = _skill_page(inside(s["root"], path, True), offset, limit, expected_sha256)
        return {"skill_id": skill_id, "path": path, "content": text, **page}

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
        resources = ("scripts", "notebooks", "references", "assets")
        if path != "SKILL.md" and (len(relative.parts) < 2 or relative.parts[0] not in resources):
            raise HarnessError("skill_path_denied", "Write SKILL.md or a file under scripts/, notebooks/, references/ or assets/.", "tool")
        # Resolve against the registry root first, including new folders and traversal checks.
        inside(self.root, skill_id + "/" + path)
        base = self.root / skill_id
        if path != "SKILL.md" and skill_id not in self.skills:
            raise HarnessError("unknown_skill", "Create a valid SKILL.md first.", "tool")
        if path == "SKILL.md":
            if not content.strip():
                raise HarnessError("invalid_skill", "Skill instructions cannot be empty.", "tool")
            try:
                skill_metadata(content)
            except (ValueError, yaml.YAMLError, RecursionError) as exc:
                raise HarnessError("invalid_skill", "The YAML frontmatter must be a valid Skill metadata mapping.", "tool") from exc
        result = FileTools(base, self.root.parent / ".harness").write_file(path, content, expected_sha256)
        self.refresh()
        return {**result, "skill_id":skill_id, "scope":"skill", "registered":skill_id in self.skills}
