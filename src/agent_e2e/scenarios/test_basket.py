"""Set up through HTTP, verify every observable price through the browser."""


def test_saved_basket(ui, saved_basket):
    page = ui.page
    data = ui.record["plan"]["basket"]
    with ui.step("restore"):
        ui.open(saved_basket)
        ui.check_text(page.get_by_test_id("subtotal"), data["subtotal"], "Restored subtotal")
    with ui.step("apply"):
        ui.fill(page.get_by_role("textbox", name="Offer code"), data["code"], "Enter offer")
        ui.click(page.get_by_role("button", name="Apply"), "Apply offer")
    with ui.step("verify"):
        ui.check_text(page.get_by_role("status"), data["message"], "Offer response")
        ui.check_text(page.get_by_test_id("discount"), data["discount"], "Discount")
        ui.check_text(page.get_by_test_id("total"), data["total"], "Total")
