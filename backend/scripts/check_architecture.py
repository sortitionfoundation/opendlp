"""ABOUTME: Fails the build when the code breaks the architecture's rules: UoW contexts, layering, run logs, roles
ABOUTME: Only entrypoints open `with uow:`, layers import downwards, logs append in SQL, and code asks permissions"""

import argparse
import ast
import pathlib
import sys

#: The convention: only entrypoints open `with uow:`. Everything handed a
#: UnitOfWork assumes an open context. See docs/architecture.md.
DEFAULT_ROOT = pathlib.Path(__file__).resolve().parent.parent / "src" / "opendlp"

# Known blind spots, both of which under-report rather than over-report:
#  - only a context expression spelled exactly `uow` is recognised, so a
#    differently named UnitOfWork parameter is missed;
#  - a function that hands its `uow` to a callee that opens a context is not an
#    offender here, even though the nesting is the same problem.


def _takes_uow(func: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    args = func.args
    return "uow" in [arg.arg for arg in (*args.posonlyargs, *args.args, *args.kwonlyargs)]


def _opens_own_context(func: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return any(
        isinstance(node, ast.With | ast.AsyncWith)
        and any(isinstance(item.context_expr, ast.Name) and item.context_expr.id == "uow" for item in node.items)
        for node in ast.walk(func)
    )


def find_self_managing(root: pathlib.Path) -> set[str]:
    """Return `<path>::<function>` for every function under root that opens its own context."""
    offenders = set()
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
                and _takes_uow(node)
                and _opens_own_context(node)
            ):
                offenders.add(f"{path.relative_to(root).as_posix()}::{node.name}")
    return offenders


#: Layering: what each inner package may not import. The domain is the bottom
#: of the graph and the service layer sits on it; both are reached *from* the
#: entrypoints, never the other way round. Bootstrap wires adapters together,
#: so the domain must not reach it either. Imports inside functions count: a
#: deferred import hides a cycle, it does not remove the dependency.
FORBIDDEN_IMPORTS: dict[str, tuple[str, ...]] = {
    "domain": ("opendlp.entrypoints", "opendlp.bootstrap"),
    "service_layer": ("opendlp.entrypoints",),
}

#: Known exceptions, as (path under the root, forbidden module). Each needs a
#: note in docs/agent/future_work/ saying how it should go away.
LAYERING_ALLOWED: frozenset[tuple[str, str]] = frozenset()


def _import_statements(tree: ast.Module) -> list[tuple[int, list[str]]]:
    """Every import statement anywhere in the tree, as its line and the modules it may be naming.

    ``from opendlp import bootstrap`` may name ``opendlp.bootstrap`` as well as
    ``opendlp``, so both are candidates, and a submodule imported by name is
    caught. Relative imports stay within their own package and are skipped.
    """
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend((node.lineno, [alias.name]) for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            found.append((node.lineno, [node.module, *(f"{node.module}.{alias.name}" for alias in node.names)]))
    return found


def _is_within(module: str, package: str) -> bool:
    return module == package or module.startswith(f"{package}.")


def find_layering_violations(root: pathlib.Path) -> set[str]:
    """Return `<path>:<line>: imports <module>` for every forbidden import statement under root."""
    violations = set()
    for layer, forbidden in FORBIDDEN_IMPORTS.items():
        layer_root = root / layer
        if not layer_root.is_dir():
            continue
        for path in sorted(layer_root.rglob("*.py")):
            relative = path.relative_to(root).as_posix()
            for lineno, candidates in _import_statements(ast.parse(path.read_text())):
                hit = next(
                    (
                        module
                        for module in candidates
                        for package in forbidden
                        if _is_within(module, package) and (relative, package) not in LAYERING_ALLOWED
                    ),
                    None,
                )
                if hit:
                    violations.add(f"{relative}:{lineno}: imports {hit}")
    return violations


#: A run's log is appended in SQL by the repository's append_log, never by
#: changing the list on a record: written back, the list overwrites whatever
#: another writer appended since it was read. See docs/background_tasks.md.
LOG_LIST_WRITERS_ALLOWED: frozenset[str] = frozenset({"adapters/sql_repository.py"})


def _writes_log_list(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in ("append", "extend")
        and isinstance(node.func.value, ast.Attribute)
        and node.func.value.attr == "log_messages"
    )


def find_log_list_writes(root: pathlib.Path) -> set[str]:
    """Return `<path>:<line>: writes to log_messages` for every append or extend of a record's log list."""
    writes = set()
    for path in sorted(root.rglob("*.py")):
        relative = path.relative_to(root).as_posix()
        if relative in LOG_LIST_WRITERS_ALLOWED:
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if _writes_log_list(node):
                writes.add(f"{relative}:{node.lineno}: writes to log_messages")
    return writes


#: Code asks a permission, never a role: comparing a user's global role, or an
#: assembly role, decides who may do what somewhere the permission tables
#: cannot see. See docs/roles-and-permissions.md. A comparison that is about
#: the role as data - a filter, a count, a change - is listed here with why,
#: as `<path>::<function>`, or `<path>` for the whole file.
#:
#: The permission modules themselves are not listed: the grant tables and the
#: resolver look roles up, they never compare them, so a shortcut such as
#: `if user.global_role == GlobalRole.ADMIN: return True` in the resolver is
#: reported like anywhere else.
#:
#: The check reads the syntax of a comparison, so it is a guard against the
#: usual spelling, not a proof. It does not see a comparison against a role's
#: string value (`user.global_role.value == "admin"`), a `match` on a role, a
#: tuple of roles held in a variable (`role.role in MANAGERS`), a dict keyed on
#: roles, an enum imported under another name, or a template. A function entry
#: is matched by name alone, so it excuses a function of that name anywhere in
#: the file.
ROLE_COMPARISONS_ALLOWED: dict[str, str] = {
    "adapters/sql_repository.py::filter": "lists users with a given role",
    "adapters/sql_repository.py::filter_paginated": "lists users with a given role",
    "entrypoints/cli/invites.py::list_invites_cmd": "lists invites for a given role",
    "service_layer/user_service.py::update_user": "notices a change of role",
    "service_layer/user_service.py::get_user_stats": "counts users by role",
    "service_layer/user_service.py::grant_user_assembly_role": "the last-manager rule: a project keeps a manager",
    "service_layer/user_service.py::sole_assembly_manager_id": "the last-manager rule: a project keeps a manager",
}

_COMPARISON_OPS = (ast.Eq, ast.NotEq, ast.In, ast.NotIn, ast.Is, ast.IsNot)
_ROLE_ENUMS = ("GlobalRole", "AssemblyRole")


def _names_a_role(node: ast.expr) -> bool:
    if isinstance(node, ast.Attribute):
        if node.attr == "global_role":
            return True
        if isinstance(node.value, ast.Name) and node.value.id in _ROLE_ENUMS:
            return True
    if isinstance(node, ast.Tuple | ast.List | ast.Set):
        return any(_names_a_role(element) for element in node.elts)
    return False


def _compares_a_role(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Compare)
        and any(isinstance(op, _COMPARISON_OPS) for op in node.ops)
        and any(_names_a_role(operand) for operand in (node.left, *node.comparators))
    )


def _role_comparisons_in(tree: ast.AST, function: str) -> list[tuple[str, int]]:
    """Each role comparison under tree, with the innermost function it sits in."""
    found = []
    for child in ast.iter_child_nodes(tree):
        inner = child.name if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef) else function
        if _compares_a_role(child):
            found.append((inner, child.lineno))
        found.extend(_role_comparisons_in(child, inner))
    return found


def find_role_comparisons(root: pathlib.Path) -> set[str]:
    """Return `<path>:<line>: compares a role in <function>` for every role comparison not allowed."""
    comparisons = set()
    for path in sorted(root.rglob("*.py")):
        relative = path.relative_to(root).as_posix()
        if relative in ROLE_COMPARISONS_ALLOWED:
            continue
        for function, lineno in _role_comparisons_in(ast.parse(path.read_text()), "<module>"):
            if f"{relative}::{function}" not in ROLE_COMPARISONS_ALLOWED:
                comparisons.add(f"{relative}:{lineno}: compares a role in {function}")
    return comparisons


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", nargs="?", default=str(DEFAULT_ROOT), help="directory to scan")
    args = parser.parse_args(argv)
    root = pathlib.Path(args.root)

    offenders = sorted(find_self_managing(root))
    for name in offenders:
        print(f"{name}: takes a UnitOfWork and opens its own `with uow:`. Let the caller manage the context.")

    violations = sorted(find_layering_violations(root))
    for violation in violations:
        print(f"{violation}: the domain and service layer must not depend on the layers above them.")

    log_writes = sorted(find_log_list_writes(root))
    for write in log_writes:
        print(f"{write}: use uow.selection_run_records.append_log(task_id, ...) instead.")

    role_comparisons = sorted(find_role_comparisons(root))
    for comparison in role_comparisons:
        print(f"{comparison}: ask a permission (has_project_permission, has_global_permission) instead.")

    if offenders:
        print(f"\n{len(offenders)} function(s) open a context they were handed.")
    if violations:
        print(f"\n{len(violations)} import(s) break the layering. See docs/architecture.md.")
    if log_writes:
        print(f"\n{len(log_writes)} write(s) to a run's log list. See docs/background_tasks.md.")
    if role_comparisons:
        print(f"\n{len(role_comparisons)} role comparison(s). See docs/roles-and-permissions.md.")
    return 1 if offenders or violations or log_writes or role_comparisons else 0


if __name__ == "__main__":
    sys.exit(main())
