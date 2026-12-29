"""ABOUTME: Integration test that the project lists cost the same number of queries however many projects they show
ABOUTME: Counts the SQL statements list_your_projects sends to a real database for one card and for several"""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import event

from opendlp.domain.assembly import Assembly, AssemblyGSheet
from opendlp.domain.registration_page import RegistrationPage, RegistrationPageStatus
from opendlp.domain.users import User, UserAssemblyRole
from opendlp.domain.value_objects import AssemblyRole, GlobalRole
from opendlp.service_layer.project_listing import list_your_projects
from opendlp.service_layer.unit_of_work import SqlAlchemyUnitOfWork

GSHEET_URL = "https://docs.google.com/spreadsheets/d/1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgVE2upms/edit"


@contextmanager
def _counting(engine) -> Iterator[list[str]]:
    statements: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany) -> None:
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", record)


def _user_with_projects(session_factory, email: str, how_many: int):
    with SqlAlchemyUnitOfWork(session_factory) as uow:
        user = User(email=email, global_role=GlobalRole.USER, password_hash="hash")  # pragma: allowlist secret
        for n in range(how_many):
            assembly = Assembly(title=f"{email} project {n}")
            uow.assemblies.add(assembly)
            user.assembly_roles.append(
                UserAssemblyRole(user_id=user.id, assembly_id=assembly.id, role=AssemblyRole.ASSEMBLY_MANAGER)
            )
            uow.registration_pages.add(
                RegistrationPage(
                    assembly_id=assembly.id, url_slug=f"p{n}-{user.id.hex[:6]}", status=RegistrationPageStatus.PUBLISHED
                )
            )
            if n % 2:
                uow.assembly_gsheets.add(AssemblyGSheet(assembly_id=assembly.id, url=GSHEET_URL))
        uow.users.add(user)
        uow.commit()
        return user.id


def _statements_for_cards(engine, session_factory, user_id) -> tuple[int, int]:
    with SqlAlchemyUnitOfWork(session_factory) as uow, _counting(engine) as statements:
        cards = list_your_projects(uow, user_id)
    return len(cards), len(statements)


def test_your_projects_costs_the_same_however_many_cards(postgres_engine, postgres_session_factory) -> None:
    one = _user_with_projects(postgres_session_factory, "one@cards.test", 1)
    five = _user_with_projects(postgres_session_factory, "five@cards.test", 5)

    one_cards, one_statements = _statements_for_cards(postgres_engine, postgres_session_factory, one)
    five_cards, five_statements = _statements_for_cards(postgres_engine, postgres_session_factory, five)

    assert (one_cards, five_cards) == (1, 5)
    assert five_statements == one_statements
