import json
from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase
from django.utils import timezone
from knox.models import AuthToken

from assemblies.models import Assembly
from assembly_bom.models import Assembly_bom, Bom_item
from documents.models import Document, Document_Prefix
from organizations.models import Organization
from parts.models import Part
from profiles.models import Profile
from projects.models import Project
from traceability.models import TraceabilityEvent

from .models import McpAccessToken
from .tools import TOOLS

MCP_URL = "/mcp/"


class McpTestBase(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Test org")
        self.user = self._make_user("alice", role="User")
        self.other_user = self._make_user("bob", role="User")

        self.project = Project.objects.create(title="Alice project", full_project_number=1001, organization=self.org)
        self.project.project_members.add(self.user)
        self.foreign_project = Project.objects.create(title="Bob project", full_project_number=1002, organization=self.org)
        self.foreign_project.project_members.add(self.other_user)

        self.draft_part = self._make_part("Draft resistor", self.project, "Draft")
        self.released_part = self._make_part("Released capacitor", self.project, "Released")
        self.unscoped_part = self._make_part("Shared screw", None, "Draft")
        self.foreign_part = self._make_part("Secret part", self.foreign_project, "Draft")

        self.draft_asm = Assembly.objects.create(
            part_number=9001, display_name="Draft asm", release_state="Draft",
            is_latest_revision=True, project=self.project, price=0,
        )
        self.draft_bom = Assembly_bom.objects.create(assembly_id=self.draft_asm.id)
        self.released_asm = Assembly.objects.create(
            part_number=9002, display_name="Released asm", release_state="Released",
            is_latest_revision=True, project=self.project, price=0,
        )
        Assembly_bom.objects.create(assembly_id=self.released_asm.id)

        self.token, self.raw_token = McpAccessToken.issue(self.user, "rw", McpAccessToken.SCOPE_READ_WRITE, 30)
        self.read_token, self.raw_read_token = McpAccessToken.issue(self.user, "ro", McpAccessToken.SCOPE_READ, 30)

    # ----------------------------------------------------------- helpers

    def _make_user(self, username, role):
        user = User.objects.create_user(username=username, password="x")
        Profile.objects.create(user=user, role=role, organization_id=self.org.id)
        return user

    def _make_part(self, name, project, state):
        return Part.objects.create(
            part_number=Part.objects.count() + 100, display_name=name, project=project,
            release_state=state, is_latest_revision=True, full_part_number=f"PRT{Part.objects.count() + 100}",
        )

    def rpc(self, method, params=None, token=None, msg_id=1, **headers):
        body = {"jsonrpc": "2.0", "id": msg_id, "method": method}
        if params is not None:
            body["params"] = params
        auth = {"HTTP_AUTHORIZATION": f"Bearer {token or self.raw_token}"}
        auth.update(headers)
        return self.client.post(MCP_URL, data=json.dumps(body), content_type="application/json", **auth)

    def call(self, name, arguments=None, token=None):
        response = self.rpc("tools/call", {"name": name, "arguments": arguments or {}}, token=token)
        self.assertEqual(response.status_code, 200, response.content)
        result = response.json()["result"]
        text = result["content"][0]["text"]
        try:
            payload = json.loads(text)
        except ValueError:
            payload = text
        return result["isError"], payload


class AuthenticationTests(McpTestBase):
    def test_missing_token_is_rejected(self):
        response = self.client.post(MCP_URL, data="{}", content_type="application/json")
        self.assertEqual(response.status_code, 401)
        self.assertIn("Bearer", response["WWW-Authenticate"])

    def test_unknown_token_is_rejected(self):
        response = self.rpc("ping", token="dkmcp_not-a-real-token")
        self.assertEqual(response.status_code, 401)

    def test_knox_token_is_rejected(self):
        _, knox_token = AuthToken.objects.create(self.user)
        response = self.rpc("ping", token=knox_token)
        self.assertEqual(response.status_code, 401)

    def test_revoked_token_is_rejected(self):
        self.token.revoked_at = timezone.now()
        self.token.save()
        self.assertEqual(self.rpc("ping").status_code, 401)

    def test_expired_token_is_rejected(self):
        self.token.expires_at = timezone.now() - timedelta(seconds=1)
        self.token.save()
        self.assertEqual(self.rpc("ping").status_code, 401)

    def test_inactive_profile_is_rejected(self):
        Profile.objects.filter(user=self.user).update(is_active=False)
        self.assertEqual(self.rpc("ping").status_code, 401)

    def test_inactive_user_is_rejected(self):
        User.objects.filter(id=self.user.id).update(is_active=False)
        self.assertEqual(self.rpc("ping").status_code, 401)

    def test_foreign_origin_is_rejected(self):
        response = self.rpc("ping", HTTP_ORIGIN="https://evil.example")
        self.assertEqual(response.status_code, 403)

    def test_mcp_token_does_not_work_on_rest_api(self):
        response = self.client.get("/api/v1/parts/", HTTP_AUTHORIZATION=f"Bearer {self.raw_token}")
        self.assertIn(response.status_code, (401, 403))

    def test_last_used_is_recorded(self):
        self.rpc("ping")
        self.token.refresh_from_db()
        self.assertIsNotNone(self.token.last_used_at)


class ProtocolTests(McpTestBase):
    def test_initialize(self):
        response = self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}})
        result = response.json()["result"]
        self.assertEqual(result["protocolVersion"], "2025-06-18")
        self.assertIn("tools", result["capabilities"])
        self.assertEqual(result["serverInfo"]["name"], "dokuly")

    def test_unknown_protocol_version_gets_latest(self):
        result = self.rpc("initialize", {"protocolVersion": "1999-01-01"}).json()["result"]
        self.assertEqual(result["protocolVersion"], "2025-06-18")

    def test_notification_returns_202(self):
        response = self.client.post(
            MCP_URL, data=json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
            content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {self.raw_token}",
        )
        self.assertEqual(response.status_code, 202)

    def test_get_is_not_allowed(self):
        response = self.client.get(MCP_URL, HTTP_AUTHORIZATION=f"Bearer {self.raw_token}")
        self.assertEqual(response.status_code, 405)

    def test_unknown_method(self):
        self.assertEqual(self.rpc("resources/list").json()["error"]["code"], -32601)

    def test_invalid_json(self):
        response = self.client.post(MCP_URL, data="{nope", content_type="application/json", HTTP_AUTHORIZATION=f"Bearer {self.raw_token}")
        self.assertEqual(response.status_code, 400)

    def test_unknown_arguments_are_rejected(self):
        is_error, message = self.call("get_item", {"item_type": "part", "id": self.draft_part.id, "sudo": True})
        self.assertTrue(is_error)
        self.assertIn("sudo", message)


class ToolListTests(McpTestBase):
    def tool_names(self, token):
        return {t["name"] for t in self.rpc("tools/list", token=token).json()["result"]["tools"]}

    def test_read_token_only_lists_read_tools(self):
        names = self.tool_names(self.raw_read_token)
        self.assertIn("search_items", names)
        self.assertNotIn("update_item", names)
        self.assertNotIn("create_part", names)

    def test_read_write_token_lists_write_tools(self):
        self.assertIn("update_item", self.tool_names(self.raw_token))

    def test_no_admin_release_or_delete_tools_exist(self):
        forbidden_words = ("admin", "release_item", "approve", "archive", "delete", "api_key", "user", "role", "rules")
        for name in TOOLS:
            for word in forbidden_words:
                self.assertNotIn(word, name, f"Tool {name} looks like a forbidden operation")


class ProjectAccessTests(McpTestBase):
    def test_search_only_returns_visible_items(self):
        _, result = self.call("search_items", {"item_type": "part"})
        ids = {item["id"] for item in result["items"]}
        self.assertIn(self.draft_part.id, ids)
        self.assertIn(self.unscoped_part.id, ids)
        self.assertNotIn(self.foreign_part.id, ids)

    def test_get_item_in_foreign_project_is_not_found(self):
        is_error, message = self.call("get_item", {"item_type": "part", "id": self.foreign_part.id})
        self.assertTrue(is_error)
        self.assertIn("not found", message)

    def test_update_item_in_foreign_project_is_not_found(self):
        is_error, _ = self.call("update_item", {"item_type": "part", "id": self.foreign_part.id, "fields": {"description": "x"}})
        self.assertTrue(is_error)
        self.foreign_part.refresh_from_db()
        self.assertNotEqual(self.foreign_part.description, "x")

    def test_list_projects_only_member_projects(self):
        _, result = self.call("list_projects")
        self.assertEqual([p["id"] for p in result["projects"]], [self.project.id])

    def test_create_part_in_foreign_project_is_denied(self):
        is_error, _ = self.call("create_part", {"display_name": "x", "project_id": self.foreign_project.id})
        self.assertTrue(is_error)
        self.assertFalse(Part.objects.filter(display_name="x").exists())

    def test_bom_link_to_foreign_part_is_denied(self):
        is_error, _ = self.call("add_bom_item", {"item_type": "assembly", "id": self.draft_asm.id, "part_id": self.foreign_part.id})
        self.assertTrue(is_error)
        self.assertFalse(Bom_item.objects.filter(bom=self.draft_bom).exists())

    def test_bom_shows_foreign_part_as_restricted(self):
        Bom_item.objects.create(bom=self.draft_bom, designator="1", part=self.foreign_part)
        _, result = self.call("get_bom", {"item_type": "assembly", "id": self.draft_asm.id})
        self.assertEqual(result["items"][0]["linked_item"], {"item_type": "part", "restricted": True})


class ReleasedItemTests(McpTestBase):
    def test_update_draft_item(self):
        is_error, result = self.call("update_item", {"item_type": "part", "id": self.draft_part.id, "fields": {"description": "New text"}})
        self.assertFalse(is_error, result)
        self.draft_part.refresh_from_db()
        self.assertEqual(self.draft_part.description, "New text")
        event = TraceabilityEvent.objects.filter(app_type="parts", item_id=self.draft_part.id).last()
        self.assertEqual(event.user, self.user)

    def test_update_released_item_is_denied(self):
        is_error, message = self.call("update_item", {"item_type": "part", "id": self.released_part.id, "fields": {"description": "x"}})
        self.assertTrue(is_error)
        self.assertIn("released", message)
        self.released_part.refresh_from_db()
        self.assertNotEqual(self.released_part.description, "x")

    def test_release_state_cannot_be_set(self):
        for field_name in ("release_state", "is_approved_for_release", "quality_assurance"):
            is_error, _ = self.call("update_item", {"item_type": "part", "id": self.draft_part.id, "fields": {field_name: "Released"}})
            self.assertTrue(is_error)
        self.draft_part.refresh_from_db()
        self.assertEqual(self.draft_part.release_state, "Draft")

    def test_non_whitelisted_field_cannot_be_set(self):
        is_error, _ = self.call("update_item", {"item_type": "part", "id": self.draft_part.id, "fields": {"part_number": "1"}})
        self.assertTrue(is_error)

    def test_add_bom_item_to_released_assembly_is_denied(self):
        is_error, _ = self.call("add_bom_item", {"item_type": "assembly", "id": self.released_asm.id, "part_id": self.draft_part.id})
        self.assertTrue(is_error)

    def test_edit_bom_item_of_released_assembly_is_denied(self):
        bom = Assembly_bom.objects.get(assembly_id=self.released_asm.id)
        line = Bom_item.objects.create(bom=bom, designator="1", quantity=1)
        is_error, _ = self.call("update_bom_item", {"bom_item_id": line.id, "quantity": 5})
        self.assertTrue(is_error)
        is_error, _ = self.call("remove_bom_item", {"bom_item_id": line.id})
        self.assertTrue(is_error)
        line.refresh_from_db()
        self.assertEqual(line.quantity, 1)

    def test_new_revision_of_released_part(self):
        is_error, result = self.call("create_new_revision", {"item_type": "part", "id": self.released_part.id, "revision_notes": "Bump"})
        self.assertFalse(is_error, result)
        new_part = Part.objects.get(id=result["created"]["id"])
        self.assertEqual(new_part.release_state, "Draft")
        self.assertEqual(new_part.part_number, self.released_part.part_number)
        self.released_part.refresh_from_db()
        self.assertEqual(self.released_part.release_state, "Released")
        self.assertFalse(self.released_part.is_latest_revision)

    def test_new_revision_of_draft_is_refused(self):
        is_error, _ = self.call("create_new_revision", {"item_type": "part", "id": self.draft_part.id})
        self.assertTrue(is_error)


class RoleAndScopeTests(McpTestBase):
    def test_read_token_cannot_write(self):
        is_error, message = self.call("update_item", {"item_type": "part", "id": self.draft_part.id, "fields": {"description": "x"}}, token=self.raw_read_token)
        self.assertTrue(is_error)
        self.assertIn("read-only", message)

    def test_viewer_cannot_write_even_with_read_write_token(self):
        Profile.objects.filter(user=self.user).update(role="Viewer")
        is_error, message = self.call("update_item", {"item_type": "part", "id": self.draft_part.id, "fields": {"description": "x"}})
        self.assertTrue(is_error)
        self.assertIn("Viewer", message)

    def test_allowed_apps_apply(self):
        Profile.objects.filter(user=self.user).update(allowed_apps=["documents"])
        is_error, _ = self.call("search_items", {"item_type": "part"})
        self.assertTrue(is_error)

    def test_admin_gets_no_extra_tools(self):
        Profile.objects.filter(user=self.user).update(role="Admin")
        names = {t["name"] for t in self.rpc("tools/list").json()["result"]["tools"]}
        self.assertEqual(names, set(TOOLS))


class CreateAndBomTests(McpTestBase):
    def test_create_part(self):
        is_error, result = self.call("create_part", {"display_name": "MCP resistor", "project_id": self.project.id, "mpn": "RC0603"})
        self.assertFalse(is_error, result)
        part = Part.objects.get(id=result["created"]["id"])
        self.assertEqual(part.release_state, "Draft")
        self.assertEqual(part.created_by, self.user)
        self.assertEqual(part.project, self.project)
        self.assertEqual(part.mpn, "RC0603")

    def test_create_assembly_gets_bom(self):
        is_error, result = self.call("create_assembly", {"display_name": "MCP asm", "project_id": self.project.id})
        self.assertFalse(is_error, result)
        self.assertTrue(Assembly_bom.objects.filter(assembly_id=result["created"]["id"]).exists())

    def test_create_document(self):
        prefix = Document_Prefix.objects.create(prefix="TN", display_name="Technical note")
        is_error, result = self.call("create_document", {"title": "MCP note", "project_id": self.project.id, "prefix_id": prefix.id})
        self.assertFalse(is_error, result)
        self.assertEqual(Document.objects.get(id=result["created"]["id"]).created_by, self.user)

    def test_bom_add_update_remove(self):
        is_error, result = self.call("add_bom_item", {"item_type": "assembly", "id": self.draft_asm.id, "part_id": self.draft_part.id, "quantity": 2})
        self.assertFalse(is_error, result)
        line_id = result["added"]["bom_item_id"]
        self.assertEqual(result["added"]["designator"], "1")

        is_error, result = self.call("update_bom_item", {"bom_item_id": line_id, "quantity": 4, "part_id": self.unscoped_part.id})
        self.assertFalse(is_error, result)
        line = Bom_item.objects.get(id=line_id)
        self.assertEqual(line.quantity, 4)
        self.assertEqual(line.part, self.unscoped_part)

        _, bom = self.call("get_bom", {"item_type": "assembly", "id": self.draft_asm.id})
        self.assertEqual(bom["items"][0]["linked_item"]["id"], self.unscoped_part.id)

        is_error, _ = self.call("remove_bom_item", {"bom_item_id": line_id})
        self.assertFalse(is_error)
        self.assertFalse(Bom_item.objects.filter(id=line_id).exists())

    def test_assembly_cannot_contain_itself(self):
        is_error, _ = self.call("add_bom_item", {"item_type": "assembly", "id": self.draft_asm.id, "assembly_id": self.draft_asm.id})
        self.assertTrue(is_error)


class TokenManagementTests(McpTestBase):
    def auth(self, user):
        _, knox_token = AuthToken.objects.create(user)
        return {"HTTP_AUTHORIZATION": f"Token {knox_token}"}

    def test_create_list_and_revoke(self):
        response = self.client.post("/api/mcp/tokens/", data={"name": "Claude", "scope": "read"}, content_type="application/json", **self.auth(self.user))
        self.assertEqual(response.status_code, 201, response.content)
        raw = response.json()["token"]
        self.assertTrue(raw.startswith("dkmcp_"))
        self.assertEqual(self.rpc("ping", token=raw).status_code, 200)

        listed = self.client.get("/api/mcp/tokens/", **self.auth(self.user)).json()
        self.assertTrue(all("token" not in t for t in listed))

        token_id = response.json()["id"]
        self.client.put(f"/api/mcp/tokens/{token_id}/revoke/", **self.auth(self.user))
        self.assertEqual(self.rpc("ping", token=raw).status_code, 401)

    def test_cannot_revoke_other_users_token(self):
        response = self.client.put(f"/api/mcp/tokens/{self.token.id}/revoke/", **self.auth(self.other_user))
        self.assertEqual(response.status_code, 404)
        self.token.refresh_from_db()
        self.assertIsNone(self.token.revoked_at)

    def test_viewer_cannot_create_read_write_token(self):
        Profile.objects.filter(user=self.user).update(role="Viewer")
        response = self.client.post("/api/mcp/tokens/", data={"name": "x", "scope": "read_write"}, content_type="application/json", **self.auth(self.user))
        self.assertEqual(response.status_code, 403)

    def test_token_management_requires_login(self):
        self.assertEqual(self.client.get("/api/mcp/tokens/").status_code, 401)
