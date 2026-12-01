import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from src.backend.agents.llm_client import LLMClient


@pytest.mark.asyncio
async def test_parse_json_direct():
    client = LLMClient()
    raw = '{"decision": "APPROVED", "reason": "Test setup valid"}'
    parsed = client._parse_json(raw)
    assert parsed is not None
    assert parsed["decision"] == "APPROVED"
    assert parsed["reason"] == "Test setup valid"


@pytest.mark.asyncio
async def test_parse_json_with_markdown_ticks():
    client = LLMClient()
    raw = '```json\n{"action": "LONG", "rr_ratio": 2.5}\n```'
    parsed = client._parse_json(raw)
    assert parsed is not None
    assert parsed["action"] == "LONG"
    assert parsed["rr_ratio"] == 2.5


@pytest.mark.asyncio
async def test_parse_json_invalid():
    client = LLMClient()
    raw = "Invalid non-json output"
    parsed = client._parse_json(raw)
    assert parsed is None


@pytest.mark.asyncio
async def test_groq_active_property():
    # Inactive without key -> deterministic algorithmic fallback
    client_no_key = LLMClient(groq_api_key="")
    assert not client_no_key.is_groq_active
    assert client_no_key.primary_model == "algorithmic-fallback"

    # Active with valid Groq key (default model: openai/gpt-oss-120b)
    client_groq = LLMClient(
        groq_api_key="gsk_test123",
        groq_model="openai/gpt-oss-120b"
    )
    assert client_groq.is_groq_active
    assert client_groq.primary_model == "groq:openai/gpt-oss-120b"
    assert LLMClient is LLMClient


@pytest.mark.asyncio
async def test_generate_json_groq_success():
    client = LLMClient(
        groq_api_key="gsk_valid_key",
        groq_model="openai/gpt-oss-120b"
    )

    expected = {"action": "SHORT", "confidence": 0.88, "stop_loss": 80000.0}
    with patch.object(client, "_call_groq", new=AsyncMock(return_value=expected)) as mock_groq:
        result = await client.generate_json("Analyze market", "System prompt")
        assert result == expected
        mock_groq.assert_awaited_once_with("openai/gpt-oss-120b", "Analyze market", "System prompt")


@pytest.mark.asyncio
async def test_generate_json_tier_1b_fallback_success():
    client = LLMClient(
        groq_api_key="gsk_valid_key",
        groq_model="openai/gpt-oss-120b",
        groq_fast_model="openai/gpt-oss-20b"
    )

    fast_expected = {"action": "LONG", "confidence": 0.82}

    # First call (120b) returns None (e.g. 404), second call (20b) returns expected JSON
    mock_groq = AsyncMock(side_effect=[None, fast_expected])
    with patch.object(client, "_call_groq", new=mock_groq):
        result = await client.generate_json("Analyze market", "System prompt")
        assert result == fast_expected
        assert mock_groq.await_count == 2


@pytest.mark.asyncio
async def test_generate_json_returns_none_for_algorithmic_fallback():
    client = LLMClient(
        groq_api_key="gsk_valid_key",
        groq_model="openai/gpt-oss-120b",
        groq_fast_model="openai/gpt-oss-20b"
    )

    # Both Tier 1A and Tier 1B fail -> returns None immediately for deterministic algorithmic fallback
    with patch.object(client, "_call_groq", new=AsyncMock(return_value=None)) as mock_groq:
        result = await client.generate_json("Analyze market", "System prompt")
        assert result is None
        assert mock_groq.await_count == 2


@pytest.mark.asyncio
async def test_check_health_auto_negotiates_deprecated_model():
    client = LLMClient(
        groq_api_key="gsk_valid_key",
        groq_model="llama-3.3-70b-versatile",
        groq_fast_model="openai/gpt-oss-20b"
    )

    mock_resp = MagicMock()
    mock_resp.status = 200
    mock_resp.json = AsyncMock(return_value={
        "data": [
            {"id": "openai/gpt-oss-120b"},
            {"id": "openai/gpt-oss-20b"}
        ]
    })

    mock_cm = MagicMock()
    mock_cm.__aenter__ = AsyncMock(return_value=mock_resp)
    mock_cm.__aexit__ = AsyncMock(return_value=None)

    mock_session = MagicMock()
    mock_session.get.return_value = mock_cm

    with patch.object(client, "_get_session", new=AsyncMock(return_value=mock_session)):
        is_healthy = await client.check_health()
        assert is_healthy is True
        # auto-negotiated from deprecated llama-3.3-70b-versatile to available fast fallback
        assert client.active_groq_model == "openai/gpt-oss-20b"
        assert client.primary_model == "groq:openai/gpt-oss-20b"


@pytest.mark.asyncio
async def test_call_groq_http_400_self_healing():
    client = LLMClient(
        groq_api_key="gsk_valid_key",
        groq_model="openai/gpt-oss-120b"
    )

    # First call returns 400 json_validate_failed, second call (retry) returns 200 with JSON content
    mock_resp_400 = MagicMock()
    mock_resp_400.status = 400
    mock_resp_400.text = AsyncMock(return_value='{"error":{"message":"Failed to validate JSON","code":"json_validate_failed"}}')

    mock_resp_200 = MagicMock()
    mock_resp_200.status = 200
    mock_resp_200.json = AsyncMock(return_value={
        "choices": [{"message": {"content": '{"decision": "VETO", "reason": "Self-healed"}'}}]
    })

    mock_cm_400 = MagicMock()
    mock_cm_400.__aenter__ = AsyncMock(return_value=mock_resp_400)
    mock_cm_400.__aexit__ = AsyncMock(return_value=None)

    mock_cm_200 = MagicMock()
    mock_cm_200.__aenter__ = AsyncMock(return_value=mock_resp_200)
    mock_cm_200.__aexit__ = AsyncMock(return_value=None)

    mock_session = MagicMock()
    mock_session.post.side_effect = [mock_cm_400, mock_cm_200]

    with patch.object(client, "_get_session", new=AsyncMock(return_value=mock_session)):
        result = await client._call_groq("openai/gpt-oss-120b", "Test prompt", "System prompt")
        assert result is not None
        assert result["decision"] == "VETO"
        assert result["reason"] == "Self-healed"
        assert mock_session.post.call_count == 2
