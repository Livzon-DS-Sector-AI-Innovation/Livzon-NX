"""Runtime failure codes must not include provider response bodies."""

import pytest

from app.core.llm.exceptions import (
    LLMConfigError,
    LLMOutputError,
    LLMProviderError,
    LLMRateLimitError,
)
from app.modules.agent.worker import model_failure


@pytest.mark.parametrize(
    ("error_type", "expected", "retryable"),
    [
        (LLMConfigError, "model_unconfigured", False),
        (LLMOutputError, "model_output_invalid", True),
        (LLMRateLimitError, "model_rate_limited", True),
        (LLMProviderError, "model_unavailable", True),
    ],
)
def test_runtime_fault_exposes_code_only(error_type, expected, retryable):
    error = model_failure(error_type("synthetic-private-provider-body"))
    assert error.code == expected
    assert error.retryable is retryable
    assert str(error) == expected
