"""ABOUTME: Component tests for the email sent when someone is given a role on a project
ABOUTME: Renders the real templates and checks each role is described in its own words"""

import pytest

from opendlp import bootstrap
from opendlp.domain.assembly import Assembly
from opendlp.domain.users import User
from opendlp.domain.value_objects import AssemblyRole, GlobalRole
from opendlp.service_layer.user_service import send_assembly_role_assigned_email
from tests.fakes import FakeEmailAdapter


def _send(app, role: AssemblyRole) -> dict:
    outbox = FakeEmailAdapter()
    user = User(
        email="someone@example.test",
        global_role=GlobalRole.USER,
        password_hash="hash",  # pragma: allowlist secret
    )
    assembly = Assembly(title="Observed", question="?", number_to_select=10)
    with app.test_request_context():
        assert send_assembly_role_assigned_email(
            outbox, bootstrap.get_template_renderer(app), bootstrap.get_url_generator(app), user, assembly, role
        )
    return outbox.sent[0]


@pytest.mark.parametrize("role", list(AssemblyRole))
def test_every_role_has_its_own_paragraph(app, role):
    """A role with no paragraph would send an email that never says what the role may do."""
    sent = _send(app, role)

    assert "you can" in sent["text_body"].lower()


def test_read_only_without_personal_data_is_told_it_sees_no_records(app):
    sent = _send(app, AssemblyRole.READ_ONLY_NO_PERSONAL_DATA)

    assert "Read Only (no personal data)" in sent["text_body"]
    assert "but not their records" in sent["text_body"]
    assert "but not their records" in sent["html_body"]
