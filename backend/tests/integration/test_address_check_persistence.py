"""ABOUTME: Integration tests for how the address check's settings and invited addresses are stored in PostgreSQL.
ABOUTME: Covers the settings on an Assembly, the foreign key from a respondent's matched address, and cascades."""

import pytest
from sqlalchemy.orm import Session

from opendlp.adapters.sql_repository import SqlAlchemyInvitedAddressRepository, SqlAlchemyRespondentRepository
from opendlp.domain.address_check import AddressCheckCalc, AddressCheckSettings, InvitedAddress
from opendlp.domain.assembly import Assembly
from opendlp.domain.respondents import Respondent


@pytest.fixture
def assembly(postgres_session: Session) -> Assembly:
    assembly = Assembly(title="Address check project", question="Q?", number_to_select=30)
    postgres_session.add(assembly)
    postgres_session.commit()
    return assembly


class TestSettingsOnAnAssembly:
    def test_an_assembly_starts_with_none(self, postgres_session: Session, assembly: Assembly):
        postgres_session.expire_all()
        assert postgres_session.get(Assembly, assembly.id).address_check is None

    def test_settings_are_saved_with_the_assembly(self, postgres_session: Session, assembly: Assembly):
        assembly.address_check = AddressCheckSettings(
            assembly_id=assembly.id, enabled=True, postcode_field_key="postcode", address_line_field_keys=["a", "b"]
        )
        postgres_session.commit()
        postgres_session.expire_all()

        loaded = postgres_session.get(Assembly, assembly.id).address_check
        assert loaded.enabled is True
        assert loaded.postcode_field_key == "postcode"
        assert loaded.address_line_field_keys == ["a", "b"]

    def test_a_detached_assembly_carries_a_copy(self, postgres_session: Session, assembly: Assembly):
        assembly.address_check = AddressCheckSettings(assembly_id=assembly.id, postcode_field_key="postcode")
        postgres_session.commit()

        detached = assembly.create_detached_copy()
        assert detached.address_check is not assembly.address_check
        assert detached.address_check.postcode_field_key == "postcode"


@pytest.mark.db_semantics
class TestMatchedAddressForeignKey:
    def test_deleting_addresses_empties_the_matched_id_of_a_loaded_respondent(
        self, postgres_session: Session, assembly: Assembly
    ):
        addresses = SqlAlchemyInvitedAddressRepository(postgres_session)
        respondents = SqlAlchemyRespondentRepository(postgres_session)
        address = InvitedAddress(assembly_id=assembly.id, postcode="AB1 2CD", lines=["12 HIGH ST"])
        addresses.bulk_add([address])
        respondent = Respondent(
            assembly_id=assembly.id,
            external_id="R1",
            address_check_calc=AddressCheckCalc.OK,
            address_check_matched_id=address.id,
        )
        respondents.add(respondent)
        postgres_session.commit()
        assert respondents.get(respondent.id).address_check_matched_id == address.id

        assert addresses.delete_all_for_assembly(assembly.id) == 1

        reloaded = respondents.get(respondent.id)
        assert reloaded.address_check_matched_id is None
        assert reloaded.address_check_calc is AddressCheckCalc.OK

    def test_deleting_an_assembly_takes_its_addresses_and_settings(self, postgres_session: Session, assembly: Assembly):
        addresses = SqlAlchemyInvitedAddressRepository(postgres_session)
        addresses.bulk_add([InvitedAddress(assembly_id=assembly.id, postcode="AB1 2CD", lines=["12 HIGH ST"])])
        assembly.address_check = AddressCheckSettings(assembly_id=assembly.id)
        postgres_session.commit()
        assembly_id = assembly.id

        postgres_session.delete(assembly)
        postgres_session.commit()

        assert addresses.count_for_assembly(assembly_id) == 0

    def test_bulk_add_copes_with_more_than_one_chunk(self, postgres_session: Session, assembly: Assembly):
        addresses = SqlAlchemyInvitedAddressRepository(postgres_session)
        many = [
            InvitedAddress(assembly_id=assembly.id, postcode=f"AB{n % 50} 1CD", lines=[f"{n} HIGH ST"])
            for n in range(6_000)
        ]
        addresses.bulk_add(many)
        postgres_session.commit()

        assert addresses.count_for_assembly(assembly.id) == 6_000
        assert len(addresses.get_by_postcode_keys(assembly.id, ["AB71CD"])) == 120
