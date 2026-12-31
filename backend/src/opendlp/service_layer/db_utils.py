import uuid
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from opendlp.adapters import database, orm
from opendlp.domain.activity_events import CreatedFrom, ProjectCreated
from opendlp.domain.activity_log import Actor
from opendlp.domain.assembly import Assembly
from opendlp.domain.user_invites import UserInvite, generate_invite_code
from opendlp.domain.users import User, UserAssemblyRole
from opendlp.domain.value_objects import AssemblyRole, AssemblyStatus, GlobalRole
from opendlp.service_layer.exceptions import UserAlreadyExists
from opendlp.service_layer.security import hash_password
from opendlp.service_layer.unit_of_work import SqlAlchemyUnitOfWork


def create_tables(engine: Engine) -> None:
    """Create all database tables.

    Args:
        engine: SQLAlchemy engine instance
    """
    try:
        orm.metadata.create_all(engine)
    except Exception as e:  # pragma: no cover
        raise database.DatabaseError(f"Failed to create tables: {e}") from e


def drop_tables(engine: Engine) -> None:
    """Drop all database tables.

    Args:
        engine: SQLAlchemy engine instance

    Warning:
        This will permanently delete all data in the database!
    """
    try:
        orm.metadata.drop_all(engine)
    except Exception as e:  # pragma: no cover
        raise database.DatabaseError(f"Failed to drop tables: {e}") from e


def seed_database(
    session_factory: sessionmaker,
) -> tuple[Iterable[tuple[User, str]], Iterable[UserInvite], Iterable[Assembly]]:
    """Seed the database with test data."""
    with SqlAlchemyUnitOfWork(session_factory) as uow:
        uow.act_as(Actor.system())
        # Check if data already exists
        admin_email = "admin@opendlp.example"
        admin_user_id = uuid.uuid4()
        existing_users = uow.users.all()
        if existing_users:
            raise UserAlreadyExists(admin_email)

        now = datetime.now(UTC)

        # Create admin user
        # Seeded users have email auto-confirmed since no confirmation email is sent
        admin_user = User(
            user_id=admin_user_id,
            email=admin_email,
            password_hash=hash_password("admin123"),
            first_name="Admin",
            last_name="User",
            global_role=GlobalRole.ADMIN,
            created_at=now,
            is_active=True,
            email_confirmed_at=now,
        )
        uow.users.add(admin_user)

        # Create organiser user
        organiser_user = User(
            user_id=uuid.uuid4(),
            email="organiser@opendlp.example",
            password_hash=hash_password("organiser123"),
            first_name="Sample",
            last_name="Organiser",
            global_role=GlobalRole.ORGANISER,
            created_at=now,
            is_active=True,
            email_confirmed_at=now,
        )
        uow.users.add(organiser_user)

        # Create regular user
        regular_user = User(
            user_id=uuid.uuid4(),
            email="user@opendlp.example",
            password_hash=hash_password("user123"),
            first_name="Regular",
            last_name="User",
            global_role=GlobalRole.USER,
            created_at=now,
            is_active=True,
            email_confirmed_at=now,
        )
        uow.users.add(regular_user)
        # we need to commit so that the following items can refer to these
        user_passwords = (
            (admin_user.create_detached_copy(), "admin123"),
            (organiser_user.create_detached_copy(), "organiser123"),
            (regular_user.create_detached_copy(), "user123"),
        )
        uow.flush()  # make sqlalchemy commit enough to get user IDs

        # Create some sample invites
        admin_invite = UserInvite(
            global_role=GlobalRole.ADMIN,
            created_by=admin_user_id,
            expires_in_hours=168,
            invite_id=uuid.uuid4(),
            code=generate_invite_code(),
            created_at=now,
            expires_at=now.replace(hour=23, minute=59, second=59) + timedelta(days=7),
        )
        uow.user_invites.add(admin_invite)

        organiser_invite = UserInvite(
            global_role=GlobalRole.ORGANISER,
            created_by=admin_user_id,
            expires_in_hours=168,
            invite_id=uuid.uuid4(),
            code=generate_invite_code(),
            created_at=now,
            expires_at=now.replace(hour=23, minute=59, second=59) + timedelta(days=7),
        )
        uow.user_invites.add(organiser_invite)

        user_invite = UserInvite(
            global_role=GlobalRole.USER,
            created_by=admin_user_id,
            expires_in_hours=168,
            invite_id=uuid.uuid4(),
            code=generate_invite_code(),
            created_at=now,
            expires_at=now.replace(hour=23, minute=59, second=59) + timedelta(days=7),
        )
        uow.user_invites.add(user_invite)

        # Create sample assembly. The organiser owns it, and is given the
        # assembly-manager role on it - otherwise logging in as the seeded
        # organiser shows an empty dashboard and looks broken.
        assembly = Assembly(
            assembly_id=uuid.uuid4(),
            title="Sample Citizens' Assembly",
            question="How can we improve public transportation in our city?",
            status=AssemblyStatus.ACTIVE,
            created_at=now,
            updated_at=now,
            created_by_user_id=organiser_user.id,
        )
        uow.assemblies.add(assembly)
        uow.record(ProjectCreated(assembly.id, how=CreatedFrom.BLANK))
        organiser_user.assembly_roles.append(
            UserAssemblyRole(
                user_id=organiser_user.id,
                assembly_id=assembly.id,
                role=AssemblyRole.ASSEMBLY_MANAGER,
                created_at=now,
            )
        )

        invites = (
            admin_invite.create_detached_copy(),
            organiser_invite.create_detached_copy(),
            user_invite.create_detached_copy(),
        )
        assemblies = (assembly.create_detached_copy(),)

        uow.commit()

    return user_passwords, invites, assemblies
