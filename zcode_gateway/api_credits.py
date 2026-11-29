"""Admin API for the free GLM provider registry."""
from __future__ import annotations

import httpx
from fastapi import APIRouter, Body, Depends, HTTPException, Request

from .deps import admin_key, get_state

router = APIRouter(tags=["free-glm-credits"])

@router.get("/admin/credits/providers")
async def list_credit_providers(request: Request, key: str = Depends(admin_key)) -> dict:
    manager = getattr(get_state(request), "credits", None)
    if manager is None:
        raise HTTPException(503, "credit provider manager unavailable")
    return manager.list()

@router.put("/admin/credits/providers/{provider_id}")
async def update_credit_provider(request: Request, provider_id: str,
                                 body: dict = Body(...),
                                 key: str = Depends(admin_key)) -> dict:
    manager = getattr(get_state(request), "credits", None)
    if manager is None:
        raise HTTPException(503, "credit provider manager unavailable")
    try:
        return {"provider": manager.update(provider_id, body)}
    except KeyError:
        raise HTTPException(404, "unknown provider") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None

@router.post("/admin/credits/providers/{provider_id}/test")
async def test_credit_provider(request: Request, provider_id: str,
                               key: str = Depends(admin_key)) -> dict:
    manager = getattr(get_state(request), "credits", None)
    if manager is None:
        raise HTTPException(503, "credit provider manager unavailable")
    from .credits import PROVIDERS
    meta = PROVIDERS.get(provider_id)
    if not meta:
        raise HTTPException(404, "unknown provider")
    keys = manager.credentials(provider_id)
    if not keys:
        raise HTTPException(400, "save an API key first")
    base = meta["base_url"].rstrip("/")
    errors = []
    async with httpx.AsyncClient(timeout=httpx.Timeout(12.0, connect=5.0),
                                 follow_redirects=False) as client:
        for index, token in enumerate(keys):
            try:
                response = await client.get(base + "/models",
                    headers={"Authorization": meta.get("auth_scheme", "Bearer") + " " + token,
                             "Accept": "application/json"})
                if response.status_code == 200:
                    manager.set_check(provider_id, "ok")
                    return {"ok": True, "status_code": 200,
                            "checked_keys": index + 1,
                            "message": "Provider API key accepted; model-list endpoint reachable."}
                errors.append(f"key {index + 1}: HTTP {response.status_code}")
                if response.status_code not in (401, 403):
                    break
            except httpx.HTTPError as exc:
                errors.append(f"key {index + 1}: {type(exc).__name__}")
    error = "; ".join(errors) or "provider check failed"
    manager.set_check(provider_id, "error", error)
    return {"ok": False, "error": error}
