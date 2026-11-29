"""OpenAI-compatible pass-through routing for explicitly selected GLM providers."""
from __future__ import annotations

import json
from typing import Any

import httpx
from fastapi import Request
from fastapi.responses import JSONResponse, StreamingResponse

from .upstream import openai_error

TIMEOUT = httpx.Timeout(connect=10.0, read=600.0, write=30.0, pool=10.0)

def error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content=openai_error(status, code, message))

async def route_openai_chat(request: Request, state: Any, provider_id: str,
                            model_id: str, body: dict) -> JSONResponse | StreamingResponse:
    manager = getattr(state, "credits", None)
    if manager is None:
        return error(503, "provider_registry_unavailable", "GLM provider registry is unavailable")
    try:
        provider = next(p for p in manager.list()["providers"] if p["id"] == provider_id)
    except StopIteration:
        return error(404, "unknown_provider", "Unknown GLM provider")
    if not provider["enabled"]:
        return error(403, "provider_disabled", "This GLM provider is disabled in the gateway")
    configured_model = provider.get("model_id") or ""
    if not configured_model:
        return error(400, "provider_model_unconfigured",
                     "Set the exact GLM model ID in Free GLM Credits before routing")
    if not model_id:
        model_id = configured_model
    if model_id != configured_model:
        return error(400, "provider_model_mismatch",
                     "Use the configured model ID shown in Free GLM Credits")
    keys = manager.credentials(provider_id)
    if not keys:
        return error(401, "provider_api_key_missing", "No API key is configured for this provider")

    payload = dict(body)
    payload["model"] = model_id
    url = provider["base_url"].rstrip("/") + "/chat/completions"
    last_status = 502
    last_body = "provider request failed"
    for index, token in enumerate(keys):
        client = httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False)
        handed_off = False
        try:
            if payload.get("stream"):
                upstream_request = client.build_request(
                    "POST", url,
                    headers={"Authorization": "Bearer " + token,
                             "Content-Type": "application/json",
                             "Accept": "text/event-stream"},
                    json=payload,
                )
                response = await client.send(upstream_request, stream=True)
                if response.status_code >= 400:
                    last_status, last_body = response.status_code, (await response.aread()).decode("utf-8", "replace")[:800]
                    await response.aclose()
                    await client.aclose()
                    if response.status_code in (401, 500, 502, 503, 504) and index + 1 < len(keys):
                        continue
                    return error(response.status_code if response.status_code in (400,401,402,403,404,408,413,422,429) else 502,
                                 "provider_error", last_body)
                async def stream():
                    try:
                        async for chunk in response.aiter_raw():
                            yield chunk
                    finally:
                        await response.aclose()
                        await client.aclose()
                handed_off = True
                return StreamingResponse(stream(), status_code=response.status_code,
                                         media_type=response.headers.get("content-type", "text/event-stream"),
                                         headers={"cache-control": "no-cache", "x-accel-buffering": "no"})
            response = await client.post(url, headers={
                "Authorization": "Bearer " + token,
                "Content-Type": "application/json",
                "Accept": "application/json",
            }, json=payload)
            last_status, last_body = response.status_code, response.text[:800]
            if response.status_code == 200:
                try:
                    data = response.json()
                except ValueError:
                    return error(502, "provider_invalid_response", "Provider returned invalid JSON")
                if isinstance(data, dict):
                    data["model"] = provider_id + "::" + model_id
                return JSONResponse(data, status_code=200)
            if response.status_code in (401, 500, 502, 503, 504) and index + 1 < len(keys):
                continue
            return error(response.status_code if response.status_code in (400,401,402,403,404,408,413,422,429) else 502,
                         "provider_error", last_body)
        except httpx.HTTPError as exc:
            last_body = type(exc).__name__
            if index + 1 >= len(keys):
                return error(502, "provider_transport_error", last_body)
        finally:
            if not handed_off:
                await client.aclose()
    return error(502, "provider_unavailable", last_body)
