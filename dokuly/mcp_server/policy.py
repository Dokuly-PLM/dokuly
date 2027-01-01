"""
Access policy for MCP tools.

Every MCP tool goes through McpContext. It applies the same rules as the web UI
for the token's user, plus MCP-specific limits:

- The user's role and allowed apps apply (Viewers are read-only).
- Only items in projects the user is a member of (or in no project) are visible.
- Released items are immutable.
- Writes need a read_write token.
- There are no admin tools, and no tool can release or approve an item.
"""

from dataclasses import dataclass

from django.db.models import Q

from assemblies.models import Assembly
from documents.models import Document
from parts.models import Part
from pcbas.models import Pcba
from projects.models import Project

from .models import McpAccessToken


class ToolError(Exception):
    """An error reported back to the AI client as a failed tool call."""


class AccessDenied(ToolError):
    pass


@dataclass(frozen=True)
class ItemType:
    key: str
    model: type
    app: str  # Name used in Profile.allowed_apps and traceability app_type
    label: str
    url_segment: str


ITEM_TYPES = {
    "part": ItemType("part", Part, "parts", "Part", "parts"),
    "pcba": ItemType("pcba", Pcba, "pcbas", "PCBA", "pcbas"),
    "assembly": ItemType("assembly", Assembly, "assemblies", "Assembly", "assemblies"),
    "document": ItemType("document", Document, "documents", "Document", "documents"),
}

RELEASED = "Released"


def get_item_type(key):
    item_type = ITEM_TYPES.get(key)
    if item_type is None:
        raise ToolError(
            f"Unknown item_type '{key}'. Use one of: {', '.join(ITEM_TYPES)}."
        )
    return item_type


class McpContext:
    def __init__(self, token, profile, http_request):
        self.token = token
        self.profile = profile
        self.user = token.user
        self.http_request = http_request

    # ---------------------------------------------------------------- roles

    @property
    def can_write(self):
        return (
            self.token.scope == McpAccessToken.SCOPE_READ_WRITE
            and self.profile.role != "Viewer"
        )

    def require_write(self):
        if self.profile.role == "Viewer":
            raise AccessDenied("Viewer accounts cannot modify content.")
        if self.token.scope != McpAccessToken.SCOPE_READ_WRITE:
            raise AccessDenied(
                "This MCP token is read-only. Create a read/write token in your Dokuly profile to make changes."
            )

    def require_app(self, app):
        if app not in (self.profile.allowed_apps or []):
            raise AccessDenied(f"Your account does not have access to the '{app}' app.")

    # ------------------------------------------------------------- projects

    def visible(self, queryset):
        """Limit a queryset of project-scoped objects to what the user may see."""
        return queryset.filter(
            Q(project__project_members=self.user) | Q(project__isnull=True)
        ).distinct()

    def member_projects(self):
        return Project.objects.filter(project_members=self.user).distinct()

    def require_project_member(self, project_id):
        project = self.member_projects().filter(id=project_id).first()
        if project is None:
            raise AccessDenied(
                f"Project {project_id} does not exist or you are not a member of it."
            )
        return project

    # ---------------------------------------------------------------- items

    def get_item(self, type_key, item_id, for_write=False):
        """
        Fetch an item the user can see. Raises ToolError when it does not exist
        or the user lacks access; the two cases look the same on purpose, so
        existence of items in other projects is not revealed.
        """
        item_type = get_item_type(type_key)
        self.require_app(item_type.app)
        if for_write:
            self.require_write()
        item = self.visible(item_type.model.objects.filter(id=item_id)).first()
        if item is None:
            raise ToolError(f"{item_type.label} {item_id} not found.")
        return item_type, item

    def require_editable(self, item_type, item):
        if item.release_state == RELEASED:
            raise AccessDenied(
                f"{item_type.label} {item.id} is released and cannot be changed. "
                "Create a new revision to make changes."
            )
        if getattr(item, "is_archived", False):
            raise AccessDenied(f"{item_type.label} {item.id} is archived and cannot be changed.")

    def get_editable_item(self, type_key, item_id):
        item_type, item = self.get_item(type_key, item_id, for_write=True)
        self.require_editable(item_type, item)
        return item_type, item
