"""ABOUTME: Tests for the architecture checker: the UnitOfWork convention, layering, run logs and role comparisons
ABOUTME: It fails the build on a context opened by the wrong code, an import against the layers, or a role compared"""

import pathlib

import pytest

from scripts import check_architecture
from scripts.check_architecture import (
    DEFAULT_ROOT,
    find_layering_violations,
    find_log_list_writes,
    find_role_comparisons,
    find_self_managing,
    main,
)

SELF_MANAGING = '''
def do_the_thing(uow, thing_id):
    """Opens its own context, which only an entrypoint may do."""
    with uow:
        uow.things.get(thing_id)
'''

CALLER_MANAGES = '''
def do_the_thing(uow, thing_id):
    """The caller is expected to manage the `uow` context (`with uow: ...`)."""
    return uow.things.get(thing_id)
'''

ENTRYPOINT = """
def a_route(thing_id):
    uow = bootstrap.get_flask_uow()
    with uow:
        return do_the_thing(uow, thing_id)
"""

NO_UOW = """
def unrelated(thing_id):
    with open(thing_id) as handle:
        return handle.read()
"""


def write_module(root: pathlib.Path, name: str, source: str) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source)


class TestFindSelfManaging:
    def test_reports_a_function_that_opens_its_own_context(self, tmp_path):
        write_module(tmp_path, "thing_service.py", SELF_MANAGING)

        assert find_self_managing(tmp_path) == {"thing_service.py::do_the_thing"}

    def test_ignores_a_function_that_expects_an_open_context(self, tmp_path):
        write_module(tmp_path, "thing_service.py", CALLER_MANAGES)

        assert find_self_managing(tmp_path) == set()

    def test_ignores_an_entrypoint_that_makes_its_own_unit_of_work(self, tmp_path):
        """The rule is about functions handed a UnitOfWork, not ones that build one."""
        write_module(tmp_path, "blueprints/things.py", ENTRYPOINT)

        assert find_self_managing(tmp_path) == set()

    def test_ignores_a_with_block_that_is_not_a_unit_of_work(self, tmp_path):
        write_module(tmp_path, "thing_service.py", NO_UOW)

        assert find_self_managing(tmp_path) == set()

    def test_reports_nested_modules(self, tmp_path):
        write_module(tmp_path, "pkg/thing_service.py", SELF_MANAGING)

        assert find_self_managing(tmp_path) == {"pkg/thing_service.py::do_the_thing"}


class TestFindLayeringViolations:
    @pytest.mark.parametrize(
        "source",
        [
            "from opendlp.entrypoints.celery import tasks\n",
            "import opendlp.entrypoints.celery.tasks\n",
            "from opendlp import entrypoints\n",
        ],
    )
    def test_the_service_layer_may_not_import_an_entrypoint(self, tmp_path, source):
        write_module(tmp_path, "service_layer/thing_service.py", source)

        (violation,) = find_layering_violations(tmp_path)
        assert violation.startswith("service_layer/thing_service.py:1: imports opendlp.entrypoints")

    def test_a_deferred_import_counts(self, tmp_path):
        """Deferring an import hides a cycle from Python; the dependency is still there."""
        write_module(
            tmp_path,
            "service_layer/thing_service.py",
            "def later():\n    from opendlp.entrypoints.celery import tasks  # noqa: PLC0415\n    return tasks\n",
        )

        assert find_layering_violations(tmp_path) == {
            "service_layer/thing_service.py:2: imports opendlp.entrypoints.celery"
        }

    @pytest.mark.parametrize(
        ("source", "imported"),
        [
            ("from opendlp import bootstrap\n", "opendlp.bootstrap"),
            ("from opendlp.bootstrap import x\n", "opendlp.bootstrap"),
        ],
    )
    def test_the_domain_may_not_import_bootstrap(self, tmp_path, source, imported):
        write_module(tmp_path, "domain/thing.py", source)

        assert find_layering_violations(tmp_path) == {f"domain/thing.py:1: imports {imported}"}

    def test_the_service_layer_may_import_bootstrap(self, tmp_path):
        write_module(tmp_path, "service_layer/thing_service.py", "from opendlp import bootstrap\n")

        assert find_layering_violations(tmp_path) == set()

    @pytest.mark.parametrize(
        "source",
        [
            "from opendlp.domain import events\n",
            "from opendlp.adapters.email import EmailAdapter\n",
            "from opendlp import config\n",
            "from .sibling import thing\n",
        ],
    )
    def test_imports_down_the_layers_are_fine(self, tmp_path, source):
        write_module(tmp_path, "service_layer/thing_service.py", source)

        assert find_layering_violations(tmp_path) == set()

    def test_the_entrypoints_may_import_anything(self, tmp_path):
        write_module(tmp_path, "entrypoints/blueprints/things.py", "from opendlp.entrypoints.celery import tasks\n")

        assert find_layering_violations(tmp_path) == set()

    def test_a_listed_exception_is_allowed(self, tmp_path, monkeypatch):
        monkeypatch.setattr(
            check_architecture, "LAYERING_ALLOWED", frozenset({("domain/thing.py", "opendlp.bootstrap")})
        )
        write_module(tmp_path, "domain/thing.py", "from opendlp.bootstrap import x\n")

        assert find_layering_violations(tmp_path) == set()


class TestFindLogListWrites:
    @pytest.mark.parametrize(
        "source",
        [
            'record.log_messages.append("done")\n',
            "run_record.log_messages.extend(messages)\n",
            'self.record.log_messages.append("done")\n',
        ],
    )
    def test_reports_a_write_to_the_log_list(self, tmp_path, source):
        write_module(tmp_path, "service_layer/thing_service.py", source)

        assert find_log_list_writes(tmp_path) == {"service_layer/thing_service.py:1: writes to log_messages"}

    def test_reading_the_log_is_fine(self, tmp_path):
        write_module(tmp_path, "service_layer/thing_service.py", "messages = list(record.log_messages)\n")

        assert find_log_list_writes(tmp_path) == set()

    def test_appending_to_another_list_is_fine(self, tmp_path):
        write_module(tmp_path, "service_layer/thing_service.py", "messages.append(record.log_messages[0])\n")

        assert find_log_list_writes(tmp_path) == set()

    def test_the_sql_repository_may(self, tmp_path):
        write_module(tmp_path, "adapters/sql_repository.py", 'record.log_messages.append("done")\n')

        assert find_log_list_writes(tmp_path) == set()


class TestFindRoleComparisons:
    @pytest.mark.parametrize(
        "source",
        [
            "def may_edit(user):\n    return user.global_role == GlobalRole.ADMIN\n",
            "def may_edit(user):\n    return user.global_role != GlobalRole.USER\n",
            "def may_edit(user):\n    return user.global_role in (GlobalRole.ADMIN, GlobalRole.ORGANISER)\n",
            "def may_edit(role):\n    return role.role is AssemblyRole.ASSEMBLY_MANAGER\n",
            "def may_edit(role):\n    return AssemblyRole.READ_ONLY != role.role\n",
        ],
    )
    def test_reports_a_role_comparison(self, tmp_path, source):
        write_module(tmp_path, "service_layer/thing_service.py", source)

        assert find_role_comparisons(tmp_path) == {"service_layer/thing_service.py:2: compares a role in may_edit"}

    def test_reports_one_at_module_level(self, tmp_path):
        write_module(tmp_path, "entrypoints/thing.py", "IS_ADMIN = current_user.global_role == GlobalRole.ADMIN\n")

        assert find_role_comparisons(tmp_path) == {"entrypoints/thing.py:1: compares a role in <module>"}

    @pytest.mark.parametrize(
        "source",
        [
            "def may_edit(user, assembly):\n    return has_project_permission(user, assembly, P.EDIT_TARGETS)\n",
            "def label(user):\n    return global_role_labels[user.global_role]\n",
            "def make(role):\n    return User(global_role=GlobalRole.ADMIN)\n",
            "def other(user):\n    return user.status == Status.ACTIVE\n",
        ],
    )
    def test_ignores_what_is_not_a_role_comparison(self, tmp_path, source):
        write_module(tmp_path, "service_layer/thing_service.py", source)

        assert find_role_comparisons(tmp_path) == set()

    def test_an_allowed_function_may(self, tmp_path, monkeypatch):
        monkeypatch.setattr(
            check_architecture, "ROLE_COMPARISONS_ALLOWED", {"service_layer/thing_service.py::count": "counts"}
        )
        write_module(
            tmp_path,
            "service_layer/thing_service.py",
            "def count(users):\n    return len([u for u in users if u.global_role == GlobalRole.ADMIN])\n"
            "def may_edit(user):\n    return user.global_role == GlobalRole.ADMIN\n",
        )

        assert find_role_comparisons(tmp_path) == {"service_layer/thing_service.py:4: compares a role in may_edit"}

    def test_an_allowed_file_may(self, tmp_path, monkeypatch):
        monkeypatch.setattr(check_architecture, "ROLE_COMPARISONS_ALLOWED", {"domain/permissions.py": "grants"})
        write_module(tmp_path, "domain/permissions.py", "ADMIN = role == GlobalRole.ADMIN\n")

        assert find_role_comparisons(tmp_path) == set()

    @pytest.mark.parametrize("path", ["domain/permissions.py", "service_layer/permissions.py"])
    def test_the_permission_modules_are_checked(self, tmp_path, path):
        """A role shortcut in the grants or the resolver would bypass the tables unseen."""
        write_module(tmp_path, path, "def granted(user):\n    return user.global_role == GlobalRole.ADMIN\n")

        assert find_role_comparisons(tmp_path) == {f"{path}:2: compares a role in granted"}

    def test_every_allowed_entry_names_a_real_file(self):
        """A stale allowance would quietly permit a new comparison in a file that came back."""
        for entry in check_architecture.ROLE_COMPARISONS_ALLOWED:
            assert (DEFAULT_ROOT / entry.split("::")[0]).is_file(), entry


class TestMain:
    def test_passes_when_nothing_opens_its_own_context(self, tmp_path):
        write_module(tmp_path, "thing_service.py", CALLER_MANAGES)

        assert main([str(tmp_path)]) == 0

    def test_fails_on_a_layering_violation(self, tmp_path, capsys):
        write_module(tmp_path, "service_layer/thing_service.py", "from opendlp.entrypoints import app\n")

        assert main([str(tmp_path)]) == 1
        assert "service_layer/thing_service.py:1: imports opendlp.entrypoints" in capsys.readouterr().out

    def test_fails_on_a_write_to_the_log_list(self, tmp_path, capsys):
        write_module(tmp_path, "entrypoints/tasks.py", 'record.log_messages.append("done")\n')

        assert main([str(tmp_path)]) == 1
        assert "entrypoints/tasks.py:1: writes to log_messages" in capsys.readouterr().out

    def test_fails_on_a_role_comparison(self, tmp_path, capsys):
        write_module(
            tmp_path, "entrypoints/thing.py", "def may(user):\n    return user.global_role == GlobalRole.ADMIN\n"
        )

        assert main([str(tmp_path)]) == 1
        assert "entrypoints/thing.py:2: compares a role in may" in capsys.readouterr().out

    def test_fails_on_an_offender(self, tmp_path, capsys):
        write_module(tmp_path, "thing_service.py", SELF_MANAGING)

        assert main([str(tmp_path)]) == 1
        assert "thing_service.py::do_the_thing" in capsys.readouterr().out


class TestTheRealCodebase:
    def test_the_repository_passes_its_own_check(self, capsys):
        exit_code = main([])
        captured = capsys.readouterr()

        assert exit_code == 0, captured.out

    def test_the_default_scan_covers_the_entrypoints_too(self):
        """An entrypoint helper handed a UnitOfWork is as much an offender as a service function."""
        assert (DEFAULT_ROOT / "entrypoints").is_dir()
        assert (DEFAULT_ROOT / "service_layer").is_dir()


@pytest.mark.parametrize("source", [SELF_MANAGING, CALLER_MANAGES, ENTRYPOINT, NO_UOW])
def test_every_sample_module_parses(source):
    compile(source, "<sample>", "exec")
