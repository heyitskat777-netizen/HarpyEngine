"""Offline provider accounting. No request is sent to a model."""

import json

import pytest
from pydantic import BaseModel

from girlframe.ai.model_transport import (
    ModelBudgetExhausted,
    ModelLimits,
    ModelTimeout,
    ModelUnavailable,
    OpenAIResponses,
    TokenUsage,
)


class Reply(BaseModel):
    answer: str


def test_usage_survives_incomplete_and_rejected_responses_without_double_counting():
    reported = {
        "input_tokens": 4000,
        "output_tokens": 500,
        "total_tokens": 4500,
        "input_tokens_details": {
            "cached_tokens": 2048,
            "cache_write_tokens": 1280,
            "cache_write_tokens_details": {"ttl_30m_tokens": 1024, "ttl_12h_tokens": 256},
        },
        "output_tokens_details": {"reasoning_tokens": 300},
    }
    responses = iter(
        [
            {"status": "incomplete", "usage": reported},
            {
                "status": "completed",
                "usage": {"input_tokens": 17, "output_tokens": 2},
                "output": [],
            },
        ]
    )

    def offline(request, timeout):
        assert "usage_role" not in json.loads(request.data)
        response = next(responses, None)
        if response is None:
            raise TimeoutError()
        return json.dumps(response).encode()

    client = OpenAIResponses(
        model="fixture",
        api_key="inert",
        limits=ModelLimits(attempts=3, output_tokens=500),
        post=offline,
    )
    for error in (ModelUnavailable, ModelUnavailable, ModelTimeout, ModelBudgetExhausted):
        with pytest.raises(error):
            client.generate("fixture", {}, Reply)
    usage = client.token_usage()
    assert usage["attempts"] == 3
    assert usage["input_tokens"] == 4017 and usage["output_tokens"] == 502
    assert usage["cached_tokens"] == 2048 and usage["cache_write_tokens"] == 1280
    assert usage["ttl_30m_tokens"] == 1024 and usage["ttl_12h_tokens"] == 256
    assert usage["reasoning_tokens"] == 300 and usage["reasoning_tokens_calls"] == 1
    assert client.status()["reported_usage_calls"] == 2


def test_untrusted_or_missing_usage_is_not_reported_as_zero():
    base = {"input_tokens": 2000, "output_tokens": 100}
    assert TokenUsage.parse(base | {"total_tokens": 100}) is None
    assert TokenUsage.parse(base | {"input_tokens": True}) is None
    usage = TokenUsage.parse(
        base
        | {
            "input_tokens_details": {"cached_tokens": 1500, "cache_write_tokens": 600},
            "output_tokens_details": {"reasoning_tokens": 101},
        }
    )
    assert usage.cached_tokens is usage.cache_write_tokens is usage.reasoning_tokens is None
    detail = TokenUsage.parse(
        base
        | {
            "input_tokens_details": {
                "cached_tokens": 0,
                "cache_write_tokens": 1024,
                "cache_write_tokens_details": {"ttl_30m_tokens": 1024, "ttl_12h_tokens": 1},
            }
        }
    )
    assert detail.cached_tokens == 0 and detail.cache_write_tokens == 1024
    assert detail.ttl_30m_tokens is detail.ttl_12h_tokens is None
