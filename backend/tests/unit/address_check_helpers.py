"""ABOUTME: Shared set-up for the address check service tests: a project, its questions, a list and respondents
ABOUTME: Every address here is made up"""

import uuid
from typing import Any

from opendlp.domain.address_check import AddressCheckSettings, InvitedAddress
from opendlp.domain.assembly import Assembly
from opendlp.domain.respondent_field_schema import FieldType, RespondentFieldDefinition
from opendlp.domain.respondents import Respondent
from opendlp.domain.users import User, UserAssemblyRole
from opendlp.domain.value_objects import AssemblyRole, GlobalRole, RespondentStatus
from tests.fakes import FakeUnitOfWork

POSTCODE = "AB1 2CD"
INVITE_CSV = "AB1 2CD,12 HIGH STREET,ANYTOWN\nAB1 2CD,14 HIGH STREET,ANYTOWN\nZZ9 9ZZ,15 VICTORIA ROAD,ELSEWHERE\n"


def add_admin(uow: FakeUnitOfWork) -> User:
    user = User(email=f"admin-{uuid.uuid4().hex[:6]}@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")
    uow.users.add(user)
    return user


def add_member(uow: FakeUnitOfWork, assembly: Assembly, role: AssemblyRole) -> User:
    user = User(
        email=f"{role.name.lower()}-{uuid.uuid4().hex[:6]}@example.com",
        global_role=GlobalRole.USER,
        password_hash="hash",  # pragma: allowlist secret
    )
    user.assembly_roles.append(UserAssemblyRole(user_id=user.id, assembly_id=assembly.id, role=role))
    uow.users.add(user)
    return user


def add_question(
    uow: FakeUnitOfWork, assembly: Assembly, key: str, field_type: FieldType = FieldType.TEXT, **kwargs: Any
) -> RespondentFieldDefinition:
    definition = RespondentFieldDefinition(
        assembly_id=assembly.id, field_key=key, label=key.capitalize(), sort_order=10, field_type=field_type, **kwargs
    )
    uow.respondent_field_definitions.add(definition)
    return definition


def add_project(uow: FakeUnitOfWork, *, questions: bool = True) -> Assembly:
    """A project with postcode, line1 and line2 questions."""
    assembly = Assembly(title=f"Project {uuid.uuid4().hex[:6]}", number_to_select=30)
    uow.assemblies.add(assembly)
    if questions:
        for key in ("postcode", "line1", "line2"):
            add_question(uow, assembly, key)
    return assembly


def configure(assembly: Assembly, *, enabled: bool = False) -> AddressCheckSettings:
    assembly.address_check = AddressCheckSettings(
        assembly_id=assembly.id,
        enabled=enabled,
        postcode_field_key="postcode",
        address_line_field_keys=["line1", "line2"],
    )
    return assembly.address_check


def add_invited(uow: FakeUnitOfWork, assembly: Assembly, *lines: str, postcode: str = POSTCODE) -> InvitedAddress:
    address = InvitedAddress(assembly_id=assembly.id, postcode=postcode, lines=list(lines))
    uow.invited_addresses.add(address)
    return address


def add_respondent(
    uow: FakeUnitOfWork,
    assembly: Assembly,
    line1: str,
    postcode: str = POSTCODE,
    status: RespondentStatus = RespondentStatus.POOL,
    **kwargs: Any,
) -> Respondent:
    respondent = Respondent(
        assembly_id=assembly.id,
        external_id=f"R-{uuid.uuid4().hex[:8]}",
        selection_status=status,
        attributes={"postcode": postcode, "line1": line1, "line2": ""},
        **kwargs,
    )
    uow.respondents.add(respondent)
    return respondent
