"""ABOUTME: Unit tests for the short names of the roles someone can hold on a project.
ABOUTME: Every role needs one, because a role's stored value is never shown."""

from opendlp.domain.value_objects import (
    AssemblyRole,
    assembly_role_descriptions,
    assembly_role_email_headings,
    assembly_role_email_summaries,
    assembly_role_labels,
    assembly_role_options,
)


class TestAssemblyRoleLabels:
    def test_every_role_has_a_short_label(self):
        """A role with no label would put its database token on the page."""
        assert set(assembly_role_labels) == set(AssemblyRole)

    def test_no_label_is_the_stored_value(self):
        for role, label in assembly_role_labels.items():
            assert str(label) != role.value

    def test_every_role_has_a_long_label_for_choosing_it(self):
        assert set(assembly_role_descriptions) == set(AssemblyRole)

    def test_the_forms_offer_every_role_but_read_only_without_personal_data(self):
        """Not yet offered: a release that writes the new value must follow one that can read it.

        Remove this test, on purpose, in the release that offers the role (718 Phase 5b).
        """
        assert set(assembly_role_options) == {role.name for role in AssemblyRole} - {
            AssemblyRole.READ_ONLY_NO_PERSONAL_DATA.name
        }

    def test_the_forms_describe_each_role_they_offer_as_it_is_described_everywhere(self):
        for name, option in assembly_role_options.items():
            assert option == assembly_role_descriptions[AssemblyRole[name]]

    def test_read_only_without_personal_data_warns_about_small_groups(self):
        """Counts of a small group can point at a person; whoever gives the role must be told (Q21)."""
        description = str(assembly_role_descriptions[AssemblyRole.READ_ONLY_NO_PERSONAL_DATA])

        assert "small groups" in description

    def test_every_role_tells_its_email_what_it_may_do(self):
        """A role missing here would be emailed with nothing about what it may do."""
        assert set(assembly_role_email_headings) == set(AssemblyRole)
        assert set(assembly_role_email_summaries) == set(AssemblyRole)

    def test_each_email_heading_names_its_role(self):
        for role, heading in assembly_role_email_headings.items():
            assert str(heading).lower().startswith(str(assembly_role_labels[role]).lower()), role

    def test_the_email_to_read_only_without_personal_data_warns_about_small_groups(self):
        summary = str(assembly_role_email_summaries[AssemblyRole.READ_ONLY_NO_PERSONAL_DATA])

        assert "small groups" in summary
