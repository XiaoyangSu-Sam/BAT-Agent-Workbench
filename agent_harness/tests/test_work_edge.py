import os

from agent_harness.operational_browser import OperationalBrowsers
from agent_harness.work_edge import edge_window_args, work_edge_evidence


def test_normal_edge_launch_and_observed_ticket_fields():
    edge = r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"
    url = "https://jira.example.test/browse/OPS-17"
    assert OperationalBrowsers().uses_work_edge(url) == (os.name == "nt")
    assert not OperationalBrowsers().uses_work_edge("http://127.0.0.1:9000/query")
    assert edge_window_args(edge, url, "") == [edge, "--new-window", url]
    assert edge_window_args(edge, url, "Profile 2") == [edge, "--new-window", "--profile-directory=Profile 2", url]

    rows = [{"kind": kind, "name": name} for kind, name in [
        ("link", "OPS-17"), ("heading", "Restore alerts"), ("heading", "Description"),
        ("text", "Route sample alerts to the backup queue."), ("heading", "Details"),
        ("text", "Status"), ("button", "In progress"), ("heading", "Comments"),
        ("text", "This comment is outside the description."),
    ]]
    issue = work_edge_evidence({"url": url, "title": "Fixture Jira", "rows": rows}, None)["jira_issue"]
    assert issue == {"key": "OPS-17", "title": "Restore alerts", "status": "In progress",
                     "description_state": "present", "description": "Route sample alerts to the backup queue."}
