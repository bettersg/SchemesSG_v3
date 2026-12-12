import json

import agent.probe as probe
import pytest


class _AuthError(Exception):
    status_code = 401


@pytest.mark.parametrize(
    ("invoke", "outcome", "error_type", "severity"),
    [(None, "ok", None, "INFO"), (_AuthError("401"), "error", "llm_auth", "ERROR")],
)
def test_probe_calls_the_router_model_and_prints_one_record(mocker, capsys, invoke, outcome, error_type, severity):
    llm = mocker.Mock()
    llm.invoke.side_effect = invoke
    loader = mocker.patch.object(probe, "LLMManager")
    loader.return_value.get_llm.return_value = llm

    assert probe.probe_llm() is (outcome == "ok")

    loader.assert_called_once_with(probe.MODEL_NAME)
    loader.return_value.modify_llm.assert_called_once_with(max_tokens=probe.PROBE_MAX_TOKENS)
    record = json.loads(capsys.readouterr().out)
    assert (
        record["schemes.probe.name"],
        record["schemes.probe.outcome"],
        record.get("error.type"),
        record["severity"],
    ) == (
        "llm",
        outcome,
        error_type,
        severity,
    )
