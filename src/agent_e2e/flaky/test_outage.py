def test_search_page_available(ui):
    page = ui.page
    with ui.step("open"):
        ui.open("/search")
        ui.check_text(page.get_by_role("heading", name="Search prints"), "Search prints", "Heading")
