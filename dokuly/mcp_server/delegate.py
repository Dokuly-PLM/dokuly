"""
Run an existing Dokuly DRF view as the MCP token's user.

Used for operations with business logic that must not be duplicated (part
numbering, revision numbering, BOM cloning, notifications, traceability).
The MCP policy checks must pass before a view is called: the views themselves
do not all check project membership or release state.
"""

from rest_framework.test import APIRequestFactory, force_authenticate

from .policy import ToolError

_factory = APIRequestFactory()


def call_view(ctx, view, method, path, data=None, **view_kwargs):
    build = getattr(_factory, method.lower())
    request = build(
        path,
        data or {},
        format="json",
        HTTP_HOST=ctx.http_request.get_host(),
        secure=ctx.http_request.is_secure(),
    )
    # Multi-tenant deployments resolve the tenant in middleware; carry it over.
    if hasattr(ctx.http_request, "tenant"):
        request.tenant = ctx.http_request.tenant
    force_authenticate(request, user=ctx.user)

    response = view(request, **view_kwargs)
    if response.status_code >= 400:
        detail = getattr(response, "data", None) or response.reason_phrase
        raise ToolError(f"Dokuly rejected the request ({response.status_code}): {detail}")
    return response.data
