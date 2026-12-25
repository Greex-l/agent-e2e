def test_ready_before_next(ui):
    page = ui.page
    with ui.step("ready"):
        ui.open("/search")
        ui.click(page.get_by_role("button", name="Next page"), "Next page")
        ui.check_text(page.locator("#page-label"), "Page 2 of 2", "Page label")
