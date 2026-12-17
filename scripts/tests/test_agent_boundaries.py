import runpy
from pathlib import Path

import pytest

policy = runpy.run_path(str(Path(__file__).parents[1] / "check_agent_boundaries.py"))
violations = policy["violations"]
MODULE = "dazah-backend/app/modules/hr/service.py"
PLATFORM = "dazah-backend/app/platform/integrations/feishu/utils.py"
RUNTIME = "dazah-agent-runtime/src/dazah_agent_runtime/workflow.py"


@pytest.mark.parametrize(
    "path,source",
    [
        (PLATFORM, "from app import modules as business"),
        (PLATFORM, "from ....modules.hr import service"),
        (MODULE, "from ..quality import repository as repo"),
        (MODULE, "from openai import AsyncOpenAI as Client"),
        (MODULE, "from app.core.llm.client import llm_client"),
        (MODULE, "os.getenv('HERMES_EXAMPLE')"),
        (MODULE, "from os import getenv as env\nenv('DAZAH_LLM_EXAMPLE')"),
        (MODULE, "import os as system\nsystem.environ.get('LLM_EXAMPLE')"),
        (MODULE, "os.environ['LLM_EXAMPLE']"),
        (MODULE, "get_settings().DAZAH_LLM_EXAMPLE"),
        (MODULE, "client.post(f'{url}/chat/completions')"),
        (MODULE, "llm_client.chat(messages)"),
        (MODULE, "from app.core.llm import llm_client as model\nmodel.chat(messages)"),
        (MODULE, "agent_tool(write=True, confirmation_required=False)"),
        (MODULE, "AgentToolSpec(write=True)"),
        (MODULE, "AgentToolSpec(name, summary, schema, handler, True)"),
        (
            MODULE,
            "from app.modules.agent.tools import AgentToolSpec as Spec\nSpec(write=True)",
        ),
        (MODULE, "AgentToolSpec(human_decision_required=True)"),
        (MODULE, "agent_tool(human_decision_required=True, workflow_allowed=True)"),
        (RUNTIME, "import app.modules.hr"),
        (RUNTIME, "from httpx import AsyncClient"),
        ("dazah-backend/app/models/hr.py", "pass"),
    ],
)
def test_prohibited_dependencies(path, source):
    assert violations(path, source)


def test_public_interfaces_and_decorator_defaults():
    assert not violations(
        MODULE,
        """
from app.modules.hr import repository
from app.modules.quality.public_api import get_product
from app.core.llm import llm_client
llm_client.chat(messages, response_format=None)
agent_tool(write=True)
AgentToolSpec(write=True, confirmation_required=True,
              human_decision_required=True, workflow_allowed=False)
""",
    )
    assert not violations(PLATFORM, "from . import auth")
    assert not violations(RUNTIME, "from typing import Protocol")


def test_existing_violation_cannot_offset_another_or_multiply():
    old = violations(MODULE, "import openai")
    assert not old - old
    assert violations(MODULE, "import anthropic") - old
    assert violations(MODULE, "import openai\nimport openai") - old


def test_example_keys_ignore_comments_and_values():
    assert policy["example_keys"](b"# OFF=X\nexport A=1\nB = two\nA=3") == {b"A", b"B"}


def test_env_drift_is_incremental(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    compare = policy["new_env_mismatches"]
    old = {".env.example": b"OLD=\nBOTH=1", ".env.local.example": b"BOTH=2"}
    monkeypatch.setitem(
        compare.__globals__, "git", lambda _, ref: old[ref.split(":")[1]]
    )
    for path, data in old.items():
        Path(path).write_bytes(data)
    assert not compare("base")
    Path(".env.local.example").write_bytes(b"NEW=value")
    assert compare("base") == {b"NEW", b"BOTH"}
