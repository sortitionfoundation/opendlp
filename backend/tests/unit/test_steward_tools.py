"""ABOUTME: Unit tests for the target steward's tools over FakeUnitOfWork
ABOUTME: Reads go through the services' permission checks, errors come back as dicts, and propose writes nothing"""

import re
import uuid

import jsonschema
import pytest

from opendlp.domain.assembly import Assembly
from opendlp.domain.targets import TargetCategory, TargetValue
from opendlp.domain.users import User, UserAssemblyRole
from opendlp.domain.value_objects import AssemblyRole, GlobalRole
from opendlp.service_layer.steward import tools
from opendlp.service_layer.steward.clone_spec import CLONE_SPEC_EXAMPLE
from tests.fakes import FakeUnitOfWork


@pytest.fixture
def uow():
    with FakeUnitOfWork() as entered:
        yield entered


@pytest.fixture
def world(uow):
    admin = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
    organiser = User(email="organiser@example.com", global_role=GlobalRole.ORGANISER, password_hash="hash")
    uow.users.add(admin)
    uow.users.add(organiser)
    visible = Assembly(title="Northgate 2025", question="How should we travel?", number_to_select=30)
    hidden = Assembly(title="Hillside 2024", number_to_select=40)
    uow.assemblies.add(visible)
    uow.assemblies.add(hidden)
    organiser.assembly_roles.append(
        UserAssemblyRole(user_id=organiser.id, assembly_id=visible.id, role=AssemblyRole.ASSEMBLY_MANAGER)
    )
    uow.target_categories.add(
        TargetCategory(
            assembly_id=visible.id,
            name="District",
            source_url="https://example.org/census",
            values=[
                TargetValue(value="Northgate", min=15, max=16, percentage_target=50),
                TargetValue(value="Southbank", min=9, max=10, percentage_target=30),
                TargetValue(value="Hillside", min=6, max=7, percentage_target=20),
            ],
        )
    )
    return {"admin": admin.id, "organiser": organiser.id, "visible": visible.id, "hidden": hidden.id}


def _spec(source_id, **category_extra):
    return {
        "target": {"title": "Riverside 2027", "number_to_select": 60},
        "categories": [{"from": {"assembly_id": str(source_id), "category": "District"}, **category_extra}],
    }


class TestRegistry:
    def test_four_tools_in_a_fixed_order(self):
        assert [t.name for t in tools.TOOLS] == ["list_assemblies", "get_assembly", "get_targets", "propose_clone_spec"]

    @pytest.mark.parametrize("tool", tools.TOOLS, ids=lambda t: t.name)
    def test_every_tool_has_a_description_and_a_valid_object_schema(self, tool):
        assert len(tool.description) > 40
        jsonschema.Draft202012Validator.check_schema(tool.input_schema)
        assert tool.input_schema["type"] == "object"
        assert tool.input_schema["additionalProperties"] is False

    def test_propose_schema_accepts_the_documented_example(self):
        jsonschema.validate({"spec": CLONE_SPEC_EXAMPLE}, tools.TOOLS_BY_NAME["propose_clone_spec"].input_schema)

    def test_descriptions_carry_the_rules(self):
        text = " ".join(t.description for t in tools.TOOLS)

        assert "Never guess an id" in text
        assert "never invent one" in text
        assert "Do not compute min or max" in text


class TestReads:
    def test_list_assemblies_shows_only_what_the_user_may_see(self, uow, world):
        listed = tools.list_assemblies(uow, world["organiser"])

        assert listed == [
            {
                "id": str(world["visible"]),
                "title": "Northgate 2025",
                "question": "How should we travel?",
                "number_to_select": 30,
                "status": "active",
            }
        ]

    def test_admin_sees_every_assembly(self, uow, world):
        listed = tools.list_assemblies(uow, world["admin"])

        assert {a["title"] for a in listed} == {"Northgate 2025", "Hillside 2024"}

    def test_get_assembly(self, uow, world):
        got = tools.get_assembly(uow, world["organiser"], str(world["visible"]))

        assert got["title"] == "Northgate 2025"

    def test_get_assembly_refuses_one_the_user_may_not_view(self, uow, world):
        got = tools.get_assembly(uow, world["organiser"], str(world["hidden"]))

        assert got == {"error": "You don't have permission to do this.", "problems": []}

    def test_get_assembly_unknown_id(self, uow, world):
        got = tools.get_assembly(uow, world["admin"], str(uuid.uuid4()))

        assert got["error"].startswith("Not found")

    @pytest.mark.parametrize("tool", [tools.get_assembly, tools.get_targets])
    def test_a_name_is_not_an_id(self, uow, world, tool):
        got = tool(uow, world["admin"], "Northgate 2025")

        assert got == {
            "error": "'Northgate 2025' is not an assembly id; take one from list_assemblies.",
            "problems": [],
        }

    def test_get_targets(self, uow, world):
        got = tools.get_targets(uow, world["organiser"], str(world["visible"]))

        [district] = got["categories"]
        assert got["assembly_id"] == str(world["visible"])
        assert district["name"] == "District"
        assert district["source_url"] == "https://example.org/census"
        assert district["values"][0] == {"value": "Northgate", "percentage": 50, "min": 15, "max": 16, "comment": ""}

    def test_get_targets_refuses_one_the_user_may_not_view(self, uow, world):
        got = tools.get_targets(uow, world["organiser"], str(world["hidden"]))

        assert got["error"] == "You don't have permission to do this."


class TestPropose:
    def test_returns_the_diff_resolved_categories_and_the_checked_spec(self, uow, world):
        got = tools.propose_clone_spec(uow, world["organiser"], _spec(world["visible"], drop_values=["Hillside"]))

        assert re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{6}", got["proposal_id"])
        assert got["categories"] == 1
        assert got["values"] == 2
        assert got["diff"].startswith("New assembly: Riverside 2027 - 60 seats")
        [district] = got["resolved"]
        assert [(v["value"], v["percentage"], v["min"], v["max"]) for v in district["values"]] == [
            ("Northgate", 62.5, 37, 38),
            ("Southbank", 37.5, 22, 23),
        ]
        assert district["notes"] == ["dropped ['hillside'] (20%); remaining values scaled x1.250"]
        assert got["spec"]["target"] == {
            "mode": "new_assembly",
            "title": "Riverside 2027",
            "number_to_select": 60,
            "question": "",
        }
        assert got["spec"]["categories"][0]["drop_values"] == ["Hillside"]

    def test_writes_nothing(self, uow, world):
        before = [(c.name, len(c.values)) for c in uow.target_categories.all()]

        tools.propose_clone_spec(uow, world["organiser"], _spec(world["visible"]))

        assert [(c.name, len(c.values)) for c in uow.target_categories.all()] == before
        assert len(uow.assemblies.all()) == 2
        assert not uow.committed

    def test_two_proposals_get_different_ids(self, uow, world):
        first = tools.propose_clone_spec(uow, world["admin"], _spec(world["visible"]))
        second = tools.propose_clone_spec(uow, world["admin"], _spec(world["visible"]))

        assert first["proposal_id"] != second["proposal_id"]

    def test_invalid_spec_returns_every_problem(self, uow, world):
        got = tools.propose_clone_spec(uow, world["admin"], {"target": {"title": "", "number_to_select": 0}})

        assert got == {
            "error": "invalid spec",
            "problems": [
                "target.title: must not be empty",
                "target.number_to_select: must be greater than 0",
                "categories: is required",
            ],
        }

    def test_a_source_the_user_may_not_view_is_refused(self, uow, world):
        got = tools.propose_clone_spec(uow, world["organiser"], _spec(world["hidden"]))

        assert got == {"error": "You don't have permission to do this.", "problems": []}

    def test_a_spec_that_does_not_fit_the_source_names_the_problem(self, uow, world):
        got = tools.propose_clone_spec(uow, world["organiser"], _spec(world["visible"], drop_values=["Riverside"]))

        message = "'District' has no value 'riverside' to drop or rename (it has: Northgate, Southbank, Hillside)"
        assert got == {"error": message, "problems": [message]}
