"""ABOUTME: Component tests for the respondent status colours in the templates
ABOUTME: table_cell_status takes its dot and label from respondent_status_colours and respondent_status_labels"""

import pytest
from flask import Flask, render_template_string

from opendlp.domain.value_objects import RespondentStatus, respondent_status_colours, respondent_status_labels

_TABLE_IMPORT = '{% from "backoffice/components/table.html" import table_cell_status %}'


def _cell(app: Flask, status: object) -> str:
    with app.test_request_context():
        return render_template_string(_TABLE_IMPORT + "{{ table_cell_status(status) }}", status=status)


class TestTableCellStatus:
    @pytest.mark.parametrize("status", list(RespondentStatus))
    def test_a_status_member_gets_its_dot_and_label(self, app: Flask, status: RespondentStatus) -> None:
        cell = _cell(app, status)

        assert f"background-color: {respondent_status_colours[status].dot};" in cell
        assert f">{respondent_status_labels[status]}</span>" in cell

    @pytest.mark.parametrize(
        ("name", "status", "label"),
        [
            ("pool", RespondentStatus.POOL, "Pool"),
            ("selected", RespondentStatus.SELECTED, "Selected"),
            ("TEST_SUBMISSION", RespondentStatus.TEST_SUBMISSION, "Test submission"),
        ],
    )
    def test_a_status_by_name_is_looked_up(self, app: Flask, name: str, status: RespondentStatus, label: str) -> None:
        cell = _cell(app, name)

        assert f"background-color: {respondent_status_colours[status].dot};" in cell
        assert f">{label}</span>" in cell

    def test_an_unknown_status_is_light_grey_under_its_own_name(self, app: Flask) -> None:
        cell = _cell(app, "archived")

        assert "background-color: var(--color-borders-dividers);" in cell
        assert ">Archived</span>" in cell
