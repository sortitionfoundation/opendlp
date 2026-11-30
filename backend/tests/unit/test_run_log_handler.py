"""ABOUTME: Unit tests for SelectionRunRecordHandler, which sends the sortition library's logging to a run's log
ABOUTME: Uses RecordingRunLog, so no database is needed"""

import logging

from opendlp.entrypoints.celery.tasks import SelectionRunRecordHandler
from tests.fakes import RecordingRunLog


def test_each_log_record_becomes_one_message_in_the_run_log():
    run_log = RecordingRunLog()
    handler = SelectionRunRecordHandler(run_log)
    log = logging.getLogger("test_run_log_handler")
    log.addHandler(handler)
    log.setLevel(logging.INFO)
    try:
        log.info("Found %s targets", 4)
        log.warning("Respondent %s has no address", "r1")
    finally:
        log.removeHandler(handler)

    assert run_log.messages == ["Found 4 targets", "Respondent r1 has no address"]
