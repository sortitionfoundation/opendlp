# ABOUTME: Helpers shared by the component tests, for reading the HTML a route returns
# ABOUTME: Kept here rather than copied into each test module that needs them


def element_tag(html: str, element_id: str) -> str:
    """The opening tag of the element with this id."""
    before, after = html.split(f'id="{element_id}"', 1)
    return before.rsplit("<", 1)[1] + after.split(">", 1)[0]
