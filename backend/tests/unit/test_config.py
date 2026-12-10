"""ABOUTME: Unit tests for OpenDLP configuration module
ABOUTME: Tests environment variable loading and configuration class behavior"""

import uuid
from typing import ClassVar

import pytest

from opendlp.config import (
    REDIS_SOCKET_CONNECT_TIMEOUT_SECONDS,
    REDIS_SOCKET_TIMEOUT_SECONDS,
    FlaskConfig,
    FlaskProductionConfig,
    FlaskTestConfig,
    InvalidConfig,
    RedisCfg,
    dev_tools_enabled,
    get_application_url,
    get_config,
    get_data_agreement_version,
    get_max_content_length,
    get_max_csv_upload_bytes,
    get_max_csv_upload_mb,
    get_max_documents_per_assembly,
    get_max_image_upload_bytes,
    get_max_image_upload_mb,
    get_max_images_per_assembly,
    get_max_pdf_upload_bytes,
    get_max_pdf_upload_mb,
    get_monitor_assembly_id,
    get_monitor_health_max_age_minutes,
    get_monitor_user_id,
    get_registration_form_html_max_bytes,
    get_registration_image_max_edge_px,
    get_registration_intro_html_max_bytes,
    get_registration_thank_you_html_max_bytes,
    get_secret_key,
    get_task_timeout_hours,
    get_terms_version,
    terms_in_force,
    to_bool,
)


class TestToBool:
    test_values: ClassVar = [
        ("true", True),
        ("True", True),
        ("TRUE", True),
        ("false", False),
        ("False", False),
        ("FALSE", False),
        ("1", True),
        ("0", False),
        ("yes", True),
        ("YES", True),
        ("no", False),
        ("NO", False),
        ("on", True),
        ("ON", True),
        ("off", False),
        ("OFF", False),
        ("", False),
        (None, False),
        ("  true  ", True),  # Test whitespace handling
    ]

    @pytest.mark.parametrize(("bool_str", "expected"), test_values)
    def test_to_bool(self, bool_str: str, expected: bool):
        assert to_bool(bool_str) == expected

    def test_to_bool_raises_on_bad_value(self):
        with pytest.raises(ValueError):
            to_bool("invalid")


class TestFlaskConfigClass:
    """Test the base Config class."""

    def test_config_defaults(self, temp_env_vars, clear_env_vars):
        """Test that Config loads expected default values."""
        # Clear FLASK_ENV to test defaults
        clear_env_vars(
            "DB_URI",
            "DB_HOST",
            "DB_PORT",
            "DB_PASSWORD",
            "DB_NAME",
            "SECRET_KEY",
            "OAUTH_GOOGLE_CLIENT_ID",
            "OAUTH_GOOGLE_CLIENT_SECRET",
        )
        temp_env_vars(FLASK_ENV="development")

        config = FlaskConfig()

        assert (
            config.SQLALCHEMY_DATABASE_URI
            == "postgresql://opendlp:abc123@localhost:54321/opendlp"  # pragma: allowlist secret
        )
        assert config.SECRET_KEY == "dev-secret-key-change-in-production"  # pragma: allowlist secret
        assert config.FLASK_ENV == "development"
        assert config.INVITE_EXPIRY_HOURS == 168
        assert config.OAUTH_GOOGLE_CLIENT_ID == ""
        assert config.OAUTH_GOOGLE_CLIENT_SECRET == ""

    def test_config_with_env_vars(self, temp_env_vars, clear_env_vars):
        """Test that Config loads from environment variables."""
        clear_env_vars("DB_URI")  # a whole-URI setting would override the parts below
        temp_env_vars(
            DB_HOST="db.server.net",
            DB_PASSWORD="db-secret",  # pragma: allowlist secret
            DB_PORT="5432",
            SECRET_KEY="test-secret",  # pragma: allowlist secret
            FLASK_ENV="production",
            INVITE_EXPIRY_HOURS="72",
            OAUTH_GOOGLE_CLIENT_ID="test-client-id",
            OAUTH_GOOGLE_CLIENT_SECRET="test-client-secret",  # pragma: allowlist secret
        )

        config = FlaskConfig()

        assert (
            config.SQLALCHEMY_DATABASE_URI
            == "postgresql://opendlp:db-secret@db.server.net:5432/opendlp"  # pragma: allowlist secret
        )
        assert config.SECRET_KEY == "test-secret"  # pragma: allowlist secret
        assert config.FLASK_ENV == "production"
        assert config.INVITE_EXPIRY_HOURS == 72
        assert config.OAUTH_GOOGLE_CLIENT_ID == "test-client-id"
        assert config.OAUTH_GOOGLE_CLIENT_SECRET == "test-client-secret"  # pragma: allowlist secret


class TestMicrosoftApplicationId:
    """Test OAUTH_MICROSOFT_APPLICATION_ID, used by the publisher domain verification file."""

    def test_defaults_to_empty_string(self, clear_env_vars):
        clear_env_vars("OAUTH_MICROSOFT_APPLICATION_ID")

        assert FlaskConfig().OAUTH_MICROSOFT_APPLICATION_ID == ""

    def test_loads_from_env_var(self, temp_env_vars):
        temp_env_vars(OAUTH_MICROSOFT_APPLICATION_ID="11111111-2222-3333-4444-555555555555")

        assert FlaskConfig().OAUTH_MICROSOFT_APPLICATION_ID == "11111111-2222-3333-4444-555555555555"


class TestFlaskTestConfig:
    """Test the FlaskTestConfig class."""

    def test_test_config_overrides(self, clear_env_vars):
        """Test that FlaskTestConfig overrides appropriate values."""
        clear_env_vars("DB_URI", "DB_HOST", "DB_PORT", "DB_PASSWORD", "DB_NAME", "SECRET_KEY")
        config = FlaskTestConfig()

        assert (
            config.SQLALCHEMY_DATABASE_URI
            == "postgresql://opendlp:abc123@localhost:54322/opendlp"  # pragma: allowlist secret
        )
        assert config.SECRET_KEY == "test-secret-key-aockgn298zx081238"  # pragma: allowlist secret
        assert config.FLASK_ENV == "testing"
        # Should inherit other defaults
        assert config.INVITE_EXPIRY_HOURS == 168


class TestFlaskProductionConfig:
    """Test the FlaskProductionConfig class."""

    def test_production_config_with_secret_key(self, temp_env_vars):
        """Test that ProductionConfig works with proper SECRET_KEY."""
        temp_env_vars(SECRET_KEY="production-secret-key", EMAIL_ADAPTER="smtp")  # pragma: allowlist secret

        config = FlaskProductionConfig()

        assert config.SECRET_KEY == "production-secret-key"  # pragma: allowlist secret

    def test_production_config_without_secret_key(self, clear_env_vars):
        """Test that ProductionConfig raises error without proper SECRET_KEY."""
        clear_env_vars("SECRET_KEY")
        with pytest.raises(InvalidConfig, match="SECRET_KEY must be set in production"):
            FlaskProductionConfig()

    def test_production_config_rejects_console_email_adapter(self, temp_env_vars):
        """The console adapter prints recipient PII to stdout, so it is rejected in production."""
        temp_env_vars(SECRET_KEY="production-secret-key", EMAIL_ADAPTER="console")  # pragma: allowlist secret
        with pytest.raises(InvalidConfig, match="EMAIL_ADAPTER must not be 'console' in production"):
            FlaskProductionConfig()


class TestGetConfig:
    """Test the get_config function."""

    def test_get_config_development(self, temp_env_vars):
        """Test get_config returns Config for development."""
        temp_env_vars(FLASK_ENV="development")

        config = get_config()

        assert isinstance(config, FlaskConfig)
        assert not isinstance(config, FlaskTestConfig)
        assert not isinstance(config, FlaskProductionConfig)

    @pytest.mark.parametrize(
        ("name", "klass"),
        [
            ("testing", FlaskTestConfig),
            ("testing_postgres", FlaskTestConfig),
        ],
    )
    def test_get_config_testing(self, name, klass, temp_env_vars):
        """Test get_config returns TestConfig for testing."""
        temp_env_vars(FLASK_ENV=name)

        config = get_config()

        assert isinstance(config, klass)

    def test_get_config_production(self, temp_env_vars):
        """Test get_config returns ProductionConfig for production."""
        temp_env_vars(
            FLASK_ENV="production",
            SECRET_KEY="production-secret",  # pragma: allowlist secret
            EMAIL_ADAPTER="smtp",
        )

        config = get_config()

        assert isinstance(config, FlaskProductionConfig)

    def test_get_config_default(self, clear_env_vars):
        """Test get_config returns Config by default."""
        # Remove FLASK_ENV if present
        clear_env_vars("FLASK_ENV")

        config = get_config()
        assert isinstance(config, FlaskConfig)
        assert not isinstance(config, FlaskTestConfig)
        assert not isinstance(config, FlaskProductionConfig)


class TestGetApplicationUrl:
    def test_empty_when_not_set(self, clear_env_vars):
        clear_env_vars("APPLICATION_URL")
        assert get_application_url() == ""

    def test_returns_the_value(self, temp_env_vars):
        temp_env_vars(APPLICATION_URL="https://opendlp.example.org")
        assert get_application_url() == "https://opendlp.example.org"

    def test_strips_trailing_slash_and_whitespace(self, temp_env_vars):
        temp_env_vars(APPLICATION_URL=" https://opendlp.example.org/ ")
        assert get_application_url() == "https://opendlp.example.org"


@pytest.mark.parametrize(
    ("getter", "env_key"),
    [(get_terms_version, "TERMS_VERSION"), (get_data_agreement_version, "DATA_AGREEMENT_VERSION")],
)
class TestDocumentVersions:
    """The versions of the Terms and Conditions and the data agreement that sign-up records."""

    def test_the_first_version_when_unset(self, clear_env_vars, getter, env_key):
        clear_env_vars(env_key)
        assert getter() == "1"

    def test_the_configured_version(self, temp_env_vars, getter, env_key):
        temp_env_vars(**{env_key: " 2026-12 "})
        assert getter() == "2026-12"

    def test_a_blank_version_counts_as_unset(self, temp_env_vars, getter, env_key):
        temp_env_vars(**{env_key: "  "})
        assert getter() == "1"


class TestTermsInForce:
    """Sign-up asks for the Terms and Conditions only once there is a page for them."""

    def test_no_terms_while_the_address_is_unset(self, clear_env_vars):
        clear_env_vars("HELP_SITE_TERMS", "TERMS_VERSION")
        assert terms_in_force() is False

    def test_a_blank_address_counts_as_unset(self, temp_env_vars):
        temp_env_vars(HELP_SITE_TERMS="  ")
        assert terms_in_force() is False

    def test_terms_once_the_address_is_set(self, temp_env_vars, clear_env_vars):
        clear_env_vars("TERMS_VERSION")
        temp_env_vars(HELP_SITE_TERMS="https://example.org/terms/")
        assert terms_in_force() is True

    def test_version_0_switches_them_off_while_the_address_stays(self, temp_env_vars):
        temp_env_vars(HELP_SITE_TERMS="https://example.org/terms/", TERMS_VERSION="0")
        assert terms_in_force() is False


class TestGetTaskTimeoutHours:
    """Test the get_task_timeout_hours function."""

    def test_returns_default_when_not_set(self, clear_env_vars):
        """Test that function returns 24 (default) when TASK_TIMEOUT_HOURS is not set."""
        clear_env_vars("TASK_TIMEOUT_HOURS")
        assert get_task_timeout_hours() == 24

    def test_returns_default_when_empty_string(self, temp_env_vars):
        """Test that function returns 24 (default) when TASK_TIMEOUT_HOURS is empty."""
        temp_env_vars(TASK_TIMEOUT_HOURS="")
        assert get_task_timeout_hours() == 24

    def test_returns_valid_positive_integer(self, temp_env_vars):
        """Test that function returns the value when set to a valid positive integer."""
        temp_env_vars(TASK_TIMEOUT_HOURS="6")
        assert get_task_timeout_hours() == 6

    def test_returns_default_for_invalid_value(self, temp_env_vars):
        """Test that function returns default and logs warning for invalid value."""
        temp_env_vars(TASK_TIMEOUT_HOURS="not-a-number")
        assert get_task_timeout_hours() == 24

    def test_returns_default_for_zero(self, temp_env_vars):
        """Test that function returns default for zero value."""
        temp_env_vars(TASK_TIMEOUT_HOURS="0")
        assert get_task_timeout_hours() == 24

    def test_returns_default_for_negative(self, temp_env_vars):
        """Test that function returns default for negative value."""
        temp_env_vars(TASK_TIMEOUT_HOURS="-5")
        assert get_task_timeout_hours() == 24


class TestMonitorConfig:
    """Test the monitoring-related configuration helpers."""

    def test_assembly_id_returns_none_when_unset(self, clear_env_vars):
        clear_env_vars("MONITOR_ASSEMBLY_ID")
        assert get_monitor_assembly_id() is None

    def test_assembly_id_returns_none_for_invalid_uuid(self, temp_env_vars, caplog):
        temp_env_vars(MONITOR_ASSEMBLY_ID="not-a-uuid")
        with caplog.at_level("WARNING"):
            assert get_monitor_assembly_id() is None
        warnings = [r for r in caplog.records if r.levelname == "WARNING"]
        assert len(warnings) == 1
        assert "MONITOR_ASSEMBLY_ID" in warnings[0].message

    def test_assembly_id_returns_uuid_for_valid_value(self, temp_env_vars):
        valid = uuid.uuid4()
        temp_env_vars(MONITOR_ASSEMBLY_ID=str(valid))
        assert get_monitor_assembly_id() == valid

    def test_user_id_returns_none_when_unset(self, clear_env_vars):
        clear_env_vars("MONITOR_USER_ID")
        assert get_monitor_user_id() is None

    def test_user_id_returns_none_for_invalid_uuid(self, temp_env_vars, caplog):
        temp_env_vars(MONITOR_USER_ID="not-a-uuid")
        with caplog.at_level("WARNING"):
            assert get_monitor_user_id() is None
        warnings = [r for r in caplog.records if r.levelname == "WARNING"]
        assert len(warnings) == 1
        assert "MONITOR_USER_ID" in warnings[0].message

    def test_user_id_returns_uuid_for_valid_value(self, temp_env_vars):
        valid = uuid.uuid4()
        temp_env_vars(MONITOR_USER_ID=str(valid))
        assert get_monitor_user_id() == valid

    def test_max_age_returns_default_when_unset(self, clear_env_vars):
        clear_env_vars("MONITOR_HEALTH_MAX_AGE_MINUTES")
        assert get_monitor_health_max_age_minutes() == 45

    def test_max_age_returns_default_for_non_integer(self, temp_env_vars, caplog):
        temp_env_vars(MONITOR_HEALTH_MAX_AGE_MINUTES="not-an-int")
        with caplog.at_level("WARNING"):
            assert get_monitor_health_max_age_minutes() == 45
        warnings = [r for r in caplog.records if r.levelname == "WARNING"]
        assert len(warnings) == 1
        assert "MONITOR_HEALTH_MAX_AGE_MINUTES" in warnings[0].message

    def test_max_age_returns_value_when_valid(self, temp_env_vars):
        temp_env_vars(MONITOR_HEALTH_MAX_AGE_MINUTES="90")
        assert get_monitor_health_max_age_minutes() == 90


class TestGetMaxCsvUploadMb:
    """Test the get_max_csv_upload_mb function."""

    def test_returns_default_when_not_set(self, clear_env_vars):
        clear_env_vars("MAX_CSV_UPLOAD_MB")
        assert get_max_csv_upload_mb() == 50

    def test_returns_default_when_empty_string(self, temp_env_vars):
        temp_env_vars(MAX_CSV_UPLOAD_MB="")
        assert get_max_csv_upload_mb() == 50

    def test_returns_set_value(self, temp_env_vars):
        temp_env_vars(MAX_CSV_UPLOAD_MB="100")
        assert get_max_csv_upload_mb() == 100

    def test_invalid_string_falls_back_to_default(self, temp_env_vars):
        temp_env_vars(MAX_CSV_UPLOAD_MB="not-a-number")
        assert get_max_csv_upload_mb() == 50

    def test_clamps_below_minimum(self, temp_env_vars):
        temp_env_vars(MAX_CSV_UPLOAD_MB="0")
        assert get_max_csv_upload_mb() == 1

    def test_clamps_above_ceiling(self, temp_env_vars):
        temp_env_vars(MAX_CSV_UPLOAD_MB="9999")
        assert get_max_csv_upload_mb() == 500

    def test_bytes_helper_multiplies_by_1024_squared(self, temp_env_vars):
        temp_env_vars(MAX_CSV_UPLOAD_MB="3")
        assert get_max_csv_upload_bytes() == 3 * 1024 * 1024


class TestGetRegistrationFormHtmlMaxBytes:
    """Test the get_registration_form_html_max_bytes function."""

    def test_returns_default_when_not_set(self, clear_env_vars):
        clear_env_vars("REGISTRATION_FORM_HTML_MAX_BYTES")
        assert get_registration_form_html_max_bytes() == 204800

    def test_returns_default_when_empty_string(self, temp_env_vars):
        temp_env_vars(REGISTRATION_FORM_HTML_MAX_BYTES="")
        assert get_registration_form_html_max_bytes() == 204800

    def test_returns_set_value(self, temp_env_vars):
        temp_env_vars(REGISTRATION_FORM_HTML_MAX_BYTES="300000")
        assert get_registration_form_html_max_bytes() == 300000

    def test_invalid_string_falls_back_to_default(self, temp_env_vars):
        temp_env_vars(REGISTRATION_FORM_HTML_MAX_BYTES="not-a-number")
        assert get_registration_form_html_max_bytes() == 204800

    def test_clamps_below_minimum(self, temp_env_vars):
        temp_env_vars(REGISTRATION_FORM_HTML_MAX_BYTES="10")
        assert get_registration_form_html_max_bytes() == 1024

    def test_clamps_above_ceiling(self, temp_env_vars):
        temp_env_vars(REGISTRATION_FORM_HTML_MAX_BYTES="99999999")
        assert get_registration_form_html_max_bytes() == 10 * 1024 * 1024


class TestGetRegistrationIntroHtmlMaxBytes:
    """Test the get_registration_intro_html_max_bytes function."""

    def test_returns_default_when_not_set(self, clear_env_vars):
        clear_env_vars("REGISTRATION_INTRO_HTML_MAX_BYTES")
        assert get_registration_intro_html_max_bytes() == 204800

    def test_returns_set_value(self, temp_env_vars):
        temp_env_vars(REGISTRATION_INTRO_HTML_MAX_BYTES="300000")
        assert get_registration_intro_html_max_bytes() == 300000

    def test_invalid_string_falls_back_to_default(self, temp_env_vars):
        temp_env_vars(REGISTRATION_INTRO_HTML_MAX_BYTES="not-a-number")
        assert get_registration_intro_html_max_bytes() == 204800

    def test_clamps_to_bounds(self, temp_env_vars):
        temp_env_vars(REGISTRATION_INTRO_HTML_MAX_BYTES="10")
        assert get_registration_intro_html_max_bytes() == 1024
        temp_env_vars(REGISTRATION_INTRO_HTML_MAX_BYTES="99999999")
        assert get_registration_intro_html_max_bytes() == 10 * 1024 * 1024


class TestGetRegistrationThankYouHtmlMaxBytes:
    """Test the get_registration_thank_you_html_max_bytes function."""

    def test_returns_default_when_not_set(self, clear_env_vars):
        clear_env_vars("REGISTRATION_THANK_YOU_HTML_MAX_BYTES")
        assert get_registration_thank_you_html_max_bytes() == 51200

    def test_returns_default_when_empty_string(self, temp_env_vars):
        temp_env_vars(REGISTRATION_THANK_YOU_HTML_MAX_BYTES="")
        assert get_registration_thank_you_html_max_bytes() == 51200

    def test_returns_set_value(self, temp_env_vars):
        temp_env_vars(REGISTRATION_THANK_YOU_HTML_MAX_BYTES="80000")
        assert get_registration_thank_you_html_max_bytes() == 80000

    def test_invalid_string_falls_back_to_default(self, temp_env_vars):
        temp_env_vars(REGISTRATION_THANK_YOU_HTML_MAX_BYTES="not-a-number")
        assert get_registration_thank_you_html_max_bytes() == 51200

    def test_clamps_below_minimum(self, temp_env_vars):
        temp_env_vars(REGISTRATION_THANK_YOU_HTML_MAX_BYTES="10")
        assert get_registration_thank_you_html_max_bytes() == 1024

    def test_clamps_above_ceiling(self, temp_env_vars):
        temp_env_vars(REGISTRATION_THANK_YOU_HTML_MAX_BYTES="99999999")
        assert get_registration_thank_you_html_max_bytes() == 10 * 1024 * 1024


class TestGetMaxImageUploadMb:
    """Test the get_max_image_upload_mb / _bytes functions."""

    def test_returns_default_when_not_set(self, clear_env_vars):
        clear_env_vars("MAX_IMAGE_UPLOAD_MB")
        assert get_max_image_upload_mb() == 10

    def test_returns_default_when_empty_string(self, temp_env_vars):
        temp_env_vars(MAX_IMAGE_UPLOAD_MB="")
        assert get_max_image_upload_mb() == 10

    def test_returns_set_value(self, temp_env_vars):
        temp_env_vars(MAX_IMAGE_UPLOAD_MB="5")
        assert get_max_image_upload_mb() == 5

    def test_invalid_string_falls_back_to_default(self, temp_env_vars):
        temp_env_vars(MAX_IMAGE_UPLOAD_MB="not-a-number")
        assert get_max_image_upload_mb() == 10

    def test_clamps_below_minimum(self, temp_env_vars):
        temp_env_vars(MAX_IMAGE_UPLOAD_MB="0")
        assert get_max_image_upload_mb() == 1

    def test_clamps_above_ceiling(self, temp_env_vars):
        temp_env_vars(MAX_IMAGE_UPLOAD_MB="999")
        assert get_max_image_upload_mb() == 25

    def test_bytes_helper_multiplies_by_1024_squared(self, temp_env_vars):
        temp_env_vars(MAX_IMAGE_UPLOAD_MB="3")
        assert get_max_image_upload_bytes() == 3 * 1024 * 1024


class TestGetRegistrationImageMaxEdgePx:
    """Test the get_registration_image_max_edge_px function."""

    def test_returns_default_when_not_set(self, clear_env_vars):
        clear_env_vars("REGISTRATION_IMAGE_MAX_EDGE_PX")
        assert get_registration_image_max_edge_px() == 2048

    def test_returns_set_value(self, temp_env_vars):
        temp_env_vars(REGISTRATION_IMAGE_MAX_EDGE_PX="1024")
        assert get_registration_image_max_edge_px() == 1024

    def test_invalid_string_falls_back_to_default(self, temp_env_vars):
        temp_env_vars(REGISTRATION_IMAGE_MAX_EDGE_PX="huge")
        assert get_registration_image_max_edge_px() == 2048

    def test_clamps_below_minimum(self, temp_env_vars):
        temp_env_vars(REGISTRATION_IMAGE_MAX_EDGE_PX="10")
        assert get_registration_image_max_edge_px() == 256

    def test_clamps_above_ceiling(self, temp_env_vars):
        temp_env_vars(REGISTRATION_IMAGE_MAX_EDGE_PX="99999")
        assert get_registration_image_max_edge_px() == 4096


class TestGetMaxImagesPerAssembly:
    """Test the get_max_images_per_assembly function."""

    def test_returns_default_when_not_set(self, clear_env_vars):
        clear_env_vars("MAX_IMAGES_PER_ASSEMBLY", "MAX_IMAGES_PER_REGISTRATION_PAGE")
        assert get_max_images_per_assembly() == 10

    def test_returns_set_value(self, temp_env_vars):
        temp_env_vars(MAX_IMAGES_PER_ASSEMBLY="3")
        assert get_max_images_per_assembly() == 3

    def test_falls_back_to_the_old_variable_name(self, clear_env_vars, temp_env_vars):
        """Deployments carrying the per-page name keep working for one release."""
        clear_env_vars("MAX_IMAGES_PER_ASSEMBLY")
        temp_env_vars(MAX_IMAGES_PER_REGISTRATION_PAGE="7")
        assert get_max_images_per_assembly() == 7

    def test_new_variable_wins_over_the_old_one(self, temp_env_vars):
        temp_env_vars(MAX_IMAGES_PER_ASSEMBLY="3", MAX_IMAGES_PER_REGISTRATION_PAGE="7")
        assert get_max_images_per_assembly() == 3

    def test_invalid_string_falls_back_to_default(self, clear_env_vars, temp_env_vars):
        clear_env_vars("MAX_IMAGES_PER_REGISTRATION_PAGE")
        temp_env_vars(MAX_IMAGES_PER_ASSEMBLY="lots")
        assert get_max_images_per_assembly() == 10

    def test_clamps_below_minimum(self, temp_env_vars):
        temp_env_vars(MAX_IMAGES_PER_ASSEMBLY="0")
        assert get_max_images_per_assembly() == 1

    def test_clamps_above_ceiling(self, temp_env_vars):
        temp_env_vars(MAX_IMAGES_PER_ASSEMBLY="500")
        assert get_max_images_per_assembly() == 50


class TestGetMaxDocumentsPerAssembly:
    """Test the get_max_documents_per_assembly function."""

    def test_returns_default_when_not_set(self, clear_env_vars):
        clear_env_vars("MAX_DOCUMENTS_PER_ASSEMBLY", "MAX_DOCUMENTS_PER_REGISTRATION_PAGE")
        assert get_max_documents_per_assembly() == 5

    def test_falls_back_to_the_old_variable_name(self, clear_env_vars, temp_env_vars):
        clear_env_vars("MAX_DOCUMENTS_PER_ASSEMBLY")
        temp_env_vars(MAX_DOCUMENTS_PER_REGISTRATION_PAGE="3")
        assert get_max_documents_per_assembly() == 3


class TestGetMaxPdfUploadMb:
    """Test the get_max_pdf_upload_mb / _bytes functions."""

    def test_returns_default_when_not_set(self, clear_env_vars):
        clear_env_vars("MAX_PDF_UPLOAD_MB")
        assert get_max_pdf_upload_mb() == 5

    def test_returns_default_when_empty_string(self, temp_env_vars):
        temp_env_vars(MAX_PDF_UPLOAD_MB="")
        assert get_max_pdf_upload_mb() == 5

    def test_returns_set_value(self, temp_env_vars):
        temp_env_vars(MAX_PDF_UPLOAD_MB="10")
        assert get_max_pdf_upload_mb() == 10

    def test_invalid_string_falls_back_to_default(self, temp_env_vars):
        temp_env_vars(MAX_PDF_UPLOAD_MB="not-a-number")
        assert get_max_pdf_upload_mb() == 5

    def test_clamps_below_minimum(self, temp_env_vars):
        temp_env_vars(MAX_PDF_UPLOAD_MB="0")
        assert get_max_pdf_upload_mb() == 1

    def test_clamps_above_ceiling(self, temp_env_vars):
        temp_env_vars(MAX_PDF_UPLOAD_MB="999")
        assert get_max_pdf_upload_mb() == 25

    def test_bytes_helper_multiplies_by_1024_squared(self, temp_env_vars):
        temp_env_vars(MAX_PDF_UPLOAD_MB="3")
        assert get_max_pdf_upload_bytes() == 3 * 1024 * 1024


class TestGetMaxDocumentsPerRegistrationPage:
    """Test the get_max_documents_per_assembly function."""

    def test_returns_default_when_not_set(self, clear_env_vars):
        clear_env_vars("MAX_DOCUMENTS_PER_REGISTRATION_PAGE")
        assert get_max_documents_per_assembly() == 5

    def test_returns_set_value(self, temp_env_vars):
        temp_env_vars(MAX_DOCUMENTS_PER_REGISTRATION_PAGE="3")
        assert get_max_documents_per_assembly() == 3

    def test_invalid_string_falls_back_to_default(self, temp_env_vars):
        temp_env_vars(MAX_DOCUMENTS_PER_REGISTRATION_PAGE="lots")
        assert get_max_documents_per_assembly() == 5

    def test_clamps_below_minimum(self, temp_env_vars):
        temp_env_vars(MAX_DOCUMENTS_PER_REGISTRATION_PAGE="0")
        assert get_max_documents_per_assembly() == 1

    def test_clamps_above_ceiling(self, temp_env_vars):
        temp_env_vars(MAX_DOCUMENTS_PER_REGISTRATION_PAGE="500")
        assert get_max_documents_per_assembly() == 20


class TestPdfUploadContributesToMaxContentLength:
    """The WSGI gateway limit must admit a max-size PDF upload."""

    def test_content_length_covers_pdf_cap(self, temp_env_vars):
        temp_env_vars(MAX_PDF_UPLOAD_MB="25")
        assert get_max_content_length() >= get_max_pdf_upload_bytes()


class TestGetSecretKey:
    """Test the get_secret_key function."""

    def test_get_secret_key_reads_env(self, temp_env_vars):
        temp_env_vars(SECRET_KEY="abc")  # pragma: allowlist secret
        assert get_secret_key() == "abc"

    def test_get_secret_key_default(self, clear_env_vars):
        clear_env_vars("SECRET_KEY")
        assert get_secret_key() == "dev-secret-key-change-in-production"  # pragma: allowlist secret


class TestDevToolsEnabled:
    """Whether the dev blueprint - /backoffice/dev/* - is part of the app.

    One answer, asked by both the blueprint registration and the templates: a
    page that is served in production but links to a dev route needs to know,
    because url_for on an unregistered endpoint is a 500.
    """

    @pytest.mark.parametrize("env", ["development", "testing", "testing_component"])
    def test_loaded_outside_production(self, env, temp_env_vars):
        temp_env_vars(FLASK_ENV=env)

        assert dev_tools_enabled() is True

    def test_not_loaded_in_production(self, temp_env_vars):
        temp_env_vars(FLASK_ENV="production")

        assert dev_tools_enabled() is False


class TestRedisCfgCreateClient:
    """Redis clients must carry socket timeouts so a stalled Redis cannot hang a worker."""

    def test_client_has_bounded_socket_operations(self):
        cfg = RedisCfg(host="example.com", port=6379, db=2)
        client = cfg.create_client(decode_responses=True)

        kwargs = client.connection_pool.connection_kwargs
        assert kwargs["host"] == "example.com"
        assert kwargs["port"] == 6379
        assert kwargs["db"] == 2
        assert kwargs["decode_responses"] is True
        assert kwargs["socket_timeout"] == REDIS_SOCKET_TIMEOUT_SECONDS
        assert kwargs["socket_connect_timeout"] == REDIS_SOCKET_CONNECT_TIMEOUT_SECONDS
