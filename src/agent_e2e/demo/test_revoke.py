def test_invalid_replacement(ui):
    page = ui.page
    code = page.get_by_role("textbox", name="Offer code")
    apply = page.get_by_role("button", name="Apply")
    with ui.step("arrange"):
        ui.open("/")
        ui.click(page.get_by_test_id("buy-print"), "Add one print")
        ui.fill(code, "PAPER10", "Enter valid offer")
        ui.click(apply, "Apply offer")
        ui.check_text(page.get_by_test_id("total"), "$36.00", "Discounted total")
    with ui.step("replace"):
        ui.fill(code, "EXPIRED", "Replace offer")
        ui.click(apply, "Recalculate")
    with ui.step("verify"):
        ui.check_text(page.get_by_role("status"), "Code not recognized", "Rejection")
        ui.check_text(page.get_by_test_id("discount"), "$0.00", "Discount removed")
        ui.check_text(page.get_by_test_id("total"), "$40.00", "Original price")
