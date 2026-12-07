"""ABOUTME: Unit tests for the handlers of RegistrationQuestionsChanged
ABOUTME: Stamping when the questions changed, and the order the application's handlers run in"""

import pytest

from opendlp.domain.assembly import Assembly
from opendlp.domain.events import RegistrationQuestionsChanged
from opendlp.service_layer import form_order, handlers
from tests.fakes import FakeUnitOfWork


@pytest.fixture
def uow():
    with FakeUnitOfWork() as entered:
        yield entered


@pytest.fixture
def assembly(uow) -> Assembly:
    project = Assembly(title="Test Assembly", number_to_select=40)
    uow.assemblies.add(project)
    return project


class TestMarkQuestionsChanged:
    def test_stamps_the_assembly(self, uow, assembly):
        """The "form is behind" warning compares the form against this stamp."""
        form_order.mark_questions_changed(RegistrationQuestionsChanged(assembly.id), uow)

        assert uow.assemblies.get(assembly.id).questions_updated_at is not None

    def test_a_missing_assembly_is_ignored(self, uow):
        other = Assembly(title="Not stored")

        form_order.mark_questions_changed(RegistrationQuestionsChanged(other.id), uow)


class TestRegistration:
    def test_the_stamp_runs_first(self, task_runner):
        """Stamping before regenerating leaves a regenerated form no older than the questions."""
        registered = handlers.build_event_handlers(task_runner)[RegistrationQuestionsChanged]

        assert registered[0] is form_order.mark_questions_changed

    def test_recording_the_event_with_the_application_handlers_stamps_the_assembly(self, task_runner):
        with FakeUnitOfWork(event_handlers=handlers.build_event_handlers(task_runner)) as uow:
            assembly = Assembly(title="Test Assembly")
            uow.assemblies.add(assembly)

            uow.record(RegistrationQuestionsChanged(assembly.id))

            assert uow.assemblies.get(assembly.id).questions_updated_at is not None
