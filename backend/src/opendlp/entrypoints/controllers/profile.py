"""ABOUTME: Profile management routes for users to view and edit their own account
ABOUTME: Handles profile viewing, editing, and password changes for self-service"""

from litestar import Controller, Request, get, post
from litestar.datastructures import FormMultiDict
from litestar.params import Body
from litestar.response import Redirect, Template

from opendlp import bootstrap
from opendlp.domain.users import User
from opendlp.entrypoints.forms import ChangeOwnPasswordForm, EditOwnProfileForm
from opendlp.service_layer.exceptions import InvalidCredentials, PasswordTooWeak
from opendlp.service_layer.security import password_validators_help_text_html
from opendlp.service_layer.user_service import change_own_password, update_own_profile
from opendlp.translations import gettext as _


class ProfileController(Controller):
    """Profile routes for user self-service."""

    path = "/profile"

    @get("/", sync_to_thread=False)
    def view(self, request: Request) -> Template:
        """View own profile."""
        return Template("profile/view.html")

    @get("/edit", sync_to_thread=False)
    def get_edit(self, request: Request) -> Template:
        """Display edit profile form."""
        user = request.user
        assert isinstance(user, User)

        form = EditOwnProfileForm(obj=user)
        return Template("profile/edit.html", context={"form": form})

    @post("/edit", sync_to_thread=False)
    def post_edit(
        self,
        request: Request,
        data: FormMultiDict = Body(media_type="application/x-www-form-urlencoded"),
    ) -> Template | Redirect:
        """Edit own profile."""
        user = request.user
        assert isinstance(user, User)

        form = EditOwnProfileForm(data, obj=user)

        if form.validate():
            try:
                uow = bootstrap.bootstrap()
                with uow:
                    update_own_profile(
                        uow=uow,
                        user_id=user.id,
                        first_name=form.first_name.data or "",
                        last_name=form.last_name.data or "",
                    )

                # TODO: Add flash message
                return Redirect(path="/profile")

            except Exception as e:
                if request.app.logger:
                    request.app.logger.error(f"Unexpected profile update error for user {user.id}: {e}")
                return Template(
                    "profile/edit.html",
                    context={"form": form, "error": _("An error occurred while updating your profile")},
                )

        return Template("profile/edit.html", context={"form": form})

    @get("/change-password", sync_to_thread=False)
    def get_change_password(self, request: Request) -> Template | Redirect:
        """Display change password form."""
        user = request.user
        assert isinstance(user, User)

        # OAuth users don't have passwords, redirect them to profile view
        if user.oauth_provider:
            # TODO: Add flash message
            return Redirect(path="/profile")

        form = ChangeOwnPasswordForm()
        return Template(
            "profile/change_password.html",
            context={"form": form, "password_help": password_validators_help_text_html()},
        )

    @post("/change-password", sync_to_thread=False)
    def post_change_password(
        self,
        request: Request,
        data: FormMultiDict = Body(media_type="application/x-www-form-urlencoded"),
    ) -> Template | Redirect:
        """Change own password."""
        user = request.user
        assert isinstance(user, User)

        # OAuth users don't have passwords, redirect them to profile view
        if user.oauth_provider:
            # TODO: Add flash message
            return Redirect(path="/profile")

        form = ChangeOwnPasswordForm(data)

        if form.validate():
            try:
                uow = bootstrap.bootstrap()
                with uow:
                    # After form validation, required fields are guaranteed to be non-None
                    assert form.current_password.data is not None
                    assert form.new_password.data is not None

                    change_own_password(
                        uow=uow,
                        user_id=user.id,
                        current_password=form.current_password.data,
                        new_password=form.new_password.data,
                    )

                # TODO: Add flash message
                return Redirect(path="/profile")

            except InvalidCredentials:
                return Template(
                    "profile/change_password.html",
                    context={
                        "form": form,
                        "password_help": password_validators_help_text_html(),
                        "error": _("Current password is incorrect"),
                    },
                )
            except PasswordTooWeak as e:
                return Template(
                    "profile/change_password.html",
                    context={
                        "form": form,
                        "password_help": password_validators_help_text_html(),
                        "error": _("New password is too weak: %(error)s", error=str(e)),
                    },
                )
            except Exception as e:
                if request.app.logger:
                    request.app.logger.error(f"Unexpected password change error for user {user.id}: {e}")
                return Template(
                    "profile/change_password.html",
                    context={
                        "form": form,
                        "password_help": password_validators_help_text_html(),
                        "error": _("An error occurred while changing your password"),
                    },
                )

        return Template(
            "profile/change_password.html",
            context={"form": form, "password_help": password_validators_help_text_html()},
        )
