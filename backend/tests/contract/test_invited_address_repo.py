"""ABOUTME: Contract tests for InvitedAddressRepository.
ABOUTME: Each test runs against both fake and SQL backends to verify identical behaviour."""

import uuid
from typing import TYPE_CHECKING

import pytest

from opendlp.domain.address_check import AddressCheckCalc, AddressCheckDecision, InvitedAddress
from opendlp.domain.respondents import Respondent

if TYPE_CHECKING:
    from tests.contract.conftest import ContractBackend


def _add(backend: ContractBackend, assembly_id: uuid.UUID, rows: list[tuple[str, list[str]]]) -> list[InvitedAddress]:
    addresses = [InvitedAddress(assembly_id=assembly_id, postcode=postcode, lines=lines) for postcode, lines in rows]
    backend.repo.bulk_add(addresses)
    backend.commit()
    return addresses


class TestAddAndGet:
    def test_bulk_add_and_get_by_id(self, invited_address_backend: ContractBackend) -> None:
        backend = invited_address_backend
        assembly = backend.make_assembly()
        (address,) = _add(backend, assembly.id, [("ab1 2cd", ["12 HIGH STREET", "ANYTOWN"])])

        retrieved = backend.repo.get(address.id)
        assert retrieved is not None
        assert retrieved.assembly_id == assembly.id
        assert retrieved.postcode == "ab1 2cd"
        assert retrieved.postcode_key == "AB12CD"
        assert retrieved.lines == ["12 HIGH STREET", "ANYTOWN"]

    def test_get_nonexistent_returns_none(self, invited_address_backend: ContractBackend) -> None:
        assert invited_address_backend.repo.get(uuid.uuid4()) is None

    def test_bulk_add_of_nothing_is_fine(self, invited_address_backend: ContractBackend) -> None:
        backend = invited_address_backend
        assembly = backend.make_assembly()
        backend.repo.bulk_add([])
        assert backend.repo.count_for_assembly(assembly.id) == 0

    def test_count_is_per_assembly(self, invited_address_backend: ContractBackend) -> None:
        backend = invited_address_backend
        ours, theirs = backend.make_assembly(), backend.make_assembly()
        _add(backend, ours.id, [("AB1 2CD", ["12 HIGH ST"]), ("AB1 2CD", ["14 HIGH ST"])])
        _add(backend, theirs.id, [("AB1 2CD", ["12 HIGH ST"])])

        assert backend.repo.count_for_assembly(ours.id) == 2
        assert backend.repo.count_for_assembly(theirs.id) == 1


class TestGetByPostcodeKeys:
    def test_returns_the_addresses_at_those_keys_only(self, invited_address_backend: ContractBackend) -> None:
        backend = invited_address_backend
        assembly = backend.make_assembly()
        _add(
            backend,
            assembly.id,
            [
                ("AB1 2CD", ["12 HIGH ST"]),
                ("AB1 2CD", ["14 HIGH ST"]),
                ("ZZ9 9ZZ", ["1 LOW ST"]),
                ("QQ1 1QQ", ["9 MID ST"]),
            ],
        )

        found = backend.repo.get_by_postcode_keys(assembly.id, ["AB12CD", "QQ11QQ", "NOSUCH"])
        assert sorted(a.lines[0] for a in found) == ["12 HIGH ST", "14 HIGH ST", "9 MID ST"]

    def test_addresses_of_another_assembly_are_not_returned(self, invited_address_backend: ContractBackend) -> None:
        backend = invited_address_backend
        ours, theirs = backend.make_assembly(), backend.make_assembly()
        _add(backend, theirs.id, [("AB1 2CD", ["12 HIGH ST"])])

        assert backend.repo.get_by_postcode_keys(ours.id, ["AB12CD"]) == []

    def test_the_empty_key_never_matches(self, invited_address_backend: ContractBackend) -> None:
        """An address with no postcode is not at anyone's postcode."""
        backend = invited_address_backend
        assembly = backend.make_assembly()
        _add(backend, assembly.id, [("", ["12 HIGH ST"])])

        assert backend.repo.get_by_postcode_keys(assembly.id, [""]) == []
        assert backend.repo.get_by_postcode_keys(assembly.id, []) == []

    def test_more_keys_than_one_statement_can_carry(self, invited_address_backend: ContractBackend) -> None:
        """Free-text postcodes can give nearly as many keys as there are respondents."""
        backend = invited_address_backend
        assembly = backend.make_assembly()
        _add(backend, assembly.id, [("ZZ9 9ZZ", ["1 LOW ST"]), ("AB1 2CD", ["12 HIGH ST"]), ("QQ1 1QQ", ["3 MID ST"])])
        keys = [f"NO{number}" for number in range(12_000)] + ["ZZ99ZZ", "AB12CD"]

        found = backend.repo.get_by_postcode_keys(assembly.id, keys)

        assert [a.postcode for a in found] == ["AB1 2CD", "ZZ9 9ZZ"]


def _sharing(backend: ContractBackend, assembly_id: uuid.UUID, **wanted: object) -> list[tuple[str, list[str]]]:
    asked = {"number_parts": [], "word_starts": [], "away_from_postcode_key": "", "limit": 100} | wanted
    return [(a.postcode, a.lines) for a in backend.repo.get_sharing_search_keys(assembly_id, **asked)]


class TestGetSharingSearchKeys:
    def test_an_address_is_stored_with_its_keys(self, invited_address_backend: ContractBackend) -> None:
        backend = invited_address_backend
        assembly = backend.make_assembly()
        (address,) = _add(backend, assembly.id, [("AB1 2CD", ["FLAT 2", "42B HIGH STREET"])])

        retrieved = backend.repo.get(address.id)
        assert retrieved.number_parts == ["2", "42", "42B"]
        assert retrieved.word_starts == ["FLA", "HIG", "STR"]

    def test_finds_those_sharing_a_number_piece_at_other_postcodes(
        self, invited_address_backend: ContractBackend
    ) -> None:
        backend = invited_address_backend
        ours, theirs = backend.make_assembly(), backend.make_assembly()
        _add(
            backend,
            ours.id,
            [
                ("AB1 2CD", ["12 HIGH ST"]),
                ("ZZ9 9ZZ", ["12 LOW ST"]),
                ("ZZ9 9ZZ", ["FLAT 12", "3 LOW ST"]),
                ("ZZ9 9ZZ", ["13 LOW ST"]),
                ("", ["12A NO POSTCODE"]),
            ],
        )
        _add(backend, theirs.id, [("ZZ9 9ZZ", ["12 OTHER PROJECT"])])

        found = _sharing(backend, ours.id, number_parts=["12"], word_starts=["LOW"], away_from_postcode_key="AB12CD")

        assert found == [("ZZ9 9ZZ", ["12 LOW ST"]), ("ZZ9 9ZZ", ["FLAT 12", "3 LOW ST"]), ("", ["12A NO POSTCODE"])]

    def test_word_starts_are_used_only_when_no_number_is_given(self, invited_address_backend: ContractBackend) -> None:
        backend = invited_address_backend
        assembly = backend.make_assembly()
        _add(backend, assembly.id, [("ZZ9 9ZZ", ["ROSE COTTAGE"]), ("ZZ9 9ZZ", ["12 ROSE LANE"]), ("ZZ9 9ZZ", ["IVY"])])

        assert _sharing(backend, assembly.id, word_starts=["ROS", "MIL"]) == [
            ("ZZ9 9ZZ", ["ROSE COTTAGE"]),
            ("ZZ9 9ZZ", ["12 ROSE LANE"]),
        ]
        assert _sharing(backend, assembly.id, number_parts=["99"], word_starts=["ROS"]) == []

    def test_with_no_postcode_typed_nowhere_is_left_out(self, invited_address_backend: ContractBackend) -> None:
        backend = invited_address_backend
        assembly = backend.make_assembly()
        _add(backend, assembly.id, [("AB1 2CD", ["12 HIGH ST"]), ("", ["12 NO POSTCODE"])])

        assert len(_sharing(backend, assembly.id, number_parts=["12"])) == 2

    def test_nothing_to_look_up_finds_nothing(self, invited_address_backend: ContractBackend) -> None:
        backend = invited_address_backend
        assembly = backend.make_assembly()
        _add(backend, assembly.id, [("AB1 2CD", ["12 HIGH ST"])])

        assert _sharing(backend, assembly.id) == []

    def test_the_limit_keeps_every_number_then_a_shared_word_then_the_nearest_postcodes(
        self, invited_address_backend: ContractBackend
    ) -> None:
        backend = invited_address_backend
        assembly = backend.make_assembly()
        _add(
            backend,
            assembly.id,
            [
                ("AA1 1AA", ["12 FAR ST"]),
                ("AB1 2CE", ["12 NEAR ST"]),
                ("AB1 9ZZ", ["12 NEARISH ST"]),
                ("QQ1 1QQ", ["FLAT 3", "12 BOTH NUMBERS ST"]),
                ("AB1 2CF", ["3 NEAR ST"]),
                ("YY1 1YY", ["12 MILL LANE"]),
            ],
        )
        asked = {"number_parts": ["12", "3"], "word_starts": ["MIL"], "away_from_postcode_key": "AB12CD"}

        assert _sharing(backend, assembly.id, **asked, limit=5) == [
            ("QQ1 1QQ", ["FLAT 3", "12 BOTH NUMBERS ST"]),
            ("YY1 1YY", ["12 MILL LANE"]),
            ("AB1 2CE", ["12 NEAR ST"]),
            ("AB1 2CF", ["3 NEAR ST"]),
            ("AB1 9ZZ", ["12 NEARISH ST"]),
        ]


class TestListForAssembly:
    def test_ordered_by_postcode_key(self, invited_address_backend: ContractBackend) -> None:
        backend = invited_address_backend
        assembly = backend.make_assembly()
        _add(backend, assembly.id, [("ZZ9 9ZZ", ["1 LOW ST"]), ("", ["NO POSTCODE"]), ("AB1 2CD", ["12 HIGH ST"])])

        assert [a.postcode for a in backend.repo.list_for_assembly(assembly.id)] == ["", "AB1 2CD", "ZZ9 9ZZ"]


class TestDelete:
    def test_delete_many_removes_only_those(self, invited_address_backend: ContractBackend) -> None:
        backend = invited_address_backend
        assembly = backend.make_assembly()
        first, second, third = _add(
            backend,
            assembly.id,
            [("AB1 2CD", ["12 HIGH ST"]), ("AB1 2CD", ["14 HIGH ST"]), ("AB1 2CD", ["16 HIGH ST"])],
        )

        assert backend.repo.delete_many([first.id, third.id, uuid.uuid4()]) == 2
        backend.commit()
        assert [a.id for a in backend.repo.list_for_assembly(assembly.id)] == [second.id]

    @pytest.mark.parametrize("whole_list", [False, True], ids=["delete_many", "delete_all_for_assembly"])
    def test_deleting_an_address_empties_the_match_of_whoever_pointed_at_it(
        self, invited_address_backend: ContractBackend, whole_list: bool
    ) -> None:
        """And keeps a change to that respondent that was waiting to be saved."""
        backend = invited_address_backend
        assembly = backend.make_assembly()
        (address,) = _add(backend, assembly.id, [("AB1 2CD", ["12 HIGH ST"])])
        respondent = Respondent(
            assembly_id=assembly.id,
            external_id="R1",
            address_check_calc=AddressCheckCalc.OK,
            address_check_matched_id=address.id,
        )
        backend.respondents.add(respondent)
        backend.commit()
        respondent.address_check_decision = AddressCheckDecision.OK

        if whole_list:
            backend.repo.delete_all_for_assembly(assembly.id)
        else:
            backend.repo.delete_many([address.id])
        backend.commit()

        found = backend.respondents.get(respondent.id)
        assert found.address_check_matched_id is None
        assert found.address_check_decision is AddressCheckDecision.OK
        assert found.address_check_calc is AddressCheckCalc.OK

    def test_delete_many_of_nothing(self, invited_address_backend: ContractBackend) -> None:
        assert invited_address_backend.repo.delete_many([]) == 0

    def test_delete_all_for_assembly_leaves_other_assemblies(self, invited_address_backend: ContractBackend) -> None:
        backend = invited_address_backend
        ours, theirs = backend.make_assembly(), backend.make_assembly()
        _add(backend, ours.id, [("AB1 2CD", ["12 HIGH ST"]), ("ZZ9 9ZZ", ["1 LOW ST"])])
        _add(backend, theirs.id, [("AB1 2CD", ["12 HIGH ST"])])

        assert backend.repo.delete_all_for_assembly(ours.id) == 2
        backend.commit()
        assert backend.repo.count_for_assembly(ours.id) == 0
        assert backend.repo.count_for_assembly(theirs.id) == 1
