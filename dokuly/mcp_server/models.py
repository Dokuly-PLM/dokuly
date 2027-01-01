import hashlib
import secrets
from datetime import timedelta

from django.contrib.auth.models import User
from django.db import models
from django.utils import timezone

# Every MCP token starts with this prefix so it is recognisable in logs and
# secret scanners, and so it can never be mistaken for a Knox token.
TOKEN_PREFIX = "dkmcp_"

MAX_TOKEN_LIFETIME_DAYS = 365


class McpAccessToken(models.Model):
    """
    A personal access token that lets an AI client (via MCP) act as one user.

    The token is only accepted by the MCP endpoint, never by the regular REST API,
    so it cannot be used to reach admin or other non-MCP endpoints.
    """

    SCOPE_READ = "read"
    SCOPE_READ_WRITE = "read_write"
    SCOPE_CHOICES = [
        (SCOPE_READ, "Read only"),
        (SCOPE_READ_WRITE, "Read and write"),
    ]

    user = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name="mcp_tokens",
        help_text="The user the MCP client acts as. Every access check runs as this user.",
    )
    name = models.CharField(
        max_length=100,
        help_text="Label chosen by the user, e.g. the AI client the token is used in.",
    )
    token_hash = models.CharField(
        max_length=64,
        unique=True,
        help_text="SHA-256 hash of the token. The raw token is shown once at creation and never stored.",
    )
    token_hint = models.CharField(
        max_length=16,
        help_text="First characters of the token, shown so the user can tell tokens apart.",
    )
    scope = models.CharField(
        max_length=20,
        choices=SCOPE_CHOICES,
        default=SCOPE_READ,
        help_text="'read' allows only reading data; 'read_write' also allows creating and editing unreleased items.",
    )
    created_at = models.DateTimeField(
        auto_now_add=True,
        help_text="When the token was created.",
    )
    expires_at = models.DateTimeField(
        help_text="The token is rejected after this time.",
    )
    last_used_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Last time the token authenticated an MCP request (updated at most once a minute).",
    )
    revoked_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="When the user revoked the token. Revoked tokens are rejected.",
    )

    class Meta:
        ordering = ["-created_at"]

    @staticmethod
    def hash_token(raw_token):
        return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()

    @classmethod
    def issue(cls, user, name, scope, expires_in_days):
        """Create a token and return (token, raw_token). The raw token is not stored."""
        raw_token = TOKEN_PREFIX + secrets.token_urlsafe(32)
        token = cls.objects.create(
            user=user,
            name=name,
            scope=scope,
            token_hash=cls.hash_token(raw_token),
            token_hint=raw_token[: len(TOKEN_PREFIX) + 4],
            expires_at=timezone.now() + timedelta(days=expires_in_days),
        )
        return token, raw_token

    @property
    def is_active(self):
        return self.revoked_at is None and self.expires_at > timezone.now()

    def __str__(self):
        return f"{self.name} ({self.token_hint}…)"
