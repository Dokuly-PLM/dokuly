from django.urls import path

from . import views

urlpatterns = [
    # The MCP endpoint that AI clients connect to.
    path("mcp/", views.mcp_endpoint, name="mcp-endpoint"),
    # Token management for the logged-in user (profile page).
    path("api/mcp/tokens/", views.mcp_tokens),
    path("api/mcp/tokens/<int:token_id>/revoke/", views.revoke_mcp_token),
]
