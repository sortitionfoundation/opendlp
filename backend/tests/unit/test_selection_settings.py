"""ABOUTME: Unit tests for SelectionSettings domain model
ABOUTME: Tests creation, validation, to_settings conversion, detached copy, and string conversion"""

import uuid

from sortition_algorithms.settings import Settings

from opendlp.domain.assembly import Assembly, AssemblyGSheet
from opendlp.domain.assembly_csv import AssemblyCSV
from opendlp.domain.selection_settings import SelectionSettings

VALID_GSHEET_URL = "https://docs.google.com/spreadsheets/d/1abc123def456/edit"


class TestSelectionSettings:
    """Test SelectionSettings domain model"""

    def test_create_with_defaults(self):
        """Test creating SelectionSettings with default values"""
        assembly_id = uuid.uuid4()
        sel_settings = SelectionSettings(assembly_id=assembly_id)

        assert sel_settings.assembly_id == assembly_id
        assert sel_settings.selection_settings_id is None
        assert sel_settings.id_column == "external_id"
        assert sel_settings.check_same_address is True
        assert sel_settings.check_same_address_cols == []
        assert sel_settings.columns_to_keep == []
        assert sel_settings.selection_algorithm == "maximin"

    def test_for_assembly_with_a_gsheet_checks_addresses(self):
        assembly = Assembly(title="Sheet Assembly")
        assembly.gsheet = AssemblyGSheet(assembly_id=assembly.id, url=VALID_GSHEET_URL)

        sel_settings = SelectionSettings.for_assembly(assembly)

        assert sel_settings.assembly_id == assembly.id
        assert sel_settings.check_same_address is True

    def test_for_assembly_with_a_csv_does_not_check_addresses(self):
        """A CSV assembly has no address columns yet, so the check cannot run."""
        assembly = Assembly(title="CSV Assembly")
        assembly.csv = AssemblyCSV(assembly_id=assembly.id)

        sel_settings = SelectionSettings.for_assembly(assembly)

        assert sel_settings.assembly_id == assembly.id
        assert sel_settings.check_same_address is False
        assert sel_settings.check_same_address_cols == []

    def test_for_assembly_with_no_source_does_not_check_addresses(self):
        assembly = Assembly(title="Fresh Assembly")

        assert SelectionSettings.for_assembly(assembly).check_same_address is False

    def test_create_with_custom_values(self):
        """Test creating SelectionSettings with custom values"""
        assembly_id = uuid.uuid4()
        settings_id = uuid.uuid4()

        sel_settings = SelectionSettings(
            assembly_id=assembly_id,
            selection_settings_id=settings_id,
            id_column="custom_id",
            check_same_address=False,
            check_same_address_cols=["address", "postcode"],
            columns_to_keep=["name", "email", "age"],
            selection_algorithm="random",
        )

        assert sel_settings.assembly_id == assembly_id
        assert sel_settings.selection_settings_id == settings_id
        assert sel_settings.id_column == "custom_id"
        assert sel_settings.check_same_address is False
        assert sel_settings.check_same_address_cols == ["address", "postcode"]
        assert sel_settings.columns_to_keep == ["name", "email", "age"]
        assert sel_settings.selection_algorithm == "random"

    def test_to_settings_conversion(self):
        """Test converting SelectionSettings to sortition-algorithms Settings"""
        assembly_id = uuid.uuid4()
        sel_settings = SelectionSettings(
            assembly_id=assembly_id,
            id_column="participant_id",
            check_same_address=True,
            check_same_address_cols=["street", "zip"],
            columns_to_keep=["first_name", "last_name", "email"],
            selection_algorithm="nash",
        )

        settings = sel_settings.to_settings()

        assert isinstance(settings, Settings)
        assert settings.id_column == "participant_id"
        assert settings.check_same_address is True
        assert settings.check_same_address_columns == ["street", "zip"]
        assert settings.columns_to_keep == ["first_name", "last_name", "email"]
        assert settings.selection_algorithm == "nash"

    def test_to_settings_with_defaults(self):
        """Test to_settings with default values"""
        assembly_id = uuid.uuid4()
        sel_settings = SelectionSettings(assembly_id=assembly_id, check_same_address=False)

        settings = sel_settings.to_settings()

        assert isinstance(settings, Settings)
        assert settings.id_column == "external_id"
        assert settings.check_same_address is False
        assert settings.check_same_address_columns == []
        assert settings.columns_to_keep == []
        assert settings.selection_algorithm == "maximin"

    def test_to_settings_id_column_override(self):
        """An explicit id_column wins over the stored one.

        The database adapter keys people by Respondent.external_id, so it passes
        its own column name rather than the stored value, which describes a
        Google Sheet column.
        """
        sel_settings = SelectionSettings(
            assembly_id=uuid.uuid4(),
            id_column="nationbuilder_id",
            check_same_address=False,
            columns_to_keep=["first_name"],
        )

        settings = sel_settings.to_settings(id_column="external_id")

        assert settings.id_column == "external_id"
        # The override touches nothing else
        assert settings.columns_to_keep == ["first_name"]
        assert settings.check_same_address is False
        # ...and does not mutate the stored value
        assert sel_settings.id_column == "nationbuilder_id"

    def test_to_settings_empty_id_column_uses_stored_value(self):
        """An empty override falls back to the stored id_column."""
        sel_settings = SelectionSettings(
            assembly_id=uuid.uuid4(),
            id_column="nationbuilder_id",
            check_same_address=False,
        )

        assert sel_settings.to_settings(id_column="").id_column == "nationbuilder_id"

    def test_create_detached_copy(self):
        """Test creating a detached copy of SelectionSettings"""
        assembly_id = uuid.uuid4()
        settings_id = uuid.uuid4()

        original = SelectionSettings(
            assembly_id=assembly_id,
            selection_settings_id=settings_id,
            id_column="test_id",
            check_same_address=False,
            check_same_address_cols=["col1", "col2"],
            columns_to_keep=["col3", "col4"],
            selection_algorithm="stratified",
        )

        copy = original.create_detached_copy()

        # Verify all fields are copied
        assert copy.assembly_id == original.assembly_id
        assert copy.selection_settings_id == original.selection_settings_id
        assert copy.id_column == original.id_column
        assert copy.check_same_address == original.check_same_address
        assert copy.check_same_address_cols == original.check_same_address_cols
        assert copy.columns_to_keep == original.columns_to_keep
        assert copy.selection_algorithm == original.selection_algorithm

        # Verify it's a different object
        assert copy is not original

        # Verify lists are copies, not references
        assert copy.check_same_address_cols is not original.check_same_address_cols
        assert copy.columns_to_keep is not original.columns_to_keep

    def test_check_same_address_cols_string_property(self):
        """Test check_same_address_cols_string property converts list to comma-separated string."""
        sel_settings = SelectionSettings(
            assembly_id=uuid.uuid4(),
            check_same_address_cols=["primary_address1", "zip_royal_mail", "city"],
        )

        assert sel_settings.check_same_address_cols_string == "primary_address1, zip_royal_mail, city"

    def test_check_same_address_cols_string_property_empty_list(self):
        """Test check_same_address_cols_string property with empty list."""
        sel_settings = SelectionSettings(assembly_id=uuid.uuid4(), check_same_address_cols=[])

        assert sel_settings.check_same_address_cols_string == ""

    def test_columns_to_keep_string_property(self):
        """Test columns_to_keep_string property converts list to comma-separated string."""
        sel_settings = SelectionSettings(
            assembly_id=uuid.uuid4(),
            columns_to_keep=["first_name", "last_name", "email", "mobile_number"],
        )

        assert sel_settings.columns_to_keep_string == "first_name, last_name, email, mobile_number"

    def test_columns_to_keep_string_property_empty_list(self):
        """Test columns_to_keep_string property with empty list."""
        sel_settings = SelectionSettings(assembly_id=uuid.uuid4(), columns_to_keep=[])

        assert sel_settings.columns_to_keep_string == ""

    def test_convert_str_kwargs_address_cols(self):
        """Test convert_str_kwargs method updates check_same_address_cols from string."""
        kwargs = dict(
            assembly_id=uuid.uuid4(),
            check_same_address_cols_string="address1, postal_code, city",
        )
        sel_settings = SelectionSettings(**SelectionSettings.convert_str_kwargs(**kwargs))

        assert sel_settings.check_same_address_cols == ["address1", "postal_code", "city"]

    def test_convert_str_kwargs_columns_to_keep(self):
        """Test convert_str_kwargs method updates columns_to_keep from string."""
        kwargs = dict(
            assembly_id=uuid.uuid4(),
            columns_to_keep_string="first_name, last_name, email",
        )
        sel_settings = SelectionSettings(**SelectionSettings.convert_str_kwargs(**kwargs))

        assert sel_settings.columns_to_keep == ["first_name", "last_name", "email"]

    def test_convert_str_kwargs_both_fields(self):
        """Test convert_str_kwargs method updates both fields simultaneously."""
        kwargs = dict(
            assembly_id=uuid.uuid4(),
            check_same_address_cols_string="street, postcode",
            columns_to_keep_string="name, email, phone",
        )
        sel_settings = SelectionSettings(**SelectionSettings.convert_str_kwargs(**kwargs))

        assert sel_settings.check_same_address_cols == ["street", "postcode"]
        assert sel_settings.columns_to_keep == ["name", "email", "phone"]

    def test_convert_str_kwargs_with_spaces_and_empty_values(self):
        """Test convert_str_kwargs handles extra spaces and empty values."""
        kwargs = dict(
            assembly_id=uuid.uuid4(),
            check_same_address_cols_string="  address1 ,  , postal_code ,  city  ",
            columns_to_keep_string="first_name, , last_name,  email , ",
        )
        sel_settings = SelectionSettings(**SelectionSettings.convert_str_kwargs(**kwargs))

        assert sel_settings.check_same_address_cols == ["address1", "postal_code", "city"]
        assert sel_settings.columns_to_keep == ["first_name", "last_name", "email"]

    def test_convert_str_kwargs_empty_strings(self):
        """Test convert_str_kwargs with empty strings produces empty lists."""
        kwargs = dict(
            assembly_id=uuid.uuid4(),
            check_same_address_cols_string="",
            columns_to_keep_string="",
        )
        sel_settings = SelectionSettings(**SelectionSettings.convert_str_kwargs(**kwargs))

        assert sel_settings.check_same_address_cols == []
        assert sel_settings.columns_to_keep == []


class TestAddressColumnsMissing:
    def test_none_are_missing_while_the_check_is_off(self):
        sel_settings = SelectionSettings(
            assembly_id=uuid.uuid4(), check_same_address=False, check_same_address_cols=["Street"]
        )

        assert sel_settings.address_columns_missing([]) == []

    def test_the_columns_not_available_are_listed_in_order(self):
        sel_settings = SelectionSettings(
            assembly_id=uuid.uuid4(), check_same_address=True, check_same_address_cols=["Street", "Town", "Postcode"]
        )

        assert sel_settings.address_columns_missing(["Town", "Gender"]) == ["Street", "Postcode"]

    def test_none_are_missing_when_every_column_is_available(self):
        sel_settings = SelectionSettings(
            assembly_id=uuid.uuid4(), check_same_address=True, check_same_address_cols=["Street", "Postcode"]
        )

        assert sel_settings.address_columns_missing(["Postcode", "Street"]) == []
