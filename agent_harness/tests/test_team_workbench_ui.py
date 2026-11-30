"""Contract checks for the local role and team workbench entry points."""
from html.parser import HTMLParser
from pathlib import Path


class Markup(HTMLParser):
    def __init__(self):
        super().__init__()
        self.ids = set()
        self.scripts = []

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        if "id" in attrs:
            assert attrs["id"] not in self.ids
            self.ids.add(attrs["id"])
        if tag == "script":
            self.scripts.append(attrs["src"])


def test_workbench_exposes_local_role_and_team_controls():
    static = Path(__file__).resolve().parents[1] / "static"
    markup = Markup()
    markup.feed((static / "index.html").read_text(encoding="utf-8"))
    assert {"rolePicker", "agentsButton", "teamsButton", "agentsDialog", "teamsDialog"} <= markup.ids
    assert "/static/agents.js" in markup.scripts
    assert "/static/teams.js" in markup.scripts
    for name in ("agents", "teams"):
        assert (static / f"{name}.js").is_file()
