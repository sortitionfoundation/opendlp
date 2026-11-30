"""ABOUTME: Fails the build when the code breaks the architecture's rules: UnitOfWork contexts, layering, run logs
ABOUTME: Only entrypoints open `with uow:`, inner layers never import outer ones, and run logs are appended in SQL"""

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
LAYERING_ALLOWED: frozenset[tuple[str, str]] = frozenset({
    # AssemblyGSheet.to_data_source() picks the CSV test data source through
    # bootstrap. See docs/agent/future_work/domain_imports_bootstrap.md.
    ("domain/assembly.py", "opendlp.bootstrap"),
})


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

    if offenders:
        print(f"\n{len(offenders)} function(s) open a context they were handed.")
    if violations:
        print(f"\n{len(violations)} import(s) break the layering. See docs/architecture.md.")
    if log_writes:
        print(f"\n{len(log_writes)} write(s) to a run's log list. See docs/background_tasks.md.")
    return 1 if offenders or violations or log_writes else 0


if __name__ == "__main__":
    sys.exit(main())
