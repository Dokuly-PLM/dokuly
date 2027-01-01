import json
from urllib.parse import urlparse

from django.http import HttpResponse, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from rest_framework import status
from rest_framework.decorators import api_view, permission_classes, renderer_classes
from rest_framework.permissions import IsAuthenticated
from rest_framework.renderers import JSONRenderer
from rest_framework.response import Response

from profiles.models import Profile

from .auth import authenticate_mcp_request
from .models import MAX_TOKEN_LIFETIME_DAYS, McpAccessToken
from .policy import McpContext
from .protocol import handle_body

MAX_ACTIVE_TOKENS_PER_USER = 20
DEFAULT_TOKEN_LIFETIME_DAYS = 90


def _unauthorized():
    response = JsonResponse(
        {"error": "A valid Dokuly MCP access token is required (Authorization: Bearer dkmcp_...)."},
        status=401,
    )
    response["WWW-Authenticate"] = 'Bearer realm="dokuly-mcp", error="invalid_token"'
    return response


def _origin_allowed(request):
    """
    Reject browser requests from other sites (DNS rebinding / CSRF protection,
    required by the MCP spec). Non-browser clients send no Origin header.
    """
    origin = request.META.get("HTTP_ORIGIN")
    if not origin:
        return True
    return urlparse(origin).netloc == request.get_host()


@csrf_exempt
def mcp_endpoint(request):
    """
    The MCP endpoint (Streamable HTTP transport, stateless, JSON responses).

    This is a plain Django view, not a DRF view, so only MCP access tokens are
    accepted here, and MCP access tokens are accepted nowhere else.
    """
    if not _origin_allowed(request):
        return JsonResponse({"error": "Origin not allowed."}, status=403)

    if request.method != "POST":
        # No server-initiated SSE stream is offered.
        response = HttpResponse(status=405)
        response["Allow"] = "POST"
        return response

    auth = authenticate_mcp_request(request)
    if auth is None:
        return _unauthorized()
    token, profile = auth

    ctx = McpContext(token, profile, request)
    status_code, payload = handle_body(ctx, request.body)
    if payload is None:
        return HttpResponse(status=status_code)
    return HttpResponse(
        json.dumps(payload, default=str, ensure_ascii=False),
        status=status_code,
        content_type="application/json",
    )


# ------------------------------------------------------------ token management
# Regular (Knox) authenticated endpoints, used by the profile page. Users can
# only see and manage their own tokens.


def _token_dict(token):
    return {
        "id": token.id,
        "name": token.name,
        "token_hint": token.token_hint,
        "scope": token.scope,
        "created_at": token.created_at,
        "expires_at": token.expires_at,
        "last_used_at": token.last_used_at,
        "revoked_at": token.revoked_at,
        "is_active": token.is_active,
    }


@api_view(["GET", "POST"])
@renderer_classes([JSONRenderer])
@permission_classes([IsAuthenticated])
def mcp_tokens(request):
    user = request.user
    if request.method == "GET":
        tokens = McpAccessToken.objects.filter(user=user)
        return Response([_token_dict(t) for t in tokens], status=status.HTTP_200_OK)

    profile = Profile.objects.filter(user=user).first()
    if profile is None:
        return Response("User profile not found", status=status.HTTP_404_NOT_FOUND)

    name = (request.data.get("name") or "").strip()
    if not name:
        return Response("A name is required.", status=status.HTTP_400_BAD_REQUEST)
    if len(name) > 100:
        return Response("The name must be at most 100 characters.", status=status.HTTP_400_BAD_REQUEST)

    scope = request.data.get("scope", McpAccessToken.SCOPE_READ)
    if scope not in (McpAccessToken.SCOPE_READ, McpAccessToken.SCOPE_READ_WRITE):
        return Response("Invalid scope.", status=status.HTTP_400_BAD_REQUEST)
    if scope == McpAccessToken.SCOPE_READ_WRITE and profile.role == "Viewer":
        return Response(
            "Viewer accounts can only create read-only tokens.", status=status.HTTP_403_FORBIDDEN
        )

    try:
        expires_in_days = int(request.data.get("expires_in_days", DEFAULT_TOKEN_LIFETIME_DAYS))
    except (TypeError, ValueError):
        return Response("expires_in_days must be a number.", status=status.HTTP_400_BAD_REQUEST)
    if not 1 <= expires_in_days <= MAX_TOKEN_LIFETIME_DAYS:
        return Response(
            f"expires_in_days must be between 1 and {MAX_TOKEN_LIFETIME_DAYS}.",
            status=status.HTTP_400_BAD_REQUEST,
        )

    active = McpAccessToken.objects.filter(
        user=user, revoked_at__isnull=True, expires_at__gt=timezone.now()
    ).count()
    if active >= MAX_ACTIVE_TOKENS_PER_USER:
        return Response(
            f"You already have {MAX_ACTIVE_TOKENS_PER_USER} active tokens. Revoke one first.",
            status=status.HTTP_400_BAD_REQUEST,
        )

    token, raw_token = McpAccessToken.issue(user, name, scope, expires_in_days)
    data = _token_dict(token)
    data["token"] = raw_token  # Shown once; only the hash is stored.
    return Response(data, status=status.HTTP_201_CREATED)


@api_view(["PUT"])
@renderer_classes([JSONRenderer])
@permission_classes([IsAuthenticated])
def revoke_mcp_token(request, token_id):
    token = McpAccessToken.objects.filter(id=token_id, user=request.user).first()
    if token is None:
        return Response("Token not found", status=status.HTTP_404_NOT_FOUND)
    if token.revoked_at is None:
        token.revoked_at = timezone.now()
        token.save(update_fields=["revoked_at"])
    return Response(_token_dict(token), status=status.HTTP_200_OK)
