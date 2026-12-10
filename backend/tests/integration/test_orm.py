"""ABOUTME: Integration tests for ORM mapping and database operations
ABOUTME: Tests that domain objects can be saved, retrieved, and relationships work correctly"""

import uuid
from datetime import UTC, date, datetime, timedelta

import pytest
from requests.structures import CaseInsensitiveDict
from sortition_algorithms import RunReport
from sortition_algorithms.errors import InfeasibleQuotasError, SelectionMultilineError
from sortition_algorithms.features import FeatureValueMinMax
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from opendlp.adapters import orm
from opendlp.domain.assembly import Assembly, AssemblyGSheet, SelectionRunRecord
from opendlp.domain.registration_page import (
    RegistrationPage,
    RegistrationPageAction,
    RegistrationPageActivity,
    RegistrationPageHtml,
    RegistrationPageSource,
    RegistrationPageStatus,
)
from opendlp.domain.selection_settings import SelectionSettings
from opendlp.domain.user_invites import UserInvite
from opendlp.domain.users import User, UserAssemblyRole
from opendlp.domain.value_objects import (
    AssemblyRole,
    AssemblyStatus,
    ContentStyle,
    GlobalRole,
    SelectionRunStatus,
    SelectionTaskType,
)
from tests.data import VALID_GSHEET_URL


class TestUserORM:
    def test_save_and_retrieve_user(self, postgres_session: Session):
        """Test that User objects can be saved and retrieved."""
        user = User(
            email="test@example.com",
            global_role=GlobalRole.USER,
            password_hash="hashed_password",  # pragma: allowlist secret
            first_name="Test",
            last_name="User",
        )

        # Save user
        postgres_session.add(user)
        postgres_session.commit()

        # Retrieve user
        retrieved_user = postgres_session.query(User).filter_by(email="test@example.com").first()

        assert retrieved_user is not None
        assert retrieved_user.email == "test@example.com"
        assert retrieved_user.first_name == "Test"
        assert retrieved_user.last_name == "User"
        assert retrieved_user.global_role == GlobalRole.USER
        assert retrieved_user.password_hash == "hashed_password"  # pragma: allowlist secret
        assert retrieved_user.is_active is True
        assert isinstance(retrieved_user.id, uuid.UUID)
        assert isinstance(retrieved_user.created_at, datetime)
        assert retrieved_user.created_at.tzinfo is not None

    def test_sessions_invalidated_at_round_trips(self, postgres_session: Session):
        """The session epoch has to survive the database or the lockout is not durable."""
        user = User(
            email="locked-out@example.com",
            global_role=GlobalRole.USER,
            password_hash="hashed_password",  # pragma: allowlist secret
        )
        user.invalidate_sessions()
        session_id = user.get_id()

        postgres_session.add(user)
        postgres_session.commit()
        postgres_session.expunge_all()

        retrieved_user = postgres_session.query(User).filter_by(email="locked-out@example.com").first()

        assert retrieved_user.sessions_invalidated_at is not None
        assert retrieved_user.sessions_invalidated_at.tzinfo is not None
        assert retrieved_user.get_id() == session_id

    def test_sessions_invalidated_at_defaults_to_null(self, postgres_session: Session):
        user = User(
            email="never-locked-out@example.com",
            global_role=GlobalRole.USER,
            password_hash="hashed_password",  # pragma: allowlist secret
        )

        postgres_session.add(user)
        postgres_session.commit()
        postgres_session.expunge_all()

        retrieved_user = postgres_session.query(User).filter_by(email="never-locked-out@example.com").first()

        assert retrieved_user.sessions_invalidated_at is None

    def test_what_the_user_agreed_to_round_trips(self, postgres_session: Session):
        """The time and version of each agreement survive the database."""
        user = User(
            email="agreed@example.com",
            global_role=GlobalRole.USER,
            password_hash="hashed_password",  # pragma: allowlist secret
        )
        user.mark_terms_agreed("2026-12")
        user.mark_data_agreement_agreed("4")
        terms_agreed_at = user.terms_agreed_at

        postgres_session.add(user)
        postgres_session.commit()
        postgres_session.expunge_all()

        retrieved_user = postgres_session.query(User).filter_by(email="agreed@example.com").first()

        assert retrieved_user.terms_agreed_at == terms_agreed_at
        assert retrieved_user.terms_agreed_at.tzinfo is not None
        assert retrieved_user.terms_version == "2026-12"
        assert retrieved_user.user_data_agreement_agreed_at is not None
        assert retrieved_user.user_data_agreement_version == "4"

    def test_a_user_who_agreed_to_nothing_has_no_versions(self, postgres_session: Session):
        user = User(
            email="agreed-nothing@example.com",
            global_role=GlobalRole.USER,
            password_hash="hashed_password",  # pragma: allowlist secret
        )

        postgres_session.add(user)
        postgres_session.commit()
        postgres_session.expunge_all()

        retrieved_user = postgres_session.query(User).filter_by(email="agreed-nothing@example.com").first()

        assert retrieved_user.terms_agreed_at is None
        assert retrieved_user.terms_version is None
        assert retrieved_user.user_data_agreement_version is None

    def test_user_oauth_fields(self, postgres_session: Session):
        """Test that OAuth fields are properly stored and retrieved."""
        user = User(
            email="oauth@example.com",
            global_role=GlobalRole.USER,
            oauth_provider="google",
            oauth_id="12345",
            first_name="OAuth",
            last_name="User",
        )

        postgres_session.add(user)
        postgres_session.commit()

        retrieved_user = postgres_session.query(User).filter_by(email="oauth@example.com").first()

        assert retrieved_user.oauth_provider == "google"
        assert retrieved_user.oauth_id == "12345"
        assert retrieved_user.password_hash is None

    def test_user_unique_constraints(self, postgres_session: Session):
        """Test that email unique constraints work."""
        user1 = User(email="test@example.com", global_role=GlobalRole.USER, password_hash="hash1")

        postgres_session.add(user1)
        postgres_session.commit()

        # Try to create user with same email
        user2 = User(
            email="test@example.com",  # Same email
            global_role=GlobalRole.USER,
            password_hash="hash2",  # pragma: allowlist secret
        )

        postgres_session.add(user2)

        with pytest.raises(IntegrityError):  # Should raise integrity error
            postgres_session.commit()


class TestAssemblyORM:
    def test_save_and_retrieve_assembly(self, postgres_session: Session):
        """Test that Assembly objects can be saved and retrieved."""
        future_date = date.today() + timedelta(days=30)

        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        # Save assembly
        postgres_session.add(assembly)
        postgres_session.commit()

        # Retrieve assembly
        retrieved_assembly = postgres_session.query(Assembly).filter_by(title="Test Assembly").first()

        assert retrieved_assembly is not None
        assert retrieved_assembly.title == "Test Assembly"
        assert retrieved_assembly.question == "Test question?"
        assert retrieved_assembly.first_assembly_date == future_date
        assert retrieved_assembly.status == AssemblyStatus.ACTIVE
        assert isinstance(retrieved_assembly.id, uuid.UUID)
        assert isinstance(retrieved_assembly.created_at, datetime)
        assert isinstance(retrieved_assembly.updated_at, datetime)
        assert retrieved_assembly.created_at.tzinfo is not None
        assert retrieved_assembly.updated_at.tzinfo is not None

    def test_assembly_json_config(self, postgres_session: Session):
        """Test that JSON config field works properly."""
        future_date = date.today() + timedelta(days=30)

        # Create assembly with custom ID to set config
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        postgres_session.add(assembly)
        postgres_session.flush()  # Flush to get ID but don't commit yet

        # Set JSON config directly on the mapped object
        postgres_session.execute(
            orm.assemblies
            .update()
            .where(orm.assemblies.c.id == assembly.id)
            .values(config={"sheet_tabs": ["main", "backup"], "columns": {"name": "A", "email": "B"}})
        )
        postgres_session.commit()

        # Retrieve and check JSON config
        result = postgres_session.execute(orm.assemblies.select().where(orm.assemblies.c.id == assembly.id)).first()

        assert result.config is not None
        assert result.config["sheet_tabs"] == ["main", "backup"]
        assert result.config["columns"]["name"] == "A"


class TestUserAssemblyRoleORM:
    def test_save_and_retrieve_user_assembly_role(self, postgres_session: Session):
        """Test that UserAssemblyRole objects can be saved and retrieved."""
        # Create user and assembly first
        user = User(email="test@example.com", global_role=GlobalRole.USER, password_hash="hash")

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        postgres_session.add(user)
        postgres_session.add(assembly)
        postgres_session.flush()  # Get IDs

        # Create role assignment
        role = UserAssemblyRole(user_id=user.id, assembly_id=assembly.id, role=AssemblyRole.ASSEMBLY_MANAGER)

        postgres_session.add(role)
        postgres_session.commit()

        # Retrieve role
        retrieved_role = (
            postgres_session.query(UserAssemblyRole).filter_by(user_id=user.id, assembly_id=assembly.id).first()
        )

        assert retrieved_role is not None
        assert retrieved_role.user_id == user.id
        assert retrieved_role.assembly_id == assembly.id
        assert retrieved_role.role == AssemblyRole.ASSEMBLY_MANAGER
        assert isinstance(retrieved_role.id, uuid.UUID)
        assert isinstance(retrieved_role.created_at, datetime)
        assert retrieved_role.created_at.tzinfo is not None

    def test_foreign_key_constraints(self, postgres_session: Session):
        """Test that foreign key constraints work properly."""
        # Try to create role without valid user/assembly
        invalid_role = UserAssemblyRole(
            user_id=uuid.uuid4(),  # Non-existent user
            assembly_id=uuid.uuid4(),  # Non-existent assembly
            role=AssemblyRole.ASSEMBLY_MANAGER,
        )

        postgres_session.add(invalid_role)

        with pytest.raises(IntegrityError):  # Should raise foreign key constraint error
            postgres_session.commit()


class TestUserInviteORM:
    def test_save_and_retrieve_user_invite(self, postgres_session: Session):
        """Test that UserInvite objects can be saved and retrieved."""
        # Create user first
        user = User(email="creator@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")

        postgres_session.add(user)
        postgres_session.flush()  # Get user ID

        # Create invite
        invite = UserInvite(global_role=GlobalRole.USER, created_by=user.id, expires_in_hours=168)

        postgres_session.add(invite)
        postgres_session.commit()

        # Retrieve invite
        retrieved_invite = postgres_session.query(UserInvite).filter_by(created_by=user.id).first()

        assert retrieved_invite is not None
        assert retrieved_invite.global_role == GlobalRole.USER
        assert retrieved_invite.created_by == user.id
        assert isinstance(retrieved_invite.id, uuid.UUID)
        assert isinstance(retrieved_invite.code, str)
        assert len(retrieved_invite.code) == 12
        assert isinstance(retrieved_invite.created_at, datetime)
        assert isinstance(retrieved_invite.expires_at, datetime)
        assert retrieved_invite.created_at.tzinfo is not None
        assert retrieved_invite.expires_at.tzinfo is not None
        assert retrieved_invite.used_by is None
        assert retrieved_invite.used_at is None

    def test_invite_code_unique_constraint(self, postgres_session: Session):
        """Test that invite codes are unique."""
        user = User(email="creator@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")

        postgres_session.add(user)
        postgres_session.flush()

        # Create first invite
        invite1 = UserInvite(global_role=GlobalRole.USER, created_by=user.id, code="TESTCODE123")

        postgres_session.add(invite1)
        postgres_session.commit()

        # Try to create second invite with same code
        invite2 = UserInvite(
            global_role=GlobalRole.USER,
            created_by=user.id,
            code="TESTCODE123",  # Same code
        )

        postgres_session.add(invite2)

        with pytest.raises(IntegrityError):  # Should raise unique constraint error
            postgres_session.commit()

    def test_invite_usage(self, postgres_session: Session):
        """Test that invite usage is properly tracked."""
        # Create creator and user
        creator = User(email="creator@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")

        invitee = User(email="invitee@example.com", global_role=GlobalRole.USER, password_hash="hash")

        postgres_session.add(creator)
        postgres_session.add(invitee)
        postgres_session.flush()

        # Create invite
        invite = UserInvite(global_role=GlobalRole.USER, created_by=creator.id)

        postgres_session.add(invite)
        postgres_session.flush()

        # Use invite (simulate using domain method)
        invite.use(invitee.id)
        postgres_session.commit()

        # Retrieve and verify
        retrieved_invite = postgres_session.query(UserInvite).filter_by(id=invite.id).first()

        assert retrieved_invite.used_by == invitee.id
        assert isinstance(retrieved_invite.used_at, datetime)


class TestRelationships:
    def test_cascade_delete_user_roles(self, postgres_session: Session):
        """Test that deleting a user cascades to their roles."""
        # Create user and assembly
        user = User(email="test@example.com", global_role=GlobalRole.USER, password_hash="hash")

        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        postgres_session.add(user)
        postgres_session.add(assembly)
        postgres_session.flush()

        # Create role
        role = UserAssemblyRole(user_id=user.id, assembly_id=assembly.id, role=AssemblyRole.ASSEMBLY_MANAGER)

        postgres_session.add(role)
        postgres_session.commit()

        # Verify role exists
        assert postgres_session.query(UserAssemblyRole).filter_by(user_id=user.id).count() == 1

        # Delete user
        postgres_session.delete(user)
        postgres_session.commit()

        # Verify role was cascade deleted
        assert postgres_session.query(UserAssemblyRole).filter_by(user_id=user.id).count() == 0

    def test_cascade_delete_invites(self, postgres_session: Session):
        """Test that deleting a user cascades to invites they created."""
        # Create admin user
        admin = User(email="admin@example.com", global_role=GlobalRole.ADMIN, password_hash="hash")

        postgres_session.add(admin)
        postgres_session.flush()

        # Create invite
        invite = UserInvite(global_role=GlobalRole.USER, created_by=admin.id)

        postgres_session.add(invite)
        postgres_session.commit()

        # Verify invite exists
        assert postgres_session.query(UserInvite).filter_by(created_by=admin.id).count() == 1

        # Delete admin
        postgres_session.delete(admin)
        postgres_session.commit()

        # Verify invite was cascade deleted
        assert postgres_session.query(UserInvite).filter_by(created_by=admin.id).count() == 0


class TestAssemblyGSheetORM:
    def test_save_and_retrieve_assembly_gsheet(self, postgres_session: Session):
        """Test that AssemblyGSheet objects can be saved and retrieved."""
        # Create assembly first
        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        postgres_session.add(assembly)
        postgres_session.flush()  # Get assembly ID

        # Create AssemblyGSheet
        assembly_gsheet = AssemblyGSheet(
            assembly_id=assembly.id,
            url=VALID_GSHEET_URL,
            select_registrants_tab="Registrants",
            select_targets_tab="Targets",
            replace_registrants_tab="Remaining",
            replace_targets_tab="Replacement Targets",
            already_selected_tab="Already Selected",
            generate_remaining_tab=True,
        )

        postgres_session.add(assembly_gsheet)
        postgres_session.commit()

        # Retrieve AssemblyGSheet
        retrieved_gsheet = postgres_session.query(AssemblyGSheet).filter_by(assembly_id=assembly.id).first()

        assert retrieved_gsheet is not None
        assert retrieved_gsheet.assembly_id == assembly.id
        assert retrieved_gsheet.url == VALID_GSHEET_URL
        assert retrieved_gsheet.select_registrants_tab == "Registrants"
        assert retrieved_gsheet.select_targets_tab == "Targets"
        assert retrieved_gsheet.replace_registrants_tab == "Remaining"
        assert retrieved_gsheet.replace_targets_tab == "Replacement Targets"
        assert retrieved_gsheet.already_selected_tab == "Already Selected"
        assert retrieved_gsheet.generate_remaining_tab is True
        assert isinstance(retrieved_gsheet.assembly_gsheet_id, uuid.UUID)

    def test_assembly_gsheet_defaults(self, postgres_session: Session):
        """Test that AssemblyGSheet default values work correctly."""
        # Create assembly first
        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        postgres_session.add(assembly)
        postgres_session.flush()

        # Create AssemblyGSheet with minimal data (defaults should apply)
        assembly_gsheet = AssemblyGSheet(
            assembly_id=assembly.id,
            url=VALID_GSHEET_URL,
        )

        postgres_session.add(assembly_gsheet)
        postgres_session.commit()

        # Retrieve and check defaults
        retrieved_gsheet = postgres_session.query(AssemblyGSheet).filter_by(assembly_id=assembly.id).first()

        assert retrieved_gsheet.select_registrants_tab == "Respondents"
        assert retrieved_gsheet.select_targets_tab == "Categories"
        assert retrieved_gsheet.replace_registrants_tab == "Remaining"
        assert retrieved_gsheet.replace_targets_tab == "Replacement Categories"
        assert retrieved_gsheet.already_selected_tab == "Selected"
        assert retrieved_gsheet.generate_remaining_tab is True

    def test_assembly_gsheet_foreign_key_constraint(self, postgres_session: Session):
        """Test that foreign key constraint works for assembly_id."""
        # Try to create AssemblyGSheet without valid assembly
        assembly_gsheet = AssemblyGSheet(
            assembly_id=uuid.uuid4(),  # Non-existent assembly
            url=VALID_GSHEET_URL,
        )

        postgres_session.add(assembly_gsheet)

        with pytest.raises(IntegrityError):  # Should raise foreign key constraint error
            postgres_session.commit()

    def test_cascade_delete_assembly_gsheet(self, postgres_session: Session):
        """Test that deleting an assembly cascades to its AssemblyGSheet."""
        # Create assembly
        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        postgres_session.add(assembly)
        postgres_session.flush()

        # Create AssemblyGSheet
        assembly_gsheet = AssemblyGSheet(
            assembly_id=assembly.id,
            url=VALID_GSHEET_URL,
        )

        postgres_session.add(assembly_gsheet)
        postgres_session.commit()

        # Verify AssemblyGSheet exists
        assert postgres_session.query(AssemblyGSheet).filter_by(assembly_id=assembly.id).count() == 1

        # Delete assembly
        postgres_session.delete(assembly)
        postgres_session.commit()

        # Verify AssemblyGSheet was cascade deleted
        assert postgres_session.query(AssemblyGSheet).filter_by(assembly_id=assembly.id).count() == 0

    def test_assembly_gsheet_one_to_one_relationship(self, postgres_session: Session):
        """Test that SQLAlchemy one-to-one relationship works correctly between Assembly and AssemblyGSheet."""
        # Create assembly
        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        postgres_session.add(assembly)
        postgres_session.flush()

        # Create single AssemblyGSheet for the assembly
        gsheet = AssemblyGSheet(
            assembly_id=assembly.id,
            url=VALID_GSHEET_URL,
            select_registrants_tab="Registrants",
        )

        postgres_session.add(gsheet)
        postgres_session.commit()

        # Test Assembly -> AssemblyGSheet relationship (one-to-one)
        retrieved_assembly = postgres_session.query(Assembly).filter_by(id=assembly.id).first()
        assert retrieved_assembly is not None
        assert hasattr(retrieved_assembly, "gsheet")
        assert retrieved_assembly.gsheet is not None
        assert retrieved_assembly.gsheet.select_registrants_tab == "Registrants"

        # Test AssemblyGSheet -> Assembly relationship (one-to-one back reference)
        retrieved_gsheet = (
            postgres_session.query(AssemblyGSheet).filter_by(select_registrants_tab="Registrants").first()
        )
        assert retrieved_gsheet is not None
        assert hasattr(retrieved_gsheet, "assembly")
        assert retrieved_gsheet.assembly.id == assembly.id
        assert retrieved_gsheet.assembly.title == "Test Assembly"

    def test_assembly_gsheet_unique_constraint(self, postgres_session: Session):
        """Test that the unique constraint on assembly_id prevents multiple AssemblyGSheets for one Assembly."""
        # Create assembly
        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        postgres_session.add(assembly)
        postgres_session.flush()

        # Create first AssemblyGSheet
        gsheet1 = AssemblyGSheet(
            assembly_id=assembly.id,
            url=VALID_GSHEET_URL,
            select_registrants_tab="Registrants1",
        )

        postgres_session.add(gsheet1)
        postgres_session.commit()

        # Try to create second AssemblyGSheet for the same assembly
        gsheet2 = AssemblyGSheet(
            assembly_id=assembly.id,  # Same assembly_id
            url=VALID_GSHEET_URL,
            select_registrants_tab="Registrants2",
        )

        postgres_session.add(gsheet2)

        with pytest.raises(IntegrityError):  # Should raise unique constraint error
            postgres_session.commit()

    def test_assembly_without_gsheet(self, postgres_session: Session):
        """Test that an Assembly can exist without an AssemblyGSheet (optional one-to-one)."""
        # Create assembly without any AssemblyGSheet
        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Assembly Without GSheet",
            question="Test question?",
            first_assembly_date=future_date,
        )

        postgres_session.add(assembly)
        postgres_session.commit()

        # Retrieve assembly and verify no gsheet is associated
        retrieved_assembly = postgres_session.query(Assembly).filter_by(id=assembly.id).first()
        assert retrieved_assembly is not None
        assert hasattr(retrieved_assembly, "gsheet")
        assert retrieved_assembly.gsheet is None  # Should be None for optional one-to-one


class TestSelectionSettingsORM:
    def test_save_and_retrieve_selection_settings(self, postgres_session: Session):
        """Test that SelectionSettings objects can be saved and retrieved."""
        # Create assembly first
        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        postgres_session.add(assembly)
        postgres_session.flush()

        # Create SelectionSettings
        sel_settings = SelectionSettings(
            assembly_id=assembly.id,
            id_column="custom_id",
            check_same_address=False,
            check_same_address_cols=["address1", "postcode"],
            columns_to_keep=["name", "email", "phone"],
            selection_algorithm="stratified",
        )

        postgres_session.add(sel_settings)
        postgres_session.commit()

        # Retrieve SelectionSettings
        retrieved = postgres_session.query(SelectionSettings).filter_by(assembly_id=assembly.id).first()

        assert retrieved is not None
        assert retrieved.assembly_id == assembly.id
        assert retrieved.id_column == "custom_id"
        assert retrieved.check_same_address is False
        assert retrieved.check_same_address_cols == ["address1", "postcode"]
        assert retrieved.columns_to_keep == ["name", "email", "phone"]
        assert retrieved.selection_algorithm == "stratified"
        assert isinstance(retrieved.selection_settings_id, uuid.UUID)

    def test_selection_settings_defaults(self, postgres_session: Session):
        """Test that SelectionSettings default values work correctly."""
        # Create assembly first
        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        postgres_session.add(assembly)
        postgres_session.flush()

        # Create SelectionSettings with minimal data (defaults should apply)
        sel_settings = SelectionSettings(assembly_id=assembly.id)

        postgres_session.add(sel_settings)
        postgres_session.commit()

        # Retrieve and check defaults
        retrieved = postgres_session.query(SelectionSettings).filter_by(assembly_id=assembly.id).first()

        assert retrieved.id_column == "external_id"
        assert retrieved.check_same_address is True
        assert retrieved.check_same_address_cols == []
        assert retrieved.columns_to_keep == []
        assert retrieved.selection_algorithm == "maximin"

    def test_selection_settings_foreign_key_constraint(self, postgres_session: Session):
        """Test that foreign key constraint works for assembly_id."""
        sel_settings = SelectionSettings(
            assembly_id=uuid.uuid4(),  # Non-existent assembly
        )

        postgres_session.add(sel_settings)

        with pytest.raises(IntegrityError):
            postgres_session.commit()

    def test_selection_settings_unique_constraint(self, postgres_session: Session):
        """Test that only one SelectionSettings per assembly is allowed."""
        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        postgres_session.add(assembly)
        postgres_session.flush()

        settings1 = SelectionSettings(assembly_id=assembly.id)
        postgres_session.add(settings1)
        postgres_session.commit()

        settings2 = SelectionSettings(assembly_id=assembly.id)
        postgres_session.add(settings2)

        with pytest.raises(IntegrityError):
            postgres_session.commit()

    def test_cascade_delete_selection_settings(self, postgres_session: Session):
        """Test that deleting an assembly cascades to its SelectionSettings."""
        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        postgres_session.add(assembly)
        postgres_session.flush()

        sel_settings = SelectionSettings(assembly_id=assembly.id)
        postgres_session.add(sel_settings)
        postgres_session.commit()

        assert postgres_session.query(SelectionSettings).filter_by(assembly_id=assembly.id).count() == 1

        postgres_session.delete(assembly)
        postgres_session.commit()

        assert postgres_session.query(SelectionSettings).filter_by(assembly_id=assembly.id).count() == 0

    def test_assembly_selection_settings_relationship(self, postgres_session: Session):
        """Test that Assembly -> SelectionSettings one-to-one relationship works."""
        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        postgres_session.add(assembly)
        postgres_session.flush()

        sel_settings = SelectionSettings(
            assembly_id=assembly.id,
            id_column="test_id",
        )
        postgres_session.add(sel_settings)
        postgres_session.commit()

        retrieved_assembly = postgres_session.query(Assembly).filter_by(id=assembly.id).first()
        assert retrieved_assembly is not None
        assert retrieved_assembly.selection_settings is not None
        assert retrieved_assembly.selection_settings.id_column == "test_id"

    def test_assembly_without_selection_settings(self, postgres_session: Session):
        """Test that an Assembly can exist without SelectionSettings."""
        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Assembly Without Settings",
            question="Test question?",
            first_assembly_date=future_date,
        )

        postgres_session.add(assembly)
        postgres_session.commit()

        retrieved_assembly = postgres_session.query(Assembly).filter_by(id=assembly.id).first()
        assert retrieved_assembly is not None
        assert retrieved_assembly.selection_settings is None


class TestSelectionRunRecordORM:
    def test_save_and_retrieve_selection_run_record(self, postgres_session: Session):
        """Test that SelectionRunRecord objects can be saved and retrieved."""
        # Create assembly first
        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        postgres_session.add(assembly)
        postgres_session.flush()  # Get assembly ID

        # Create SelectionRunRecord
        task_id = uuid.uuid4()
        selection_record = SelectionRunRecord(
            assembly_id=assembly.id,
            task_id=task_id,
            status=SelectionRunStatus.RUNNING,
            task_type=SelectionTaskType.LOAD_GSHEET,
            log_messages=["Started task", "Processing data", "Selection in progress"],
            settings_used={"algorithm": "maximin", "target_count": 100, "seed": 42},
            error_message="",
        )
        assert selection_record.run_report == RunReport()

        postgres_session.add(selection_record)
        postgres_session.commit()

        # Retrieve SelectionRunRecord
        retrieved_record = postgres_session.query(SelectionRunRecord).filter_by(task_id=task_id).first()

        assert retrieved_record is not None
        assert retrieved_record.assembly_id == assembly.id
        assert retrieved_record.task_id == task_id
        assert retrieved_record.status == SelectionRunStatus.RUNNING
        assert retrieved_record.task_type == SelectionTaskType.LOAD_GSHEET
        assert retrieved_record.log_messages == ["Started task", "Processing data", "Selection in progress"]
        assert retrieved_record.settings_used == {"algorithm": "maximin", "target_count": 100, "seed": 42}
        assert retrieved_record.error_message == ""
        assert isinstance(retrieved_record.created_at, datetime)
        assert retrieved_record.created_at.tzinfo is not None
        assert retrieved_record.completed_at is None
        assert retrieved_record.run_report == RunReport()

    def test_selection_run_record_defaults(self, postgres_session: Session):
        """Test that SelectionRunRecord default values work correctly."""
        # Create assembly first
        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        postgres_session.add(assembly)
        postgres_session.flush()

        # Create SelectionRunRecord with minimal data (defaults should apply)
        task_id = uuid.uuid4()
        selection_record = SelectionRunRecord(
            assembly_id=assembly.id,
            task_id=task_id,
            status=SelectionRunStatus.PENDING,
            task_type=SelectionTaskType.LOAD_GSHEET,
        )

        postgres_session.add(selection_record)
        postgres_session.commit()

        # Retrieve and check defaults
        retrieved_record = postgres_session.query(SelectionRunRecord).filter_by(task_id=task_id).first()

        assert retrieved_record.log_messages == []
        assert retrieved_record.settings_used == {}
        assert retrieved_record.error_message == ""
        assert retrieved_record.completed_at is None
        assert retrieved_record.run_report == RunReport()

    def test_selection_run_record_with_completion(self, postgres_session: Session):
        """Test SelectionRunRecord with completion timestamp."""
        # Create assembly first
        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        postgres_session.add(assembly)
        postgres_session.flush()

        # Create SelectionRunRecord
        task_id = uuid.uuid4()
        completed_time = datetime.now(UTC)
        selection_record = SelectionRunRecord(
            assembly_id=assembly.id,
            task_id=task_id,
            status=SelectionRunStatus.COMPLETED,
            task_type=SelectionTaskType.LOAD_GSHEET,
            log_messages=["Task started", "Selection completed successfully"],
            settings_used={"algorithm": "stratified", "target_count": 50},
            completed_at=completed_time,
        )

        postgres_session.add(selection_record)
        postgres_session.commit()

        # Retrieve and verify
        retrieved_record = postgres_session.query(SelectionRunRecord).filter_by(task_id=task_id).first()

        assert retrieved_record.status == SelectionRunStatus.COMPLETED
        assert retrieved_record.completed_at is not None
        assert isinstance(retrieved_record.completed_at, datetime)

    def test_selection_run_record_with_run_report_with_details(self, postgres_session: Session):
        """Test SelectionRunRecord with completion timestamp."""
        # Create assembly first
        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        postgres_session.add(assembly)
        postgres_session.flush()

        # Create SelectionRunRecord
        task_id = uuid.uuid4()
        completed_time = datetime.now(UTC)
        run_report = RunReport()
        run_report.add_line("Some line of text")
        run_report.add_table(["key", "val"], [["key1", 10], ["key2", 20.5], ["key3", "thirty"]])
        selection_record = SelectionRunRecord(
            assembly_id=assembly.id,
            task_id=task_id,
            status=SelectionRunStatus.COMPLETED,
            task_type=SelectionTaskType.LOAD_GSHEET,
            log_messages=["Task started", "Selection completed successfully"],
            settings_used={"algorithm": "stratified", "target_count": 50},
            completed_at=completed_time,
            run_report=run_report,
        )

        postgres_session.add(selection_record)
        postgres_session.commit()

        # Retrieve and verify
        retrieved_record = postgres_session.query(SelectionRunRecord).filter_by(task_id=task_id).first()

        retrieved_run_report_text = retrieved_record.run_report.as_text()
        assert "Some line of text" in retrieved_run_report_text

    def test_selection_run_record_with_run_report_with_errors(self, postgres_session: Session):
        """Test SelectionRunRecord with RunReport with errors in it."""
        # Create assembly first
        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        postgres_session.add(assembly)
        postgres_session.flush()

        # Create SelectionRunRecord
        task_id = uuid.uuid4()
        run_report = RunReport()
        features = CaseInsensitiveDict()
        features["feat1"] = CaseInsensitiveDict()
        features["feat1"]["value1"] = FeatureValueMinMax(min=2, max=4)
        quota_msgs = ["quota 1 problem", "quota 2 problem"]
        iq_error = InfeasibleQuotasError(features=features, output=quota_msgs)
        iq_error.args = (features, ["something", *quota_msgs])
        run_report.add_error(iq_error)
        run_report.add_error(SelectionMultilineError(["problemo 1", "problemo 2"]))
        selection_record = SelectionRunRecord(
            assembly_id=assembly.id,
            task_id=task_id,
            status=SelectionRunStatus.COMPLETED,
            task_type=SelectionTaskType.LOAD_GSHEET,
            log_messages=["Task started", "Selection hit an error"],
            settings_used={"algorithm": "stratified", "target_count": 50},
            run_report=run_report,
        )

        postgres_session.add(selection_record)
        postgres_session.commit()

        # Retrieve and verify
        retrieved_record = postgres_session.query(SelectionRunRecord).filter_by(task_id=task_id).first()

        retrieved_run_report_text = retrieved_record.run_report.as_text()
        assert "quota 1 problem" in retrieved_run_report_text
        assert "problemo 2" in retrieved_run_report_text

    def test_a_failure_on_infeasible_quotas_is_still_recognised_after_saving(self, postgres_session: Session):
        """The progress modal reads the saved report to decide whether to offer "Adjust targets"."""
        assembly = Assembly(title="Test Assembly", question="Test question?")
        postgres_session.add(assembly)
        postgres_session.flush()

        task_id = uuid.uuid4()
        run_report = RunReport()
        features = CaseInsensitiveDict()
        features["feat1"] = CaseInsensitiveDict()
        features["feat1"]["value1"] = FeatureValueMinMax(min=2, max=4)
        run_report.add_error(InfeasibleQuotasError(features=features, output=["lower the minimum"]))
        postgres_session.add(
            SelectionRunRecord(
                assembly_id=assembly.id,
                task_id=task_id,
                status=SelectionRunStatus.FAILED,
                task_type=SelectionTaskType.SELECT_FROM_DB,
                run_report=run_report,
            )
        )
        postgres_session.commit()
        postgres_session.expire_all()

        retrieved_record = postgres_session.query(SelectionRunRecord).filter_by(task_id=task_id).first()
        assert retrieved_record.failed_on_infeasible_targets is True

    def test_selection_run_record_with_error(self, postgres_session: Session):
        """Test SelectionRunRecord with error information."""
        # Create assembly first
        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        postgres_session.add(assembly)
        postgres_session.flush()

        # Create SelectionRunRecord with error
        task_id = uuid.uuid4()
        selection_record = SelectionRunRecord(
            assembly_id=assembly.id,
            task_id=task_id,
            status=SelectionRunStatus.FAILED,
            task_type=SelectionTaskType.LOAD_GSHEET,
            log_messages=["Task started", "Error occurred during processing"],
            settings_used={"algorithm": "maximin", "target_count": 200},
            error_message="Google Sheets API connection failed",
        )

        postgres_session.add(selection_record)
        postgres_session.commit()

        # Retrieve and verify
        retrieved_record = postgres_session.query(SelectionRunRecord).filter_by(task_id=task_id).first()

        assert retrieved_record.status == SelectionRunStatus.FAILED
        assert retrieved_record.error_message == "Google Sheets API connection failed"
        assert "Error occurred during processing" in retrieved_record.log_messages

    def test_selection_run_record_foreign_key_constraint(self, postgres_session: Session):
        """Test that foreign key constraint works for assembly_id."""
        # Try to create SelectionRunRecord without valid assembly
        task_id = uuid.uuid4()
        selection_record = SelectionRunRecord(
            assembly_id=uuid.uuid4(),  # Non-existent assembly
            task_id=task_id,
            status=SelectionRunStatus.PENDING,
            task_type=SelectionTaskType.LOAD_GSHEET,
        )

        postgres_session.add(selection_record)

        with pytest.raises(IntegrityError):  # Should raise foreign key constraint error
            postgres_session.commit()

    def test_cascade_delete_selection_run_records(self, postgres_session: Session):
        """Test that deleting an assembly cascades to its SelectionRunRecords."""
        # Create assembly
        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        postgres_session.add(assembly)
        postgres_session.flush()

        # Create multiple SelectionRunRecords
        record1 = SelectionRunRecord(
            assembly_id=assembly.id,
            task_id=uuid.uuid4(),
            status=SelectionRunStatus.COMPLETED,
            task_type=SelectionTaskType.LOAD_GSHEET,
        )
        record2 = SelectionRunRecord(
            assembly_id=assembly.id,
            task_id=uuid.uuid4(),
            status=SelectionRunStatus.RUNNING,
            task_type=SelectionTaskType.LOAD_GSHEET,
        )

        postgres_session.add(record1)
        postgres_session.add(record2)
        postgres_session.commit()

        # Verify records exist
        assert postgres_session.query(SelectionRunRecord).filter_by(assembly_id=assembly.id).count() == 2

        # Delete assembly
        postgres_session.delete(assembly)
        postgres_session.commit()

        # Verify SelectionRunRecords were cascade deleted
        assert postgres_session.query(SelectionRunRecord).filter_by(assembly_id=assembly.id).count() == 0

    @pytest.mark.filterwarnings("error::sqlalchemy.exc.SAWarning")
    def test_selection_run_record_task_id_primary_key(self, postgres_session: Session):
        """Test that task_id serves as primary key and must be unique."""
        # Create assembly first
        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        postgres_session.add(assembly)
        postgres_session.flush()

        # Create first SelectionRunRecord
        task_id = uuid.uuid4()
        record1 = SelectionRunRecord(
            assembly_id=assembly.id,
            task_id=task_id,
            status=SelectionRunStatus.RUNNING,
            task_type=SelectionTaskType.LOAD_GSHEET,
        )

        postgres_session.add(record1)
        postgres_session.commit()
        # Drop record1 from the identity map, so the clash is refused by the
        # database's primary key rather than by SQLAlchemy's session
        postgres_session.expunge(record1)

        # Try to create second SelectionRunRecord with same task_id
        record2 = SelectionRunRecord(
            assembly_id=assembly.id,
            task_id=task_id,  # Same task_id
            status=SelectionRunStatus.PENDING,
            task_type=SelectionTaskType.LOAD_GSHEET,
        )

        postgres_session.add(record2)

        with pytest.raises(IntegrityError):  # Should raise primary key constraint error
            postgres_session.commit()

    def test_selection_run_record_json_fields_empty(self, postgres_session: Session):
        """Test that JSON fields handle empty collections properly."""
        # Create assembly first
        future_date = date.today() + timedelta(days=30)
        assembly = Assembly(
            title="Test Assembly",
            question="Test question?",
            first_assembly_date=future_date,
        )

        postgres_session.add(assembly)
        postgres_session.flush()

        # Create SelectionRunRecord with explicitly empty JSON fields
        task_id = uuid.uuid4()
        selection_record = SelectionRunRecord(
            assembly_id=assembly.id,
            task_id=task_id,
            status=SelectionRunStatus.PENDING,
            task_type=SelectionTaskType.LOAD_GSHEET,
            log_messages=[],
            settings_used={},
        )

        postgres_session.add(selection_record)
        postgres_session.commit()

        # Retrieve and verify empty collections are preserved
        retrieved_record = postgres_session.query(SelectionRunRecord).filter_by(task_id=task_id).first()

        assert retrieved_record.log_messages == []
        assert retrieved_record.settings_used == {}
        assert isinstance(retrieved_record.log_messages, list)
        assert isinstance(retrieved_record.settings_used, dict)


class TestRegistrationPageORM:
    def test_registration_page_round_trips(self, postgres_session: Session):
        """RegistrationPage and RegistrationPageHtml can be saved and retrieved."""
        assembly = Assembly(title="Reg Page Assembly", status=AssemblyStatus.ACTIVE)
        postgres_session.add(assembly)
        postgres_session.commit()

        page = RegistrationPage(
            assembly_id=assembly.id,
            url_slug="reg-page-assembly",
            short_url_slug="rpa",
            thank_you_html="<p>thanks</p>",
        )
        html = RegistrationPageHtml(
            registration_page_id=page.id,
            form_html="<form>{{ csrf_form_element }} {{ form_action }}</form>",
            intro_html="<h1>{{ assembly_title }}</h1>",
        )
        postgres_session.add(page)
        postgres_session.add(html)
        postgres_session.commit()

        postgres_session.expire_all()

        retrieved_page = postgres_session.query(RegistrationPage).filter_by(id=page.id).first()
        assert retrieved_page is not None
        assert retrieved_page.assembly_id == assembly.id
        assert retrieved_page.url_slug == "reg-page-assembly"
        assert retrieved_page.short_url_slug == "rpa"
        assert retrieved_page.status is RegistrationPageStatus.TEST
        assert retrieved_page.activity == []
        assert retrieved_page.source_type is RegistrationPageSource.HTML
        assert retrieved_page.thank_you_html == "<p>thanks</p>"
        assert retrieved_page.created_at.tzinfo is not None
        assert retrieved_page.updated_at.tzinfo is not None

        retrieved_html = postgres_session.query(RegistrationPageHtml).filter_by(registration_page_id=page.id).first()
        assert retrieved_html is not None
        assert retrieved_html.form_html == "<form>{{ csrf_form_element }} {{ form_action }}</form>"
        assert retrieved_html.intro_html == "<h1>{{ assembly_title }}</h1>"
        assert retrieved_html.content_style is ContentStyle.GOVUK
        assert retrieved_html.form_updated_at.tzinfo is not None

    def test_registration_page_auto_reply_enabled_round_trips(self, postgres_session: Session):
        """A page with its auto-reply turned off reads back as off."""
        assembly = Assembly(title="Auto-reply Off Assembly", status=AssemblyStatus.ACTIVE)
        postgres_session.add(assembly)
        postgres_session.commit()
        page = RegistrationPage(assembly_id=assembly.id, url_slug="auto-reply-off", auto_reply_enabled=False)
        postgres_session.add(page)
        postgres_session.commit()

        postgres_session.expire_all()

        retrieved = postgres_session.query(RegistrationPage).filter_by(id=page.id).first()
        assert retrieved is not None
        assert retrieved.auto_reply_enabled is False
        assert retrieved.create_detached_copy().auto_reply_enabled is False

    def test_registration_page_auto_reply_enabled_defaults_to_on_in_the_database(self, postgres_session: Session):
        """A row written without the column, as the previous release writes them, has the auto-reply on."""
        assembly = Assembly(title="Old Release Assembly", status=AssemblyStatus.ACTIVE)
        postgres_session.add(assembly)
        postgres_session.commit()
        page_id = uuid.uuid4()
        postgres_session.execute(
            text(
                "INSERT INTO registration_pages (id, assembly_id, name, language, url_slug, short_url_slug, status, "
                "source_type, thank_you_html, activity, created_at, updated_at) "
                "VALUES (:id, :assembly_id, '', '', 'old-release', '', 'TEST', 'html', '', '[]', now(), now())"
            ),
            {"id": page_id, "assembly_id": assembly.id},
        )
        postgres_session.commit()

        retrieved = postgres_session.query(RegistrationPage).filter_by(id=page_id).first()
        assert retrieved is not None
        assert retrieved.auto_reply_enabled is True

    def test_registration_page_content_style_round_trips(self, postgres_session: Session):
        """A plain content style is stored as its value and read back as the enum."""
        assembly = Assembly(title="Style Assembly", status=AssemblyStatus.ACTIVE)
        postgres_session.add(assembly)
        postgres_session.commit()
        page = RegistrationPage(assembly_id=assembly.id, url_slug="style-assembly")
        html = RegistrationPageHtml(registration_page_id=page.id, content_style=ContentStyle.PLAIN)
        postgres_session.add(page)
        postgres_session.add(html)
        postgres_session.commit()

        postgres_session.expire_all()

        stored = postgres_session.execute(
            text("SELECT content_style FROM registration_page_html_sources WHERE id = :id"), {"id": html.id}
        ).scalar_one()
        assert stored == "plain"
        retrieved_html = postgres_session.query(RegistrationPageHtml).filter_by(registration_page_id=page.id).first()
        assert retrieved_html is not None
        assert retrieved_html.content_style is ContentStyle.PLAIN

    def test_registration_page_auto_generate_form_round_trips(self, postgres_session: Session):
        """The auto-generate switch is stored and read back."""
        assembly = Assembly(title="Auto Assembly", status=AssemblyStatus.ACTIVE)
        postgres_session.add(assembly)
        postgres_session.commit()
        page = RegistrationPage(assembly_id=assembly.id, url_slug="auto-assembly")
        html = RegistrationPageHtml(registration_page_id=page.id, auto_generate_form=True)
        postgres_session.add(page)
        postgres_session.add(html)
        postgres_session.commit()

        postgres_session.expire_all()

        retrieved_html = postgres_session.query(RegistrationPageHtml).filter_by(registration_page_id=page.id).first()
        assert retrieved_html is not None
        assert retrieved_html.auto_generate_form is True

    def test_registration_page_html_inserted_without_auto_generate_form_is_off(self, postgres_session: Session):
        """A row written by a release that predates the switch keeps its form as it is."""
        assembly = Assembly(title="Old Release Assembly", status=AssemblyStatus.ACTIVE)
        postgres_session.add(assembly)
        postgres_session.commit()
        page = RegistrationPage(assembly_id=assembly.id, url_slug="old-release-auto")
        postgres_session.add(page)
        postgres_session.commit()
        html_id = uuid.uuid4()
        postgres_session.execute(
            text(
                "INSERT INTO registration_page_html_sources "
                "(id, registration_page_id, form_html, intro_html, content_style, created_at, updated_at, "
                "form_updated_at) VALUES (:id, :page_id, '<form></form>', '', 'govuk', now(), now(), now())"
            ),
            {"id": html_id, "page_id": page.id},
        )
        postgres_session.commit()

        retrieved_html = postgres_session.query(RegistrationPageHtml).filter_by(id=html_id).first()
        assert retrieved_html is not None
        assert retrieved_html.auto_generate_form is False

    def test_registration_page_activity_round_trips(self, postgres_session: Session):
        """The activity JSON column round-trips RegistrationPageActivity dataclasses."""
        assembly = Assembly(title="Activity Assembly", status=AssemblyStatus.ACTIVE)
        postgres_session.add(assembly)
        postgres_session.commit()

        author_id = uuid.uuid4()
        when = datetime.now(UTC)
        page = RegistrationPage(
            assembly_id=assembly.id,
            url_slug="activity-assembly",
            status=RegistrationPageStatus.PUBLISHED,
            activity=[
                RegistrationPageActivity(
                    text="initial",
                    author_id=author_id,
                    created_at=when,
                    action=RegistrationPageAction.PUBLISH,
                ),
            ],
        )
        postgres_session.add(page)
        postgres_session.commit()
        postgres_session.expire_all()

        retrieved = postgres_session.query(RegistrationPage).filter_by(id=page.id).first()
        assert retrieved is not None
        assert retrieved.status is RegistrationPageStatus.PUBLISHED
        assert len(retrieved.activity) == 1
        entry = retrieved.activity[0]
        assert entry.action is RegistrationPageAction.PUBLISH
        assert entry.author_id == author_id
        assert entry.text == "initial"
        assert entry.created_at.tzinfo is not None

    def test_registration_page_cascade_delete_with_assembly(self, postgres_session: Session):
        """Deleting an assembly cascades to its registration page and HTML source."""
        assembly = Assembly(title="Cascade Assembly", status=AssemblyStatus.ACTIVE)
        postgres_session.add(assembly)
        postgres_session.commit()
        assembly_id = assembly.id

        page = RegistrationPage(assembly_id=assembly_id, url_slug="cascade-assembly")
        html = RegistrationPageHtml(registration_page_id=page.id, form_html="<form></form>")
        postgres_session.add(page)
        postgres_session.add(html)
        postgres_session.commit()
        page_id = page.id
        html_id = html.id

        postgres_session.execute(orm.assemblies.delete().where(orm.assemblies.c.id == assembly_id))
        postgres_session.commit()

        assert postgres_session.query(RegistrationPage).filter_by(id=page_id).count() == 0
        assert postgres_session.query(RegistrationPageHtml).filter_by(id=html_id).count() == 0
