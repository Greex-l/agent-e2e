"""This baseline deliberately uses the original button label to reproduce UI drift."""


def test_studio_discount(ui):
    page = ui.page
    with ui.step("choose"):
        ui.open("/")
        ui.click(page.get_by_role("button", name="Add to basket"), "Add one print")
    with ui.step("redeem"):
        ui.fill(page.get_by_role("textbox", name="Offer code"), "PAPER10", "Enter offer")
        ui.click(page.get_by_role("button", name="Apply"), "Apply code")
    with ui.step("receipt"):
        ui.check_text(page.get_by_role("status"), "10% discount applied", "Confirmation")
        ui.check_text(page.get_by_test_id("subtotal"), "$40.00", "Subtotal")
        ui.check_text(page.get_by_test_id("discount"), "$4.00", "Discount")
        ui.check_text(page.get_by_test_id("total"), "$36.00", "Total")
