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
