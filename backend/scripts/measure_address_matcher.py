"""ABOUTME: Measures the address matcher against a spreadsheet where people have already done the check
ABOUTME: Reads two tabs of a Google Sheet, runs the matcher and prints counts and row numbers - never an address

Run it as:

    uv run python -m scripts.measure_address_matcher \\
        --sheet-url https://docs.google.com/spreadsheets/d/... \\
        --respondents-tab Respondents --invited-tab "UK Delivery Addresses" \\
        --postcode-col F --line-col C --line-col D --final-col AE --option 4 --option 0

Each --option is one of the sets of rules in MATCH_OPTIONS. DEFAULT_OPTION is
the one in use, and the report on any other says which respondents it moves.

To look at respondents without scrolling around the sheet, add

    --review-file scratchpad/review.txt --review-rows 110 127

For each row the file shows what was typed, what each set of rules said, and
the invited addresses at that postcode. Without --review-rows it covers every
respondent given a CHECK or marked BAD. The file holds people's addresses, so
keep it out of git, do not share it, and delete it when you have finished.

The columns of the respondents tab are named by their letters, as two can have
the same heading. Its first row is taken as headings, and a row with nothing in
the postcode and address columns is left out. Cells are read as they are shown,
so a formula gives its result.
The invited tab is read in the upload format: the postcode in the first column
and the address lines after it. The sheet is only read, and nothing is saved but
the review file.
"""

import argparse
import json
import sys
import uuid
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from itertools import product
from pathlib import Path

import gspread
from gspread.exceptions import APIError, SpreadsheetNotFound, WorksheetNotFound
from gspread.utils import column_letter_to_index
from sortition_algorithms import make_gsheet_client

from opendlp import config
from opendlp.domain.address_check import (
    AddressCheckCalc,
    AddressCheckReason,
    InviteRow,
    InviteTable,
    postcode_key,
    read_invite_table,
)
from opendlp.domain.address_matching import (
    DEFAULT_OPTION,
    DEFAULT_RULES,
    MATCH_OPTIONS,
    Candidate,
    EnteredAddress,
    ListedAddress,
    MatchResult,
    MatchRules,
    NumberRule,
    PreparedAddresses,
    check_address,
    suggest_addresses,
)

REQUEST_TIMEOUT_SECONDS = 60
REVIEW_SUGGESTIONS = 5


@dataclass(frozen=True)
class MeasureColumns:
    """The letters of the respondents tab's columns the measurement reads. The last two may be empty."""

    postcode: str
    lines: tuple[str, ...]
    formula: str = ""
    final: str = ""

    def named(self) -> tuple[str, ...]:
        return tuple(letter for letter in (self.postcode, *self.lines, self.formula, self.final) if letter)


@dataclass
class MeasureReport:
    respondents: int = 0
    matcher_ok: int = 0
    matcher_check: int = 0
    rows_by_reason: dict[AddressCheckReason, list[int]] = field(default_factory=dict)
    postcode_not_on_list_with_a_suggestion: int = 0
    formula_check: int = 0
    formula_check_matcher_ok: int = 0
    formula_ok_matcher_check: int = 0
    bad_rows: set[int] = field(default_factory=set)
    human_ok_matcher_check: int = 0
    ok_rows: set[int] = field(default_factory=set)


class MeasureError(Exception):
    """Something the person running the script can put right, said without a traceback."""


def _is(value: str, word: str) -> bool:
    return value.strip().upper() == word


def _listed(invited: Sequence[InviteRow]) -> list[ListedAddress]:
    return [ListedAddress(invited_address_id=uuid.uuid4(), postcode=row.postcode, lines=row.lines) for row in invited]


def _group_by_postcode(addresses: Iterable[ListedAddress]) -> dict[str, list[ListedAddress]]:
    grouped: dict[str, list[ListedAddress]] = {}
    for address in addresses:
        if address.postcode:
            grouped.setdefault(postcode_key(address.postcode), []).append(address)
    return grouped


def _entered(row: Mapping[str, str], columns: MeasureColumns) -> EnteredAddress:
    return EnteredAddress(
        postcode=row.get(columns.postcode, ""), lines=tuple(row.get(line, "") for line in columns.lines)
    )


def measure(
    respondents: Mapping[int, dict[str, str]],
    invited: Sequence[InviteRow],
    columns: MeasureColumns,
    rules: MatchRules,
) -> MeasureReport:
    """Run the matcher over every respondent and count what it said against what the sheet says.

    `respondents` is keyed by row number in the sheet, so that the report can say which row to look at.
    """
    addresses = _listed(invited)
    listed = PreparedAddresses(addresses, rules)
    by_postcode = {key: PreparedAddresses(group, rules) for key, group in _group_by_postcode(addresses).items()}

    report = MeasureReport()
    for number, row in respondents.items():
        entered = _entered(row, columns)
        result = check_address(entered, by_postcode.get(postcode_key(entered.postcode), []), rules)
        is_ok = result.calc is AddressCheckCalc.OK
        report.respondents += 1
        report.matcher_ok += is_ok
        report.matcher_check += not is_ok
        if is_ok:
            report.ok_rows.add(number)
        else:
            report.rows_by_reason.setdefault(result.reason, []).append(number)
        if result.reason is AddressCheckReason.POSTCODE_NOT_ON_LIST and suggest_addresses(entered, listed, rules, 1):
            report.postcode_not_on_list_with_a_suggestion += 1
        _count_against_the_sheet(report, number, row, columns, is_ok)
    return report


def _count_against_the_sheet(
    report: MeasureReport, number: int, row: dict[str, str], columns: MeasureColumns, is_ok: bool
) -> None:
    if columns.formula:
        formula = row.get(columns.formula, "")
        if _is(formula, "CHECK"):
            report.formula_check += 1
            report.formula_check_matcher_ok += is_ok
        elif _is(formula, "OK"):
            report.formula_ok_matcher_check += not is_ok
    if columns.final:
        final = row.get(columns.final, "")
        if _is(final, "BAD"):
            report.bad_rows.add(number)
        elif _is(final, "OK"):
            report.human_ok_matcher_check += not is_ok


def _listing(rows: Iterable[int], bad_rows: set[int]) -> str:
    """Row numbers, with the ones a person marked BAD saying so."""
    return ", ".join(f"{row} BAD" if row in bad_rows else str(row) for row in sorted(rows))


def _with_rows(line: str, rows: Iterable[int], bad_rows: set[int]) -> list[str]:
    """A line ending in how many rows there are, and under it which ones."""
    rows = list(rows)
    indent = " " * (len(line) - len(line.lstrip()) + 2)
    return [f"{line}{len(rows)}", *([f"{indent}rows {_listing(rows, bad_rows)}"] if rows else [])]


def format_report(
    report: MeasureReport,
    columns: MeasureColumns,
    rules: MatchRules,
    *,
    option: int = DEFAULT_OPTION,
    in_use: MeasureReport | None = None,
) -> str:
    """The report as text. Counts and row numbers only, so it can be pasted anywhere.

    `in_use` is the same respondents measured with the rules in use, to count
    the ones these rules move.
    """
    heading = (
        f"Option {option}: numbers {rules.number_rule.value}, words {rules.word_threshold}, "
        f"named houses {rules.no_number_threshold}"
    )
    lines = [
        heading,
        f"  Respondents                                  {report.respondents}",
        f"  Matcher says OK                              {report.matcher_ok}",
        f"  Matcher says CHECK                           {report.matcher_check}",
    ]
    bad = report.bad_rows
    for reason in AddressCheckReason:
        if reason in report.rows_by_reason:
            lines += _with_rows(f"    {reason.value:<43}", report.rows_by_reason[reason], bad)
    if in_use is not None:
        lines += [
            *_with_rows("  Moved from OK to CHECK by these rules        ", in_use.ok_rows - report.ok_rows, bad),
            *_with_rows("  Moved from CHECK to OK by these rules        ", report.ok_rows - in_use.ok_rows, bad),
        ]
    lines.append(f"  Postcode not on list, a suggestion found     {report.postcode_not_on_list_with_a_suggestion}")
    if columns.formula:
        lines += [
            f"  Formula said CHECK                           {report.formula_check}",
            f"    of which the matcher says OK               {report.formula_check_matcher_ok}",
            f"  Formula said ok, the matcher says CHECK      {report.formula_ok_matcher_check}",
        ]
    if columns.final:
        lines += [
            f"  Marked BAD by a person                       {len(bad)}",
            *_with_rows("    of which the matcher says OK (must be 0)   ", bad & report.ok_rows, bad),
            f"  Marked ok by a person, the matcher says CHECK {report.human_ok_matcher_check}",
        ]
    return "\n".join(lines)


def rows_to_review(reports: Iterable[MeasureReport]) -> list[int]:
    """The respondents given a CHECK by any of the sets of rules, and those a person marked BAD."""
    rows: set[int] = set()
    for report in reports:
        rows |= report.bad_rows.union(*report.rows_by_reason.values())
    return sorted(rows)


def _address_text(lines: Iterable[str], postcode: str) -> str:
    return " | ".join(part.strip() for part in (*lines, postcode) if part.strip()) or "(nothing)"


def _candidate_line(candidate: Candidate) -> str:
    numbers = "same numbers" if candidate.numbers_match else "other numbers"
    return f"    {_address_text(candidate.lines, candidate.postcode)}  [{numbers}, words {candidate.word_score}]"


def _verdict_line(name: str, result: MatchResult) -> str:
    if result.calc is not AddressCheckCalc.OK:
        return f"  {name}: CHECK, {result.reason.value}"
    matched = next(found for found in result.candidates if found.invited_address_id == result.matched_id)
    return f"  {name}: OK, matched {_address_text(matched.lines, matched.postcode)}"


def format_review(
    respondents: Mapping[int, dict[str, str]],
    invited: Sequence[InviteRow],
    columns: MeasureColumns,
    rule_sets: Mapping[str, MatchRules],
    rows: Iterable[int],
) -> str:
    """What was typed in each of these rows, beside the invited addresses at that postcode.

    This holds people's addresses, unlike `format_report`. The addresses are in
    the order the first set of rules ranks them, with its scores.
    """
    addresses = _listed(invited)
    by_postcode = _group_by_postcode(addresses)
    first_rules = next(iter(rule_sets.values()))
    listed = PreparedAddresses(addresses, first_rules)
    entries = []
    for number in rows:
        if number not in respondents:
            entries.append(f"Row {number}\n  No respondent with an address in this row.")
            continue
        row = respondents[number]
        entered = _entered(row, columns)
        group = by_postcode.get(postcode_key(entered.postcode), [])
        results = {name: check_address(entered, group, rules) for name, rules in rule_sets.items()}
        lines = [f"Row {number}", f"  Typed: {_address_text(entered.lines, entered.postcode)}"]
        if columns.formula:
            lines.append(f"  Formula: {row.get(columns.formula, '').strip() or '(blank)'}")
        if columns.final:
            lines.append(f"  Person: {row.get(columns.final, '').strip() or '(blank)'}")
        lines += [_verdict_line(name, result) for name, result in results.items()]
        lines.append(f"  Invited at this postcode: {len(group)}")
        ranked = next(iter(results.values())).candidates
        if ranked:
            lines += [_candidate_line(candidate) for candidate in ranked]
        else:
            lines += [f"    {_address_text(address.lines, address.postcode)}" for address in group]
        if not group:
            suggestions = suggest_addresses(entered, listed, first_rules, REVIEW_SUGGESTIONS)
            lines.append(f"  Most alike at other postcodes: {len(suggestions) or 'none found'}")
            lines += [_candidate_line(candidate) for candidate in suggestions]
        entries.append("\n".join(lines))
    return "\n\n".join(entries) + "\n"


def _write_review(path: Path, text: str) -> None:
    """Save the review so that only the person running the script can read it."""
    try:
        path.touch(mode=0o600)
        path.chmod(0o600)
        path.write_text(text, encoding="utf-8")
    except OSError as error:
        raise MeasureError(f"Could not write the review file {path}: {error.strerror}.") from error


def _column_index(letter: str) -> int:
    """The position in a row of the column with this letter: A is 0."""
    name = letter.strip()
    if not (name.isascii() and name.isalpha()):
        raise MeasureError(f"{letter!r} is not a column letter. Use letters such as A, AE or BC.")
    return column_letter_to_index(name) - 1


def column_headings(values: Sequence[Sequence[str]], columns: MeasureColumns) -> list[tuple[str, str]]:
    """Each column letter with its heading, so that whoever runs the script can see they are the right ones."""
    if not values:
        raise MeasureError("The respondents tab is empty.")
    headings = []
    for letter in columns.named():
        index = _column_index(letter)
        if index >= len(values[0]):
            raise MeasureError(f"The respondents tab has no column {letter}.")
        headings.append((letter, str(values[0][index]).strip()))
    return headings


def rows_by_letter(values: Sequence[Sequence[str]], columns: MeasureColumns) -> dict[int, dict[str, str]]:
    """Each respondent's cells by column letter, under their row number in the sheet.

    Rows with no postcode or address are left out.
    """
    positions = {letter: _column_index(letter) for letter in columns.named()}
    rows = {
        number: {letter: str(row[index]) if index < len(row) else "" for letter, index in positions.items()}
        for number, row in enumerate(values[1:], start=2)
    }
    needed = (columns.postcode, *columns.lines)
    return {number: row for number, row in rows.items() if any(row[letter].strip() for letter in needed)}


def _service_account_email(credentials: Path) -> str:
    try:
        return str(json.loads(credentials.read_text()).get("client_email", ""))
    except OSError, ValueError:
        return ""


def read_tabs(sheet_url: str, tabs: Sequence[str], credentials: Path) -> list[list[list[str]]]:
    """Every cell of each named tab. Read-only."""
    if not credentials.is_file():
        raise MeasureError(f"No service account file at {credentials}. Pass --credentials.")
    email = _service_account_email(credentials)
    try:
        client = make_gsheet_client(
            credentials, request_timeout=REQUEST_TIMEOUT_SECONDS, http_client=gspread.HTTPClient
        )
        spreadsheet = client.open_by_url(sheet_url)
        return [spreadsheet.worksheet(tab).get_all_values() for tab in tabs]
    except WorksheetNotFound as error:
        raise MeasureError(f"The spreadsheet has no tab called {error}.") from error
    except (PermissionError, SpreadsheetNotFound, APIError) as error:
        raise MeasureError(
            f"Could not open the spreadsheet. Share it (view only is enough) with the service account {email}."
        ) from error


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sheet-url", required=True)
    parser.add_argument("--respondents-tab", required=True)
    parser.add_argument("--invited-tab", required=True)
    parser.add_argument("--postcode-col", required=True, help="letter of the respondents' postcode column, such as AE")
    parser.add_argument("--line-col", action="append", required=True, help="letter of an address line; repeat it")
    parser.add_argument("--formula-col", default="", help="letter of the column holding the formula's ok/CHECK")
    parser.add_argument("--final-col", default="", help="letter of the column holding the reviewed ok/CHECK/BAD")
    parser.add_argument("--credentials", type=Path, default=None, help="service account file (GOOGLE_AUTH_JSON_PATH)")
    parser.add_argument("--word-threshold", type=int, action="append", help="repeat to compare several")
    parser.add_argument("--no-number-threshold", type=int, default=MatchRules().no_number_threshold)
    parser.add_argument(
        "--number-rule",
        action="append",
        choices=[rule.value for rule in NumberRule],
        help="instead of the option's own; repeat it",
    )
    parser.add_argument(
        "--option",
        type=int,
        action="append",
        choices=sorted(MATCH_OPTIONS),
        help=f"a set of rules from MATCH_OPTIONS; {DEFAULT_OPTION} is in use; repeat to compare several",
    )
    parser.add_argument("--review-file", type=Path, default=None, help="write the addresses to look at to this file")
    parser.add_argument(
        "--review-rows", type=int, nargs="+", default=[], help="only these rows of the sheet in the review file"
    )
    return parser


def _rule_sets(args: argparse.Namespace) -> list[tuple[int, MatchRules]]:
    """Every combination of rules asked for, with the number of the option each is based on."""
    thresholds = args.word_threshold or [MatchRules().word_threshold]
    number_rules = [NumberRule(value) for value in args.number_rule or []]
    return [
        (
            option,
            replace(
                MATCH_OPTIONS[option],
                word_threshold=threshold,
                no_number_threshold=args.no_number_threshold,
                number_rule=number_rule,
            ),
        )
        for option in args.option or [DEFAULT_OPTION]
        for number_rule, threshold in product(number_rules or [MATCH_OPTIONS[option].number_rule], thresholds)
    ]


def run(
    args: argparse.Namespace,
    respondents: Mapping[int, dict[str, str]],
    invited: InviteTable,
    columns: MeasureColumns,
) -> None:
    """Print the report on each set of rules, and write the review file if one was asked for."""
    in_use = measure(respondents, invited.rows, columns, DEFAULT_RULES)
    rule_sets = _rule_sets(args)
    reports = []
    for option, rules in rule_sets:
        print()
        if rules == DEFAULT_RULES:
            reports.append(in_use)
            print(format_report(in_use, columns, rules))
        else:
            report = measure(respondents, invited.rows, columns, rules)
            reports.append(report)
            print(format_report(report, columns, rules, option=option, in_use=in_use))
    if args.review_file:
        names = {
            f"Option {option}, numbers {rules.number_rule.value}, words {rules.word_threshold}": rules
            for option, rules in rule_sets
        }
        rows = args.review_rows or rows_to_review(reports)
        _write_review(args.review_file, format_review(respondents, invited.rows, columns, names, rows))
        print()
        print(f"Wrote {len(rows)} rows to {args.review_file}. It holds people's addresses: delete it when done.")


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.review_rows and not args.review_file:
        parser.error("--review-rows needs --review-file")
    columns = MeasureColumns(
        postcode=args.postcode_col, lines=tuple(args.line_col), formula=args.formula_col, final=args.final_col
    )
    try:
        respondent_values, invited_values = read_tabs(
            args.sheet_url,
            [args.respondents_tab, args.invited_tab],
            args.credentials or config.get_google_auth_json_path(),
        )
        headings = column_headings(respondent_values, columns)
        respondents = rows_by_letter(respondent_values, columns)
    except MeasureError as error:
        print(error, file=sys.stderr)
        return 1
    for letter, heading in headings:
        print(f"Column {letter}: {heading or '(no heading)'}")
    print(f"Rows left out, no postcode or address: {len(respondent_values) - 1 - len(respondents)}")
    invited = read_invite_table(invited_values)
    print(f"Invited addresses read: {len(invited.rows)} at {invited.distinct_postcodes} postcodes")
    if invited.heading_skipped:
        print("The first row of the invited tab looked like a heading and was left out.")

    try:
        run(args, respondents, invited, columns)
    except MeasureError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
