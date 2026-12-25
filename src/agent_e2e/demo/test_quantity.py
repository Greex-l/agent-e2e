def test_discount_on_two_prints(ui):
    page = ui.page
    with ui.step("choose"):
        ui.open("/")
        for number in (1, 2):
            ui.click(page.get_by_test_id("buy-print"), f"Add print {number}")
        ui.check_visible(page.get_by_text("2 prints", exact=True), "Basket quantity")
    with ui.step("redeem"):
        ui.fill(page.get_by_role("textbox", name="Offer code"), "PAPER10", "Enter offer")
        ui.click(page.get_by_role("button", name="Apply"), "Apply code")
    with ui.step("verify"):
        ui.check_text(page.get_by_test_id("subtotal"), "$80.00", "Subtotal")
        ui.check_text(page.get_by_test_id("discount"), "$8.00", "Discount")
        ui.check_text(page.get_by_test_id("total"), "$72.00", "Total")
