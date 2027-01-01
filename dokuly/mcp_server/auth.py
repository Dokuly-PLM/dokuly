from datetime import timedelta

from django.utils import timezone

from profiles.models import Profile

from .models import TOKEN_PREFIX, McpAccessToken

BEARER_PREFIX = "Bearer "
LAST_USED_RESOLUTION = timedelta(minutes=1)


def authenticate_mcp_request(request):
    """
    Resolve the MCP access token in the Authorization header.

    Returns (token, profile) for a valid, unexpired, unrevoked token that belongs
    to an active user with an active profile. Returns None otherwise.
    """
    header = request.META.get("HTTP_AUTHORIZATION", "")
    if not header.startswith(BEARER_PREFIX):
        return None

    raw_token = header[len(BEARER_PREFIX):].strip()
    if not raw_token.startswith(TOKEN_PREFIX):
        return None

    token = (
        McpAccessToken.objects.select_related("user")
        .filter(token_hash=McpAccessToken.hash_token(raw_token))
        .first()
    )
    if token is None or not token.is_active:
        return None

    user = token.user
    if user is None or not user.is_active:
        return None

    profile = Profile.objects.filter(user=user).first()
    if profile is None or profile.is_active is False:
        return None

    now = timezone.now()
    if token.last_used_at is None or now - token.last_used_at > LAST_USED_RESOLUTION:
        McpAccessToken.objects.filter(pk=token.pk).update(last_used_at=now)

    return token, profile
