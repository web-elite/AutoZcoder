"""Manage opt-in GLM-compatible inference providers and their free-credit offers.

This module deliberately does not automate account creation or promotional claims.
Claim workflows stay provider-approved/manual unless an official public claim API
is documented. API credentials are stored locally with restrictive file mode.
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

log = logging.getLogger("zcode_gateway.credits")

PROVIDERS: dict[str, dict[str, Any]] = {
    "zai": {
        "name": "Z.AI", "base_url": "https://api.z.ai/api/paas/v4",
        "signup_url": "https://z.ai/", "docs_url": "https://docs.z.ai/",
        "model_id": "glm-4.7-flash",
        "offer": "Ongoing free API model tier; AutoClaw promotional credits are separate.",
        "offer_status": "ongoing", "claim_mode": "manual",
        "limits": "No fixed public RPM/TPM figures; free model availability can change.",
        "eligibility": "Z.AI account and API key.", "commercial_use": "Allowed (verify current terms).", "checked_at": "2026-11-26",
        "claim_url": "https://autoclaw.z.ai/en/?channel=AutoClaw5",
        "notes": "AutoClaw daily rewards are not assumed to be API credits.",
    },
    "modelscope": {
        "name": "ModelScope", "base_url": "https://api-inference.modelscope.cn/v1",
        "signup_url": "https://modelscope.cn/", "docs_url": "https://modelscope.cn/docs",
        "model_id": "ZhipuAI/GLM-5.2",
        "offer": "Daily Magicube allowance; API access and identity/account linking requirements apply.",
        "offer_status": "ongoing", "claim_mode": "manual",
        "limits": "About 200 daily Magicubes; linking Alibaba Cloud may add about 50. Per-call cost varies by model.",
        "eligibility": "Email verification, Alibaba Cloud linking and identity verification may be required.", "commercial_use": "Not allowed per current offer listing.", "checked_at": "2026-11-27",
        "claim_url": "https://modelscope.cn/my/myaccesstoken",
        "notes": "Daily login/linking rewards are claimed in the ModelScope account.",
    },
    "nvidia": {
        "name": "NVIDIA NIM", "base_url": "https://integrate.api.nvidia.com/v1",
        "signup_url": "https://build.nvidia.com/", "docs_url": "https://build.nvidia.com/z-ai/glm-5-3-flash",
        "model_id": "z-ai/glm-5.3-flash",
        "offer": "GLM-5.3-Flash has a free endpoint; trial terms and limits apply.",
        "offer_status": "trial", "claim_mode": "manual",
        "limits": "Trial quotas are not published as fixed RPM/TPM.",
        "eligibility": "NVIDIA account; trial terms and geography apply.", "commercial_use": "Not allowed under the listed trial terms.", "checked_at": "2026-11-26",
        "claim_url": "https://build.nvidia.com/z-ai/glm-5-3-flash",
        "notes": "The provider may change trial eligibility, quotas or geography.",
    },
    "baseten": {
        "name": "Baseten", "auth_scheme": "Api-Key", "base_url": "https://inference.baseten.co/v1",
        "signup_url": "https://www.baseten.co/", "docs_url": "https://docs.baseten.co/",
        "model_id": "zai-org/GLM-5.3",
        "offer": "One-time trial credit reported; verify current account eligibility.",
        "offer_status": "trial", "claim_mode": "manual",
        "limits": "15 RPM / 100k TPM unverified; 120 RPM / 500k TPM verified (model API combined limits).",
        "eligibility": "Account trial credit; model access and verification may change limits.", "commercial_use": "Not stated.", "checked_at": "2026-11-25",
        "claim_url": "https://www.baseten.co/",
        "notes": "Model availability and trial credit depend on the account and deployment.",
    },
    "wandb": {
        "name": "W&B Inference", "base_url": "https://api.inference.wandb.ai/v1",
        "signup_url": "https://wandb.ai/site/", "docs_url": "https://docs.wandb.ai/",
        "model_id": "zai-org/GLM-5.2",
        "offer": "Trial/free-tier spending limits reported; confirm current terms.",
        "offer_status": "trial", "claim_mode": "manual",
        "limits": "Per-project/user concurrency limits; $100/month default spending cap reported for Free tier.",
        "eligibility": "W&B account and project; trial credit terms vary.", "commercial_use": "Not stated.", "checked_at": "2026-11-26",
        "claim_url": "https://wandb.ai/site/",
        "notes": "Project/user concurrency and spending caps may apply.",
    },
    "fireworks": {
        "name": "Fireworks AI", "base_url": "https://api.fireworks.ai/inference/v1",
        "signup_url": "https://fireworks.ai/", "docs_url": "https://docs.fireworks.ai/",
        "model_id": "accounts/fireworks/models/glm-5p3",
        "offer": "One-time trial credit; GLM-5.3 and GLM-5.3-Flash listed in the free trial sample (verify account balance/eligibility).",
        "offer_status": "trial", "claim_mode": "manual",
        "limits": "10 requests/minute reported without payment method or active credits.",
        "eligibility": "Starter trial credit; no payment method reported as required.", "commercial_use": "Not stated.", "checked_at": "2026-11-26",
        "claim_url": "https://fireworks.ai/",
        "notes": "Set the exact current GLM model ID from the provider's model catalog.",
    },
    "regolo": {
        "name": "Regolo.ai", "base_url": "https://api.regolo.ai/v1",
        "signup_url": "https://dashboard.regolo.ai/", "docs_url": "https://docs.regolo.ai/",
        "model_id": "glm5.2",
        "offer": "One-time trial credit reported; GLM 5.2 is listed with a 1M-token/day trial allowance.",
        "offer_status": "trial", "claim_mode": "manual",
        "limits": "1M tokens/day during the trial; fair-use throttling applies.",
        "eligibility": "New account trial; payment card not reported as required.", "commercial_use": "Not stated.", "checked_at": "2026-11-27",
        "claim_url": "https://dashboard.regolo.ai/",
        "notes": "Trial allowance and throttling are account-specific; check the current dashboard.",
    },
    "sarvam": {
        "name": "Sarvam AI", "base_url": "https://api.sarvam.ai/v2",
        "signup_url": "https://dashboard.sarvam.ai/", "docs_url": "https://docs.sarvam.ai/api/token-factory",
        "model_id": "glm5.3",
        "offer": "GLM-5.3 and GLM-5.3-Flash are available on Token Factory; signup-credit eligibility is not explicitly guaranteed.",
        "offer_status": "verify", "claim_mode": "manual",
        "limits": "Published pay-as-you-go GLM limits around 50 requests/minute; trial credit is not guaranteed.",
        "eligibility": "Sarvam account and API key; confirm trial credit in dashboard.", "commercial_use": "Allowed (verify current terms).", "checked_at": "2026-11-26",
        "claim_url": "https://dashboard.sarvam.ai/",
        "notes": "Shared credits across Sarvam APIs; check pricing and balance before use.",
    },
    "openrouter": {
        "name": "OpenRouter", "base_url": "https://openrouter.ai/api/v1",
        "signup_url": "https://openrouter.ai/", "docs_url": "https://openrouter.ai/docs",
        "model_id": "",
        "offer": "Aggregator; no recurring free GLM allowance is assumed. Configure only when a free GLM route is listed.",
        "offer_status": "verify", "claim_mode": "manual",
        "limits": "Free GLM model availability is not currently assumed.",
        "eligibility": "Only use if the current catalog marks the selected GLM route free.", "commercial_use": "Depends on the upstream model terms.", "checked_at": "2026-11-29",
        "claim_url": "https://openrouter.ai/models",
        "notes": "Free model IDs change; check the current model catalog before enabling.",
    },
}

class CreditProviderManager:
    """Small persistent registry. Secret values are never returned by list()."""

    def __init__(self, path: str | os.PathLike):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._data: dict[str, dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                self._data = {k: v for k, v in raw.items()
                              if k in PROVIDERS and isinstance(v, dict)}
        except FileNotFoundError:
            pass
        except Exception:
            log.warning("could not load free GLM provider settings", exc_info=True)

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=self.path.name + ".", dir=str(self.path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(self._data, fh, ensure_ascii=False, indent=2)
                fh.flush()
                os.fsync(fh.fileno())
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, self.path)
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass
        finally:
            try:
                if os.path.exists(tmp):
                    os.unlink(tmp)
            except OSError:
                pass

    def list(self) -> dict:
        with self._lock:
            rows = []
            for pid, meta in PROVIDERS.items():
                saved = self._data.get(pid, {})
                keys = saved.get("api_keys", [])
                rows.append({
                    **meta, "id": pid,
                    "enabled": bool(saved.get("enabled", False)),
                    "model_id": saved.get("model_id", meta["model_id"]),
                    "has_keys": bool(keys),
                    "key_count": len(keys),
                    "last_checked_at": saved.get("last_checked_at", 0),
                    "last_check": saved.get("last_check", "not_checked"),
                    "last_error": saved.get("last_error", ""),
                })
            return {"providers": rows, "updated_at": time.time()}

    def update(self, provider_id: str, body: dict) -> dict:
        if provider_id not in PROVIDERS:
            raise KeyError("unknown provider")
        if not isinstance(body, dict):
            raise ValueError("invalid provider settings")
        with self._lock:
            saved = dict(self._data.get(provider_id, {}))
            if "enabled" in body:
                if not isinstance(body["enabled"], bool):
                    raise ValueError("enabled must be boolean")
                saved["enabled"] = body["enabled"]
            if "model_id" in body:
                model = str(body["model_id"] or "").strip()
                if len(model) > 160 or any(ord(c) < 32 for c in model):
                    raise ValueError("invalid model id")
                saved["model_id"] = model
            if body.get("clear_keys") is True:
                saved["api_keys"] = []
            elif "api_keys" in body:
                keys = body["api_keys"]
                if not isinstance(keys, list) or len(keys) > 20:
                    raise ValueError("api_keys must be a list of at most 20 keys")
                clean = []
                for key in keys:
                    key = str(key or "").strip()
                    if key and (len(key) > 2048 or any(ord(c) < 32 for c in key)):
                        raise ValueError("invalid API key")
                    if key and key not in clean:
                        clean.append(key)
                saved["api_keys"] = clean
            self._data[provider_id] = saved
            self._save()
            return self.list()["providers"][list(PROVIDERS).index(provider_id)]

    def credentials(self, provider_id: str) -> list[str]:
        with self._lock:
            return list(self._data.get(provider_id, {}).get("api_keys", []))

    def set_check(self, provider_id: str, status: str, error: str = "") -> None:
        with self._lock:
            saved = dict(self._data.get(provider_id, {}))
            saved.update(last_check=status, last_error=error[:300], last_checked_at=time.time())
            self._data[provider_id] = saved
            self._save()
