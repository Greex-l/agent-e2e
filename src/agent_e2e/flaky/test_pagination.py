def test_pagination_rows(ui):
    page = ui.page
    with ui.step("next"):
        ui.open("/search")
        ui.check_text(page.get_by_role("status"), "12 prints", "Loaded first page")
        ui.click(page.get_by_role("button", name="Next page"), "Next page")
        ui.check_text(
            page.locator("#rows li").first, "Harbor Fog 01 · $48.00", "First row of page two"
        )
