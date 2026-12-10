"""The exported n8n workflows: wired up, free of secrets, and doing what the plan says."""

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

N8N = Path(__file__).parents[1] / "n8n"
FILES = ["a-weekday-digest.json", "b-on-demand.json"]


def load(name: str) -> dict:
    return json.loads((N8N / "workflows" / name).read_text(encoding="utf-8"))


def nodes(workflow: dict) -> dict[str, dict]:
    return {n["name"]: n for n in workflow["nodes"]}


def targets(workflow: dict, name: str, output: int = 0) -> list[str]:
    return [link["node"] for link in workflow["connections"][name]["main"][output]]


def config(workflow: dict) -> dict:
    return {
        a["name"]: a["value"]
        for a in nodes(workflow)["Config"]["parameters"]["assignments"]["assignments"]
    }


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_the_json_matches_its_sources():
    result = subprocess.run(
        [shutil.which("node"), str(N8N / "build.js"), "--check"], capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("name", FILES)
def test_every_link_joins_two_nodes_and_every_node_is_linked(name):
    workflow = load(name)
    names = [n["name"] for n in workflow["nodes"]]
    assert len(names) == len(set(names)) == len({n["id"] for n in workflow["nodes"]})

    linked = set()
    for source, outputs in workflow["connections"].items():
        for output in outputs["main"]:
            for link in output:
                linked |= {source, link["node"]}
    assert linked == set(names)


@pytest.mark.parametrize("name", FILES)
def test_the_template_is_inactive_and_holds_only_placeholders(name):
    workflow = load(name)
    assert workflow["active"] is False
    settings = config(workflow)
    for key in ("baseUrl", "chatId", "sheetId"):
        if key in settings:
            assert "REPLACE_WITH_" in settings[key]
    for node in workflow["nodes"]:
        for credential in node.get("credentials", {}).values():
            assert credential["id"] == "REPLACE_ME"
    text = json.dumps(workflow)
    assert not re.search(r"sk-[A-Za-z0-9_-]{20}|\b\d{8,10}:[A-Za-z0-9_-]{35}\b", text)


@pytest.mark.parametrize("name", FILES)
def test_health_is_checked_before_anything_is_submitted(name):
    workflow = load(name)
    assert targets(workflow, "Health check") == ["Online?"]
    assert targets(workflow, "Online?", 0) == ["Tickers"]
    assert targets(workflow, "Online?", 1) == ["Send offline notice"]
    assert "FinScout offline" in nodes(workflow)["Send offline notice"]["parameters"]["text"]
    # An unreachable service must not stop the workflow.
    assert nodes(workflow)["Health check"]["onError"] == "continueRegularOutput"


@pytest.mark.parametrize("name", FILES)
def test_polling_loops_until_done_with_a_cap(name):
    workflow = load(name)
    assert targets(workflow, "All done?", 1) == ["Wait"]
    assert config(workflow)["maxAttempts"] >= 1
    assert "maxAttempts" in nodes(workflow)["Poll step"]["parameters"]["jsCode"]


@pytest.mark.parametrize("name", FILES)
def test_research_calls_use_the_api_key_credential_and_health_does_not(name):
    by_name = nodes(load(name))
    for call in ("Submit", "Get status"):
        assert "httpHeaderAuth" in by_name[call]["credentials"]
    assert "credentials" not in by_name["Health check"]


def test_the_digest_runs_on_weekdays_at_eight_in_sofia():
    workflow = load(FILES[0])
    trigger = nodes(workflow)["Weekdays 08:00"]["parameters"]["rule"]["interval"][0]
    assert trigger["expression"] == "0 8 * * 1-5"
    assert workflow["settings"]["timezone"] == "Europe/Sofia"
    assert targets(workflow, "All done?", 0) == ["Format digest", "Sheet rows"]


def test_only_the_owners_chat_can_start_a_run():
    workflow = load(FILES[1])
    assert targets(workflow, "Config") == ["Read request"]
    assert "message.chat.id" in nodes(workflow)["Read request"]["parameters"]["jsCode"]


def test_a_request_gets_the_whole_thesis_and_the_digest_stays_short():
    reply = nodes(load(FILES[1]))["Format reply"]["parameters"]["jsCode"]
    digest = nodes(load(FILES[0]))["Format digest"]["parameters"]["jsCode"]
    assert "runs.flatMap(formatThesis)" in reply
    assert "return formatDigest(runs, title)" in digest
