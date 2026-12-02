"""ABOUTME: Component tests for the email sent when someone is given a role on a project
ABOUTME: Renders the real templates and checks each role is described in its own words"""

import pytest

from opendlp import bootstrap
from opendlp.domain.assembly import Assembly
from opendlp.domain.users import User
from opendlp.domain.value_objects import (
    AssemblyRole,
    GlobalRole,
    assembly_role_email_headings,
    assembly_role_email_summaries,
    assembly_role_labels,
)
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
    summary = str(assembly_role_email_summaries[role])

    assert summary in sent["text_body"]
    assert str(assembly_role_email_headings[role]) in sent["html_body"]
    assert summary in sent["html_body"]


@pytest.mark.parametrize("role", list(AssemblyRole))
def test_the_role_is_named_by_its_label(app, role):
    """The paragraph says what the role may do, so naming it is enough."""
    sent = _send(app, role)

    assert f"Your role: {assembly_role_labels[role]}\n" in sent["text_body"]


def test_read_only_without_personal_data_is_told_it_sees_no_records(app):
    sent = _send(app, AssemblyRole.READ_ONLY_NO_PERSONAL_DATA)

    assert "Read Only (no personal data)" in sent["text_body"]
    assert "but not their records" in sent["text_body"]
    assert "but not their records" in sent["html_body"]
    assert "small groups" in sent["text_body"]
