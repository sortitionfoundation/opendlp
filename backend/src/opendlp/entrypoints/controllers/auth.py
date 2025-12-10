"""ABOUTME: Authentication controllers for login, logout, and registration
ABOUTME: Handles user authentication flow with invite-based registration"""

from typing import ClassVar

import markdown
from litestar import Controller, Request, get, post
from litestar.datastructures import FormMultiDict
from litestar.params import Body
from litestar.response import Redirect, Template

from opendlp import bootstrap
from opendlp.domain.user_data_agreement import get_user_data_agreement_content
from opendlp.entrypoints.forms import LoginForm, RegistrationForm
from opendlp.service_layer.exceptions import InvalidCredentials, InvalidInvite, PasswordTooWeak, UserAlreadyExists
from opendlp.service_layer.security import password_validators_help_text_html
from opendlp.service_layer.user_service import authenticate_user, create_user
from opendlp.translations import gettext as _


class AuthController(Controller):
    """Authentication routes."""

    path = "/auth"
    # Exclude from authentication - these are public routes
    opt: ClassVar[dict[str, bool]] = {"exclude_from_auth": True}  # type: ignore[misc]

    @get("/login", sync_to_thread=False)
    def get_login(self, request: Request) -> Template | Redirect:
        """Display login form."""
        # Redirect if already logged in
        if request.user:
            return Redirect(path="/")

        form = LoginForm()
        return Template("auth/login.html", context={"form": form})

    @post("/login", sync_to_thread=False)
    def post_login(
        self,
        request: Request,
        data: FormMultiDict = Body(media_type="application/x-www-form-urlencoded"),
    ) -> Template | Redirect:
        """Process login form."""
        # Redirect if already logged in
        if request.user:
            return Redirect(path="/")

        form = LoginForm(data)

        if form.validate():
            try:
                uow = bootstrap.bootstrap()
                with uow:
                    # After form validation, these fields are guaranteed to be non-None
                    assert form.email.data is not None
                    assert form.password.data is not None
                    user = authenticate_user(uow, form.email.data, form.password.data)

                    # Set user_id in session (Litestar SessionAuth uses this)
                    request.session["user_id"] = str(user.id)

                    # Redirect to next page if specified, otherwise dashboard
                    next_page = request.query_params.get("next")
                    if next_page and next_page.startswith("/"):
                        return Redirect(path=next_page)
                    return Redirect(path="/")

            except InvalidCredentials:
                # Pass error message to template
                return Template(
                    "auth/login.html",
                    context={"form": form, "error": _("Invalid email or password.")},
                )
            except Exception as e:
                if request.app.logger:
                    request.app.logger.error(f"Login error: {e}")
                return Template(
                    "auth/login.html",
                    context={"form": form, "error": _("An error occurred during login. Please try again.")},
                )

        return Template("auth/login.html", context={"form": form})

    @get("/logout", sync_to_thread=False)
    def logout(self, request: Request) -> Redirect:
        """User logout."""
        # Clear the session
        request.clear_session()
        # Flash message will be added when we implement flash messages
        return Redirect(path="/")

    @get("/register", sync_to_thread=False)
    def get_register(self, request: Request) -> Template | Redirect:
        """Display registration form."""
        # Redirect if already logged in
        if request.user:
            return Redirect(path="/")

        form = RegistrationForm()
        return Template(
            "auth/register.html",
            context={"form": form, "password_help": password_validators_help_text_html()},
        )

    @get("/register/{invite_code:str}", sync_to_thread=False)
    def get_register_with_code(self, request: Request, invite_code: str) -> Template | Redirect:
        """Display registration form with pre-populated invite code."""
        # Redirect if already logged in
        if request.user:
            return Redirect(path="/")

        form = RegistrationForm()
        # Pre-populate invite code from URL
        if invite_code and not form.invite_code.data:
            form.invite_code.data = invite_code

        return Template(
            "auth/register.html",
            context={"form": form, "password_help": password_validators_help_text_html()},
        )

    @post("/register", sync_to_thread=False)
    def post_register(
        self,
        request: Request,
        data: FormMultiDict = Body(media_type="application/x-www-form-urlencoded"),
    ) -> Template | Redirect:
        """Process registration form."""
        # Redirect if already logged in
        if request.user:
            return Redirect(path="/")

        form = RegistrationForm(data)

        if form.validate():
            try:
                uow = bootstrap.bootstrap()
                with uow:
                    # After form validation, required fields are guaranteed to be non-None
                    assert form.email.data is not None
                    assert form.password.data is not None
                    assert form.invite_code.data is not None
                    user = create_user(
                        uow=uow,
                        email=form.email.data,
                        password=form.password.data,
                        invite_code=form.invite_code.data,
                        first_name=form.first_name.data or "",
                        last_name=form.last_name.data or "",
                        accept_data_agreement=form.accept_data_agreement.data or False,
                    )

                    # Log the user in immediately after registration by setting session
                    request.session["user_id"] = str(user.id)
                    # Flash message will be added when we implement flash messages
                    return Redirect(path="/")

            except UserAlreadyExists as e:
                return Template(
                    "auth/register.html",
                    context={
                        "form": form,
                        "password_help": password_validators_help_text_html(),
                        "error": str(e),
                    },
                )
            except InvalidInvite as e:
                return Template(
                    "auth/register.html",
                    context={
                        "form": form,
                        "password_help": password_validators_help_text_html(),
                        "error": str(e),
                    },
                )
            except PasswordTooWeak as e:
                return Template(
                    "auth/register.html",
                    context={
                        "form": form,
                        "password_help": password_validators_help_text_html(),
                        "error": _("Password is too weak: %(error)s", error=str(e)),
                    },
                )
            except Exception as e:
                if request.app.logger:
                    request.app.logger.error(f"Registration error: {e}")
                return Template(
                    "auth/register.html",
                    context={
                        "form": form,
                        "password_help": password_validators_help_text_html(),
                        "error": _("An error occurred during registration. Please try again."),
                    },
                )

        return Template(
            "auth/register.html",
            context={"form": form, "password_help": password_validators_help_text_html()},
        )

    @post("/register/{invite_code:str}", sync_to_thread=False)
    def post_register_with_code(
        self,
        request: Request,
        invite_code: str,
        data: FormMultiDict = Body(media_type="application/x-www-form-urlencoded"),
    ) -> Template | Redirect:
        """Process registration form with invite code from URL."""
        # Redirect if already logged in
        if request.user:
            return Redirect(path="/")

        # Pre-populate invite code if not in form data
        form_dict = dict(data.multi_items())
        if "invite_code" not in form_dict or not form_dict["invite_code"]:
            form_dict["invite_code"] = [invite_code]

        form = RegistrationForm(FormMultiDict(form_dict))

        if form.validate():
            try:
                uow = bootstrap.bootstrap()
                with uow:
                    # After form validation, required fields are guaranteed to be non-None
                    assert form.email.data is not None
                    assert form.password.data is not None
                    assert form.invite_code.data is not None
                    user = create_user(
                        uow=uow,
                        email=form.email.data,
                        password=form.password.data,
                        invite_code=form.invite_code.data,
                        first_name=form.first_name.data or "",
                        last_name=form.last_name.data or "",
                        accept_data_agreement=form.accept_data_agreement.data or False,
                    )

                    # Log the user in immediately after registration by setting session
                    request.session["user_id"] = str(user.id)
                    return Redirect(path="/")

            except UserAlreadyExists as e:
                return Template(
                    "auth/register.html",
                    context={
                        "form": form,
                        "password_help": password_validators_help_text_html(),
                        "error": str(e),
                    },
                )
            except InvalidInvite as e:
                return Template(
                    "auth/register.html",
                    context={
                        "form": form,
                        "password_help": password_validators_help_text_html(),
                        "error": str(e),
                    },
                )
            except PasswordTooWeak as e:
                return Template(
                    "auth/register.html",
                    context={
                        "form": form,
                        "password_help": password_validators_help_text_html(),
                        "error": _("Password is too weak: %(error)s", error=str(e)),
                    },
                )
            except Exception as e:
                if request.app.logger:
                    request.app.logger.error(f"Registration error: {e}")
                return Template(
                    "auth/register.html",
                    context={
                        "form": form,
                        "password_help": password_validators_help_text_html(),
                        "error": _("An error occurred during registration. Please try again."),
                    },
                )

        return Template(
            "auth/register.html",
            context={"form": form, "password_help": password_validators_help_text_html()},
        )

    @get("/user-data-agreement", sync_to_thread=False)
    def user_data_agreement(self, request: Request) -> Template:
        """Display the user data agreement."""
        # TODO: Get locale from request when we add i18n support
        language_code = "en"

        try:
            markdown_content = get_user_data_agreement_content(language_code)
            html_content = markdown.markdown(markdown_content)
        except KeyError:
            # Fallback to English if language not available
            markdown_content = get_user_data_agreement_content("en")
            html_content = markdown.markdown(markdown_content)

        return Template("auth/user_data_agreement.html", context={"agreement_content": html_content})
