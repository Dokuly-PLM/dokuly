"""
The MCP tools Dokuly exposes.

Deliberately absent: admin operations (users, roles, API keys, integrations,
rules, organization settings), releasing or approving items, archiving, and
deleting items. Those stay in the web app.
"""

from dataclasses import dataclass, field
from typing import Callable

from django.db.models import Q

from assemblies.models import Assembly
from assemblies.views import create_new_assembly
from assemblies.views import new_revision as assembly_new_revision
from assembly_bom.models import Assembly_bom, Bom_item
from documents.models import Document_Prefix, Protection_Level
from documents.views import auto_new_revision as document_new_revision
from documents.views import create_new_document
from parts.models import Part, PartType
from parts.views import create_new_part
from parts.views import new_revision as part_new_revision
from pcbas.models import Pcba
from pcbas.views import create_new_pcba
from pcbas.views import new_revision as pcba_new_revision
from traceability.utilities import log_bom_change, log_field_changes

from .delegate import call_view
from .policy import ITEM_TYPES, RELEASED, AccessDenied, ToolError, get_item_type
from .serialize import item_detail, item_summary, project_summary

MAX_LIMIT = 100

# Fields update_item may change. Anything that affects release, approval,
# numbering, project or ownership is left out on purpose.
EDITABLE_FIELDS = {
    "part": [
        "display_name",
        "description",
        "mpn",
        "manufacturer",
        "unit",
        "external_part_number",
        "datasheet",
        "revision_notes",
    ],
    "pcba": ["display_name", "description", "external_part_number", "revision_notes"],
    "assembly": ["display_name", "description", "external_part_number", "revision_notes"],
    "document": ["title", "description", "summary", "revision_notes"],
}

RELEASE_FIELDS = {
    "release_state",
    "released_date",
    "released_by",
    "is_approved_for_release",
    "quality_assurance",
}

SEARCH_FIELDS = {
    "part": ["display_name", "full_part_number", "mpn", "manufacturer", "description", "external_part_number"],
    "pcba": ["display_name", "full_part_number", "description", "external_part_number"],
    "assembly": ["display_name", "full_part_number", "description", "external_part_number"],
    "document": ["title", "full_doc_number", "description"],
}

BOM_TYPES = ["assembly", "pcba"]


@dataclass
class Tool:
    name: str
    title: str
    description: str
    input_schema: dict
    handler: Callable
    writes: bool = False
    destructive: bool = False
    annotations: dict = field(default_factory=dict)

    def to_mcp(self):
        return {
            "name": self.name,
            "title": self.title,
            "description": self.description,
            "inputSchema": self.input_schema,
            "annotations": {
                "title": self.title,
                "readOnlyHint": not self.writes,
                "destructiveHint": self.destructive,
                "openWorldHint": False,
            },
        }


TOOLS = {}


def tool(name, title, description, properties=None, required=(), writes=False, destructive=False):
    schema = {
        "type": "object",
        "properties": properties or {},
        "required": list(required),
        "additionalProperties": False,
    }

    def register(handler):
        TOOLS[name] = Tool(name, title, description, schema, handler, writes, destructive)
        return handler

    return register


# ------------------------------------------------------------------ arguments

_JSON_TYPES = {
    "string": str,
    "integer": int,
    "number": (int, float),
    "boolean": bool,
    "object": dict,
}


def validate_arguments(schema, args):
    if not isinstance(args, dict):
        raise ToolError("Tool arguments must be a JSON object.")
    properties = schema["properties"]
    unknown = set(args) - set(properties)
    if unknown:
        raise ToolError(f"Unknown argument(s): {', '.join(sorted(unknown))}.")
    for name in schema["required"]:
        if args.get(name) is None:
            raise ToolError(f"Missing required argument '{name}'.")
    for name, value in args.items():
        if value is None:
            continue
        spec = properties[name]
        expected = _JSON_TYPES[spec["type"]]
        # bool is a subclass of int in Python; do not accept it as a number.
        if isinstance(value, bool) and spec["type"] != "boolean":
            raise ToolError(f"Argument '{name}' must be of type {spec['type']}.")
        if not isinstance(value, expected):
            raise ToolError(f"Argument '{name}' must be of type {spec['type']}.")
        if "enum" in spec and value not in spec["enum"]:
            raise ToolError(f"Argument '{name}' must be one of: {', '.join(map(str, spec['enum']))}.")
        if "minimum" in spec and value < spec["minimum"]:
            raise ToolError(f"Argument '{name}' must be at least {spec['minimum']}.")
        if "maxLength" in spec and len(value) > spec["maxLength"]:
            raise ToolError(f"Argument '{name}' must be at most {spec['maxLength']} characters.")


def _check_length(model, field_name, value, label=None):
    max_length = model._meta.get_field(field_name).max_length
    if value is not None and max_length and len(value) > max_length:
        raise ToolError(f"'{label or field_name}' must be at most {max_length} characters.")


def _limit(args, default=25):
    return min(args.get("limit") or default, MAX_LIMIT)


ITEM_TYPE_ARG = {
    "type": "string",
    "enum": list(ITEM_TYPES),
    "description": "The kind of item: part, pcba, assembly or document.",
}
BOM_TYPE_ARG = {
    "type": "string",
    "enum": BOM_TYPES,
    "description": "The kind of item that owns the BOM: assembly or pcba.",
}
ID_ARG = {"type": "integer", "description": "The item's database id (not its part number)."}


# ------------------------------------------------------------------ read tools


@tool(
    "whoami",
    "Who am I",
    "Show which Dokuly user this connection acts as, the token's scope, and the rules that apply.",
)
def whoami(ctx, args):
    user = ctx.user
    return {
        "user": {
            "id": user.id,
            "username": user.username,
            "name": f"{ctx.profile.first_name or ''} {ctx.profile.last_name or ''}".strip(),
        },
        "role": ctx.profile.role,
        "allowed_apps": ctx.profile.allowed_apps,
        "token": {
            "name": ctx.token.name,
            "scope": ctx.token.scope,
            "expires_at": ctx.token.expires_at.isoformat(),
        },
        "can_write": ctx.can_write,
        "rules": [
            "Only items in projects you are a member of, or in no project, are visible.",
            "Released items cannot be changed. Create a new revision to change a released item.",
            "Items cannot be released, approved, archived or deleted through MCP; use the Dokuly web app.",
            "Admin settings are only available in the Dokuly admin dashboard.",
        ],
    }


@tool(
    "list_projects",
    "List projects",
    "List the projects you are a member of. Use the ids when creating items in a project.",
    {
        "query": {"type": "string", "description": "Filter by title or project number."},
        "include_archived": {"type": "boolean", "description": "Include archived projects. Default false."},
        "limit": {"type": "integer", "minimum": 1, "description": f"Max results (default 50, max {MAX_LIMIT})."},
    },
)
def list_projects(ctx, args):
    ctx.require_app("projects")
    projects = ctx.member_projects().select_related("customer")
    if not args.get("include_archived"):
        projects = projects.exclude(is_archived=True)
    query = (args.get("query") or "").strip()
    if query:
        condition = Q(title__icontains=query)
        if query.isdigit():
            condition |= Q(full_project_number=int(query))
        projects = projects.filter(condition)
    projects = projects.order_by("-full_project_number")[: _limit(args, 50)]
    return {"projects": [project_summary(p) for p in projects]}


@tool(
    "search_items",
    "Search items",
    "Search parts, PCBAs, assemblies or documents by name, number, MPN, manufacturer or description. "
    "Returns the latest revisions unless latest_only is false.",
    {
        "item_type": ITEM_TYPE_ARG,
        "query": {"type": "string", "description": "Text to search for. Omit to list items."},
        "project_id": {"type": "integer", "description": "Only items in this project."},
        "release_state": {"type": "string", "enum": ["Draft", "Review", "Released"], "description": "Only items in this state."},
        "latest_only": {"type": "boolean", "description": "Only the latest revision of each item. Default true."},
        "include_archived": {"type": "boolean", "description": "Include archived items. Default false."},
        "limit": {"type": "integer", "minimum": 1, "description": f"Max results (default 25, max {MAX_LIMIT})."},
        "offset": {"type": "integer", "minimum": 0, "description": "Skip this many results, for paging."},
    },
    required=["item_type"],
)
def search_items(ctx, args):
    item_type = get_item_type(args["item_type"])
    ctx.require_app(item_type.app)

    items = ctx.visible(item_type.model.objects.all())
    if args.get("latest_only", True):
        items = items.filter(is_latest_revision=True)
    if not args.get("include_archived"):
        items = items.exclude(is_archived=True)
    if args.get("project_id") is not None:
        items = items.filter(project_id=args["project_id"])
    if args.get("release_state"):
        items = items.filter(release_state=args["release_state"])
    query = (args.get("query") or "").strip()
    if query:
        condition = Q()
        for field_name in SEARCH_FIELDS[item_type.key]:
            condition |= Q(**{f"{field_name}__icontains": query})
        items = items.filter(condition)

    total = items.count()
    offset = args.get("offset") or 0
    page = items.order_by("-id")[offset: offset + _limit(args)]
    return {
        "total": total,
        "offset": offset,
        "items": [item_summary(ctx, item_type, item) for item in page],
    }


@tool(
    "get_item",
    "Get item",
    "Get the details of one part, PCBA, assembly or document by id.",
    {"item_type": ITEM_TYPE_ARG, "id": ID_ARG},
    required=["item_type", "id"],
)
def get_item(ctx, args):
    item_type, item = ctx.get_item(args["item_type"], args["id"])
    return item_detail(ctx, item_type, item)


def _find_bom(item_type, item):
    if item_type.key == "assembly":
        return Assembly_bom.objects.filter(assembly_id=item.id).first()
    return Assembly_bom.objects.filter(pcba_id=item.id).first()


def _linked_item(bom_item):
    for key, model_attr in (("part", "part"), ("pcba", "pcba"), ("assembly", "assembly")):
        linked = getattr(bom_item, model_attr)
        if linked is not None:
            return key, linked
    return None, None


def _bom_item_dict(ctx, bom_item, visible_ids):
    linked_key, linked = _linked_item(bom_item)
    linked_data = None
    if linked is not None:
        if linked.id in visible_ids[linked_key]:
            linked_data = item_summary(ctx, ITEM_TYPES[linked_key], linked)
        else:
            # Linked to an item in a project the user is not a member of.
            linked_data = {"item_type": linked_key, "restricted": True}
    return {
        "bom_item_id": bom_item.id,
        "designator": bom_item.designator,
        "quantity": bom_item.quantity,
        "is_mounted": bom_item.is_mounted,
        "comment": bom_item.comment,
        "temporary_mpn": bom_item.temporary_mpn,
        "temporary_manufacturer": bom_item.temporary_manufacturer,
        "linked_item": linked_data,
    }


@tool(
    "get_bom",
    "Get BOM",
    "Get the bill of materials of an assembly or PCBA. Items linked to parts in projects you "
    "are not a member of are shown as restricted.",
    {"item_type": BOM_TYPE_ARG, "id": ID_ARG},
    required=["item_type", "id"],
)
def get_bom(ctx, args):
    item_type, item = ctx.get_item(args["item_type"], args["id"])
    bom = _find_bom(item_type, item)
    if bom is None:
        return {"owner": item_summary(ctx, item_type, item), "bom_id": None, "items": []}

    bom_items = list(
        Bom_item.objects.filter(bom=bom).select_related("part", "pcba", "assembly").order_by("id")
    )
    visible_ids = {}
    for key in ("part", "pcba", "assembly"):
        ids = [getattr(b, f"{key}_id") for b in bom_items if getattr(b, f"{key}_id")]
        visible_ids[key] = set(
            ctx.visible(ITEM_TYPES[key].model.objects.filter(id__in=ids)).values_list("id", flat=True)
        )
    return {
        "owner": item_summary(ctx, item_type, item),
        "bom_id": bom.id,
        "items": [_bom_item_dict(ctx, b, visible_ids) for b in bom_items],
    }


@tool(
    "list_part_types",
    "List part types",
    "List the part types that can be set when creating parts, PCBAs and assemblies.",
    {"applies_to": {"type": "string", "enum": ["Part", "PCBA", "Assembly"], "description": "Only types for this kind of item."}},
)
def list_part_types(ctx, args):
    part_types = PartType.objects.all().order_by("name")
    if args.get("applies_to"):
        part_types = part_types.filter(applies_to=args["applies_to"])
    return {
        "part_types": [
            {
                "id": t.id,
                "name": t.name,
                "prefix": t.prefix,
                "applies_to": t.applies_to,
                "default_unit": t.default_unit,
                "description": t.description,
            }
            for t in part_types
        ]
    }


@tool(
    "list_document_options",
    "List document options",
    "List the document prefixes (document types) and protection levels used when creating documents.",
)
def list_document_options(ctx, args):
    ctx.require_app("documents")
    prefixes = Document_Prefix.objects.exclude(is_archived=True).order_by("prefix")
    levels = Protection_Level.objects.all().order_by("level")
    return {
        "prefixes": [
            {"id": p.id, "prefix": p.prefix, "name": p.display_name, "description": p.description}
            for p in prefixes
        ],
        "protection_levels": [
            {"id": level.id, "name": level.name, "description": level.description}
            for level in levels
        ],
    }


# ------------------------------------------------------------------ create tools


def _created(ctx, type_key, result):
    item_id = result.get("id") if isinstance(result, dict) else None
    item_type = ITEM_TYPES[type_key]
    item = item_type.model.objects.filter(id=item_id).first() if item_id else None
    if item is None:
        raise ToolError(f"{item_type.label} was not created.")
    return {"created": item_summary(ctx, item_type, item)}


NAME_ARG = {"type": "string", "description": "Display name.", "maxLength": 150}
DESCRIPTION_ARG = {"type": "string", "description": "Description."}
PROJECT_ARG = {"type": "integer", "description": "Project id (see list_projects). You must be a member."}
PART_TYPE_ARG = {"type": "integer", "description": "Part type id (see list_part_types)."}
EXTERNAL_PN_ARG = {"type": "string", "description": "External part number, e.g. a customer's number."}


def _prepare_create(ctx, app, args, project_required=False):
    ctx.require_app(app)
    ctx.require_write()
    project_id = args.get("project_id")
    if project_id is None and project_required:
        raise ToolError("project_id is required.")
    if project_id is not None:
        ctx.require_project_member(project_id)


@tool(
    "create_part",
    "Create part",
    "Create a new part in Draft state. The part number is assigned by Dokuly.",
    {
        "display_name": NAME_ARG,
        "description": DESCRIPTION_ARG,
        "project_id": PROJECT_ARG,
        "part_type_id": PART_TYPE_ARG,
        "mpn": {"type": "string", "description": "Manufacturer part number."},
        "manufacturer": {"type": "string", "description": "Manufacturer name."},
        "unit": {"type": "string", "description": "Unit of measure, e.g. pcs, m, kg. Default pcs."},
        "external_part_number": EXTERNAL_PN_ARG,
        "internal": {"type": "boolean", "description": "True for internally designed parts. Default false."},
    },
    required=["display_name"],
    writes=True,
)
def create_part(ctx, args):
    _prepare_create(ctx, "parts", args)
    for field_name in ("mpn", "manufacturer", "unit", "description"):
        _check_length(Part, field_name, args.get(field_name))
    data = {
        "display_name": args["display_name"],
        "internal": bool(args.get("internal", False)),
        "source": "manual",
    }
    for arg, key in (
        ("description", "description"),
        ("project_id", "project"),
        ("part_type_id", "part_type"),
        ("mpn", "mpn"),
        ("manufacturer", "manufacturer"),
        ("unit", "unit"),
        ("external_part_number", "external_part_number"),
    ):
        if args.get(arg) is not None:
            data[key] = args[arg]
    result = call_view(ctx, create_new_part, "post", "/api/v1/parts/new/", data, model_type="part")
    return _created(ctx, "part", result)


@tool(
    "create_assembly",
    "Create assembly",
    "Create a new assembly in Draft state, with an empty BOM.",
    {
        "display_name": NAME_ARG,
        "description": DESCRIPTION_ARG,
        "project_id": PROJECT_ARG,
        "part_type_id": PART_TYPE_ARG,
        "external_part_number": EXTERNAL_PN_ARG,
    },
    required=["display_name"],
    writes=True,
)
def create_assembly(ctx, args):
    _prepare_create(ctx, "assemblies", args)
    _check_length(Assembly, "description", args.get("description"))
    data = {"display_name": args["display_name"], "description": args.get("description") or ""}
    if args.get("project_id") is not None:
        data["project"] = args["project_id"]
    if args.get("part_type_id") is not None:
        data["part_type"] = args["part_type_id"]
    if args.get("external_part_number") is not None:
        data["external_part_number"] = args["external_part_number"]
    result = call_view(
        ctx, create_new_assembly, "post", "/api/v1/assemblies/new/", data, model_type="assembly"
    )
    return _created(ctx, "assembly", result)


@tool(
    "create_pcba",
    "Create PCBA",
    "Create a new PCBA in Draft state. A project is required.",
    {
        "display_name": NAME_ARG,
        "description": DESCRIPTION_ARG,
        "project_id": PROJECT_ARG,
        "part_type_id": PART_TYPE_ARG,
        "external_part_number": EXTERNAL_PN_ARG,
    },
    required=["display_name", "project_id"],
    writes=True,
)
def create_pcba(ctx, args):
    _prepare_create(ctx, "pcbas", args, project_required=True)
    _check_length(Pcba, "description", args.get("description"))
    data = {
        "display_name": args["display_name"],
        "description": args.get("description") or "",
        "project": args["project_id"],
    }
    if args.get("part_type_id") is not None:
        data["part_type"] = args["part_type_id"]
    if args.get("external_part_number") is not None:
        data["external_part_number"] = args["external_part_number"]
    result = call_view(ctx, create_new_pcba, "post", "/api/v1/pcbas/new/", data, model_type="pcba")
    return _created(ctx, "pcba", result)


@tool(
    "create_document",
    "Create document",
    "Create a new document in Draft state. A project and a document prefix are required "
    "(see list_projects and list_document_options).",
    {
        "title": {"type": "string", "description": "Document title."},
        "description": DESCRIPTION_ARG,
        "project_id": PROJECT_ARG,
        "prefix_id": {"type": "integer", "description": "Document prefix id (see list_document_options)."},
        "protection_level_id": {"type": "integer", "description": "Protection level id (see list_document_options)."},
    },
    required=["title", "project_id", "prefix_id"],
    writes=True,
)
def create_document(ctx, args):
    _prepare_create(ctx, "documents", args, project_required=True)
    if not Document_Prefix.objects.filter(id=args["prefix_id"]).exclude(is_archived=True).exists():
        raise ToolError(f"Document prefix {args['prefix_id']} not found.")
    data = {
        "title": args["title"],
        "description": args.get("description") or "",
        "project": args["project_id"],
        "prefix_id": args["prefix_id"],
    }
    if args.get("protection_level_id") is not None:
        if not Protection_Level.objects.filter(id=args["protection_level_id"]).exists():
            raise ToolError(f"Protection level {args['protection_level_id']} not found.")
        data["protection_level"] = args["protection_level_id"]
    result = call_view(
        ctx, create_new_document, "post", "/api/v1/documents/new/", data, model_type="document"
    )
    return _created(ctx, "document", result)


# ------------------------------------------------------------------ edit tools


@tool(
    "update_item",
    "Update item",
    "Change fields of an unreleased part, PCBA, assembly or document. Editable fields — "
    + "; ".join(f"{k}: {', '.join(v)}" for k, v in EDITABLE_FIELDS.items())
    + ". Released items cannot be changed, and release state cannot be set through MCP.",
    {
        "item_type": ITEM_TYPE_ARG,
        "id": ID_ARG,
        "fields": {
            "type": "object",
            "description": "Field names mapped to new string values.",
            "additionalProperties": {"type": ["string", "null"]},
        },
    },
    required=["item_type", "id", "fields"],
    writes=True,
)
def update_item(ctx, args):
    type_key = args["item_type"]
    get_item_type(type_key)
    fields = args["fields"]
    if not fields:
        raise ToolError("No fields given.")

    release_fields = RELEASE_FIELDS & set(fields)
    if release_fields:
        raise AccessDenied(
            "Release state and approval cannot be changed through MCP. "
            "Release and approve items in the Dokuly web app."
        )
    allowed = EDITABLE_FIELDS[type_key]
    not_allowed = [f for f in fields if f not in allowed]
    if not_allowed:
        raise ToolError(
            f"Field(s) {', '.join(not_allowed)} cannot be edited on a {type_key}. "
            f"Editable fields: {', '.join(allowed)}."
        )

    item_type, item = ctx.get_editable_item(type_key, args["id"])

    changes = []
    for field_name, value in fields.items():
        if value is not None and not isinstance(value, str):
            raise ToolError(f"Field '{field_name}' must be a string or null.")
        if value is None and not item_type.model._meta.get_field(field_name).null:
            value = ""
        _check_length(item_type.model, field_name, value)
        old = getattr(item, field_name)
        if old != value:
            changes.append({"field": field_name, "old": old or "", "new": value or ""})
            setattr(item, field_name, value)

    if changes:
        item.save(update_fields=[c["field"] for c in changes] + ["last_updated"])
        log_field_changes(
            app_type=item_type.app,
            item_id=item.id,
            user=ctx.user,
            revision=item.formatted_revision or item.revision,
            changes=changes,
        )
    return {
        "updated_fields": [c["field"] for c in changes],
        "item": item_detail(ctx, item_type, item),
    }


@tool(
    "create_new_revision",
    "Create new revision",
    "Create a new Draft revision of a released item. This is how a released item is changed: "
    "the released revision stays as it is, and edits go to the new revision. PCBA BOMs are always copied.",
    {
        "item_type": ITEM_TYPE_ARG,
        "id": {"type": "integer", "description": "Id of the latest, released revision."},
        "revision_type": {"type": "string", "enum": ["major", "minor"], "description": "Default major."},
        "revision_notes": {"type": "string", "description": "What will change in this revision."},
        "copy_bom": {"type": "boolean", "description": "Assemblies only: copy the BOM to the new revision. Default true."},
    },
    required=["item_type", "id"],
    writes=True,
)
def create_new_revision(ctx, args):
    item_type, item = ctx.get_item(args["item_type"], args["id"], for_write=True)
    if not item.is_latest_revision:
        raise ToolError(f"{item_type.label} {item.id} is not the latest revision.")
    if getattr(item, "is_archived", False):
        raise ToolError(f"{item_type.label} {item.id} is archived.")
    if item.release_state != RELEASED:
        raise ToolError(
            f"{item_type.label} {item.id} is not released. Edit it directly with update_item instead."
        )

    data = {"revision_type": args.get("revision_type") or "major"}
    if args.get("revision_notes"):
        data["revision_notes"] = args["revision_notes"]

    pk = item.id
    if item_type.key == "part":
        result = call_view(ctx, part_new_revision, "post", f"/api/v1/parts/revision/{pk}/", data, pk=pk, model_type="part")
    elif item_type.key == "assembly":
        data.update({"copyPrev": 1, "copyBom": 1 if args.get("copy_bom", True) else 0})
        result = call_view(ctx, assembly_new_revision, "post", f"/api/v1/assemblies/revision/{pk}/", data, pk=pk, model_type="assembly")
    elif item_type.key == "pcba":
        result = call_view(ctx, pcba_new_revision, "put", f"/api/v1/pcbas/revision/{pk}/", data, pk=pk, model_type="pcba")
    else:
        result = call_view(ctx, document_new_revision, "post", f"/api/v1/documents/revision/{pk}/", data, pk=pk, model_type="document")
    return _created(ctx, item_type.key, result)


# ------------------------------------------------------------------ BOM tools

BOM_LINK_ARGS = {
    "part_id": {"type": "integer", "description": "Link the BOM line to this part."},
    "pcba_id": {"type": "integer", "description": "Link the BOM line to this PCBA."},
    "assembly_id": {"type": "integer", "description": "Link the BOM line to this assembly."},
    "temporary_mpn": {"type": "string", "description": "MPN for a line not yet linked to a Dokuly item."},
    "temporary_manufacturer": {"type": "string", "description": "Manufacturer for a line not yet linked to a Dokuly item."},
}
BOM_LINE_ARGS = {
    "designator": {"type": "string", "description": "Reference designator(s), e.g. R1, C3 or 1."},
    "quantity": {"type": "number", "minimum": 0, "description": "Quantity."},
    "is_mounted": {"type": "boolean", "description": "False for DNP/not mounted lines."},
    "comment": {"type": "string", "description": "Comment on the BOM line."},
}


def _resolve_link(ctx, args, owner_type, owner):
    """Return (key, linked_item) for the single link given in args, or (None, None)."""
    given = [key for key in ("part", "pcba", "assembly") if args.get(f"{key}_id") is not None]
    if len(given) > 1:
        raise ToolError("Give at most one of part_id, pcba_id and assembly_id.")
    if not given:
        return None, None
    key = given[0]
    linked_id = args[f"{key}_id"]
    if key == owner_type.key and linked_id == owner.id:
        raise ToolError("An item cannot be in its own BOM.")
    _, linked = ctx.get_item(key, linked_id)
    return key, linked


def _bom_owner(ctx, bom_item_id):
    """The BOM line and the editable item owning it."""
    bom_item = Bom_item.objects.select_related("bom", "part", "pcba", "assembly").filter(id=bom_item_id).first()
    if bom_item is None or bom_item.bom is None:
        raise ToolError(f"BOM item {bom_item_id} not found.")
    bom = bom_item.bom
    if bom.pcba_id:
        type_key, owner_id = "pcba", bom.pcba_id
    elif bom.assembly_id:
        type_key, owner_id = "assembly", bom.assembly_id
    else:
        raise ToolError(f"BOM item {bom_item_id} not found.")
    try:
        item_type, owner = ctx.get_item(type_key, owner_id, for_write=True)
    except AccessDenied:
        raise
    except ToolError:
        raise ToolError(f"BOM item {bom_item_id} not found.")
    ctx.require_editable(item_type, owner)
    return bom_item, item_type, owner


def _line_display(designator, linked):
    if linked is None:
        return designator or ""
    return f"{designator or ''} → {linked.full_part_number or ''}"


def _check_bom_text(args):
    for arg in ("designator", "comment", "temporary_mpn", "temporary_manufacturer"):
        _check_length(Bom_item, arg, args.get(arg))


@tool(
    "add_bom_item",
    "Add BOM item",
    "Add a line to the BOM of an unreleased assembly or PCBA. Link it to a part, PCBA or assembly, "
    "or give a temporary MPN.",
    {"item_type": BOM_TYPE_ARG, "id": ID_ARG, **BOM_LINE_ARGS, **BOM_LINK_ARGS},
    required=["item_type", "id"],
    writes=True,
)
def add_bom_item(ctx, args):
    item_type, owner = ctx.get_editable_item(args["item_type"], args["id"])
    _check_bom_text(args)
    link_key, linked = _resolve_link(ctx, args, item_type, owner)

    bom = _find_bom(item_type, owner)
    if bom is None:
        if item_type.key == "assembly":
            bom = Assembly_bom.objects.create(assembly_id=owner.id, bom_name=f"{owner.display_name}BOM", comments="")
        else:
            bom = Assembly_bom.objects.create(pcba=owner)

    designator = args.get("designator")
    if not designator:
        numbers = [
            int(d) for d in Bom_item.objects.filter(bom=bom).values_list("designator", flat=True)
            if d and d.isdigit()
        ]
        designator = str(max(numbers, default=0) + 1)

    bom_item = Bom_item(
        bom=bom,
        designator=designator,
        quantity=args.get("quantity", 1),
        is_mounted=args.get("is_mounted", True),
        comment=args.get("comment"),
        temporary_mpn=args.get("temporary_mpn"),
        temporary_manufacturer=args.get("temporary_manufacturer"),
    )
    if link_key:
        setattr(bom_item, link_key, linked)
    bom_item.save()

    log_bom_change(
        app_type=item_type.app,
        item_id=owner.id,
        user=ctx.user,
        bom_id=bom.id,
        revision=owner.formatted_revision or owner.revision,
        field_name="add bom item",
        old_value="",
        new_value=_line_display(designator, linked),
    )
    visible = {key: set() for key in ("part", "pcba", "assembly")}
    if link_key:
        visible[link_key].add(linked.id)
    return {"bom_id": bom.id, "added": _bom_item_dict(ctx, bom_item, visible)}


@tool(
    "update_bom_item",
    "Update BOM item",
    "Change a BOM line of an unreleased assembly or PCBA. Giving part_id, pcba_id or assembly_id "
    "replaces the current link.",
    {"bom_item_id": {"type": "integer", "description": "The BOM line id (from get_bom)."}, **BOM_LINE_ARGS, **BOM_LINK_ARGS},
    required=["bom_item_id"],
    writes=True,
)
def update_bom_item(ctx, args):
    bom_item, item_type, owner = _bom_owner(ctx, args["bom_item_id"])
    _check_bom_text(args)
    link_key, linked = _resolve_link(ctx, args, item_type, owner)

    changes = []
    for field_name in ("designator", "quantity", "is_mounted", "comment", "temporary_mpn", "temporary_manufacturer"):
        if field_name in args and args[field_name] is not None:
            old = getattr(bom_item, field_name)
            if old != args[field_name]:
                changes.append((field_name, old, args[field_name]))
                setattr(bom_item, field_name, args[field_name])
    if link_key:
        _, old_linked = _linked_item(bom_item)
        if old_linked is None or old_linked != linked:
            changes.append(("linked item", old_linked.full_part_number if old_linked else "", linked.full_part_number))
            bom_item.part = bom_item.pcba = bom_item.assembly = None
            setattr(bom_item, link_key, linked)

    if changes:
        bom_item.save()
        for field_name, old, new in changes:
            log_bom_change(
                app_type=item_type.app,
                item_id=owner.id,
                user=ctx.user,
                bom_id=bom_item.bom_id,
                revision=owner.formatted_revision or owner.revision,
                field_name=field_name,
                old_value=str(old) if old is not None else "",
                new_value=str(new),
                refdes_for_quantity=bom_item.designator if field_name == "quantity" else None,
            )

    current_key, current = _linked_item(bom_item)
    visible = {key: set() for key in ("part", "pcba", "assembly")}
    if current is not None:
        visible[current_key] = set(
            ctx.visible(ITEM_TYPES[current_key].model.objects.filter(id=current.id)).values_list("id", flat=True)
        )
    return {"updated_fields": [c[0] for c in changes], "item": _bom_item_dict(ctx, bom_item, visible)}


@tool(
    "remove_bom_item",
    "Remove BOM item",
    "Remove a line from the BOM of an unreleased assembly or PCBA.",
    {"bom_item_id": {"type": "integer", "description": "The BOM line id (from get_bom)."}},
    required=["bom_item_id"],
    writes=True,
    destructive=True,
)
def remove_bom_item(ctx, args):
    bom_item, item_type, owner = _bom_owner(ctx, args["bom_item_id"])
    _, linked = _linked_item(bom_item)
    log_bom_change(
        app_type=item_type.app,
        item_id=owner.id,
        user=ctx.user,
        bom_id=bom_item.bom_id,
        revision=owner.formatted_revision or owner.revision,
        field_name="remove bom item",
        old_value=_line_display(bom_item.designator, linked),
        new_value="",
    )
    removed_id = bom_item.id
    bom_item.delete()
    return {"removed_bom_item_id": removed_id}
