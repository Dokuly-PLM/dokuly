"""Compact, AI-friendly representations of Dokuly objects."""

from .policy import RELEASED


def _iso(value):
    return value.isoformat() if value else None


def item_url(ctx, item_type, item_id):
    request = ctx.http_request
    scheme = "https" if request.is_secure() else "http"
    return f"{scheme}://{request.get_host()}/#/{item_type.url_segment}/{item_id}"


def item_summary(ctx, item_type, item):
    if item_type.key == "document":
        number = item.full_doc_number
        name = item.title
    else:
        number = item.full_part_number
        name = item.display_name
    return {
        "item_type": item_type.key,
        "id": item.id,
        "number": number,
        "name": name,
        "revision": item.formatted_revision or item.revision,
        "release_state": item.release_state,
        "is_latest_revision": bool(item.is_latest_revision),
        "is_archived": bool(getattr(item, "is_archived", False)),
        "editable": item.release_state != RELEASED and not getattr(item, "is_archived", False),
        "project_id": item.project_id,
        "url": item_url(ctx, item_type, item.id),
    }


def item_detail(ctx, item_type, item):
    data = item_summary(ctx, item_type, item)
    data.update(
        {
            "description": item.description,
            "revision_notes": item.revision_notes,
            "created_at": _iso(item.created_at),
            "last_updated": _iso(item.last_updated),
            "released_date": _iso(item.released_date),
            "project": (
                {
                    "id": item.project.id,
                    "number": item.project.full_project_number,
                    "title": item.project.title,
                }
                if item.project
                else None
            ),
        }
    )

    if item_type.key != "document":
        data["external_part_number"] = item.external_part_number
        data["part_type"] = (
            {"id": item.part_type.id, "name": item.part_type.name} if item.part_type else None
        )

    if item_type.key == "part":
        data.update(
            {
                "mpn": item.mpn,
                "manufacturer": item.manufacturer,
                "unit": item.unit,
                "datasheet": item.datasheet,
                "production_status": item.production_status,
                "internal": item.internal,
                "part_information": item.part_information,
                "current_total_stock": item.current_total_stock,
                "is_rohs_compliant": item.is_rohs_compliant,
                "is_reach_compliant": item.is_reach_compliant,
            }
        )
    elif item_type.key == "pcba":
        data["attributes"] = item.attributes
    elif item_type.key == "document":
        data.update(
            {
                "summary": item.summary,
                "document_type": item.document_type,
                "protection_level": (
                    item.protection_level.name if item.protection_level else None
                ),
            }
        )
    return data


def project_summary(project):
    return {
        "id": project.id,
        "number": project.full_project_number,
        "title": project.title,
        "customer": project.customer.name if project.customer else None,
        "is_active": project.is_active,
    }
