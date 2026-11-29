from zcode_gateway.credits import CreditProviderManager, PROVIDERS


def test_provider_catalog_has_expected_glm_sources():
    assert {"zai", "modelscope", "nvidia", "baseten", "wandb",
            "fireworks", "regolo", "sarvam", "openrouter"} <= set(PROVIDERS)
    assert PROVIDERS["nvidia"]["model_id"] == "z-ai/glm-5.3-flash"


def test_provider_settings_mask_secrets_and_persist(tmp_path):
    path = tmp_path / "credits.json"
    manager = CreditProviderManager(path)
    saved = manager.update("nvidia", {
        "enabled": True, "model_id": "z-ai/glm-5.3-flash",
        "api_keys": ["nvapi-example-secret", "nvapi-example-secret", "second-key"],
    })
    assert saved["enabled"] is True
    assert saved["has_keys"] is True
    assert saved["key_count"] == 2
    assert "api_keys" not in saved
    assert "nvapi-example-secret" not in str(manager.list())
    assert manager.credentials("nvidia") == ["nvapi-example-secret", "second-key"]
    again = CreditProviderManager(path)
    assert again.credentials("nvidia") == ["nvapi-example-secret", "second-key"]


def test_provider_toggle_and_clear_keys(tmp_path):
    manager = CreditProviderManager(tmp_path / "credits.json")
    manager.update("zai", {"enabled": True, "api_keys": ["secret"]})
    manager.update("zai", {"enabled": False})
    assert manager.list()["providers"][0]["enabled"] is False
    manager.update("zai", {"clear_keys": True})
    assert manager.credentials("zai") == []


def test_provider_rejects_bad_settings(tmp_path):
    manager = CreditProviderManager(tmp_path / "credits.json")
    try:
        manager.update("zai", {"enabled": "yes"})
    except ValueError:
        pass
    else:
        raise AssertionError("non-boolean enabled value accepted")


def test_external_routing_requires_enabled_provider_and_key(tmp_path):
    from types import SimpleNamespace
    import asyncio
    from zcode_gateway.provider_inference import route_openai_chat

    manager = CreditProviderManager(tmp_path / "credits.json")
    state = SimpleNamespace(credits=manager)
    disabled = asyncio.run(route_openai_chat(
        None, state, "nvidia", "z-ai/glm-5.3-flash",
        {"messages": [{"role": "user", "content": "hi"}]},
    ))
    assert disabled.status_code == 403

    manager.update("nvidia", {"enabled": True})
    missing_key = asyncio.run(route_openai_chat(
        None, state, "nvidia", "z-ai/glm-5.3-flash",
        {"messages": [{"role": "user", "content": "hi"}]},
    ))
    assert missing_key.status_code == 401


def test_external_routing_requires_exact_configured_model(tmp_path):
    from types import SimpleNamespace
    import asyncio
    from zcode_gateway.provider_inference import route_openai_chat

    manager = CreditProviderManager(tmp_path / "credits.json")
    manager.update("nvidia", {"enabled": True, "api_keys": ["test-key"]})
    state = SimpleNamespace(credits=manager)
    wrong_model = asyncio.run(route_openai_chat(
        None, state, "nvidia", "z-ai/another-model",
        {"messages": [{"role": "user", "content": "hi"}]},
    ))
    assert wrong_model.status_code == 400


def test_external_provider_route_uses_provider_auth_scheme(tmp_path, monkeypatch):
    from types import SimpleNamespace
    import asyncio
    import json
    from zcode_gateway.provider_inference import route_openai_chat

    class FakeResponse:
        status_code = 200
        text = '{"id":"chatcmpl-test","choices":[{"message":{"role":"assistant","content":"ok"}}]}'
        def json(self):
            return json_module.loads(self.text)

    class FakeClient:
        def __init__(self, **kwargs):
            pass
        async def post(self, url, headers, json):
            assert url == "https://inference.baseten.co/v1/chat/completions"
            assert headers["Authorization"] == "Api-Key test-key"
            assert json["model"] == "zai-org/GLM-5.3"
            return FakeResponse()
        async def aclose(self):
            pass

    json_module = json
    monkeypatch.setattr("zcode_gateway.provider_inference.httpx.AsyncClient", FakeClient)
    manager = CreditProviderManager(tmp_path / "credits.json")
    manager.update("baseten", {"enabled": True, "api_keys": ["test-key"]})
    state = SimpleNamespace(credits=manager)
    result = asyncio.run(route_openai_chat(
        None, state, "baseten", "zai-org/GLM-5.3",
        {"messages": [{"role": "user", "content": "hi"}]},
    ))
    assert result.status_code == 200
    assert json.loads(result.body)["model"] == "baseten::zai-org/GLM-5.3"
