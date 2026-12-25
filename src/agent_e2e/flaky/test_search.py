def test_search_result(ui):
    page = ui.page
    with ui.step("search"):
        ui.open("/search")
        ui.fill(page.get_by_role("textbox", name="Search prints"), "Dune", "Enter search")
        ui.click(page.get_by_role("button", name="Search"), "Run search")
        ui.check_text(page.locator("#rows li").first, "Dune Light 01 · $40.00", "First result")
