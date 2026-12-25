import pytest
from playwright.sync_api import sync_playwright

from agent_e2e.portal import PortalDataFactory, portal, resolve_profile


def test_profile_and_tenant_resolution():
    profile = resolve_profile("qa/studio_job2", "orders")
    assert profile.name == "qa/studio_job2" and profile.env == "qa"
    assert profile.tenant == "studio" and profile.job == 2
    derived = resolve_profile(None, "gallery_job1")
    assert derived.name == "local/gallery_job1" and derived.tenant == "gallery"
    assert resolve_profile(None, "orders").tenant == "studio"
    with pytest.raises(ValueError, match="Unknown portal profile"):
        resolve_profile("missing", "orders")


def test_bilingual_login_terms_and_tenant_workspace():
    with portal("studio") as site:
        username, secret = site.account
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            page = browser.new_page()
            page.goto(site.origin + "/")
            assert "/auth/login" in page.url
            page.get_by_label("用户名").fill(username)
            page.get_by_label("密码").fill(secret)
            page.get_by_role("button", name="登录").click()
            page.wait_for_url("**/auth/terms**")
            assert "条款 / Terms" in page.content() and secret not in page.content()
            page.get_by_role("checkbox").check()
            page.get_by_role("button", name="继续").click()
            page.wait_for_url(f"**/portal/{site.tenant}/studio")
            assert "Studio workspace" in page.title()
            page.get_by_test_id("create-draft").click()
            assert "Draft #1 created" in page.get_by_role("status").inner_text()
            # A second session skips the terms page once the tenant accepted them.
            context = browser.new_context()
            second = context.new_page()
            second.goto(site.origin + "/auth/login")
            second.get_by_label("用户名").fill(username)
            second.get_by_label("密码").fill(secret)
            second.get_by_role("button", name="登录").click()
            second.wait_for_url(f"**/portal/{site.tenant}/studio")
            assert "Studio workspace" in second.title()
            browser.close()


def test_token_fallback_and_owned_data_cleanup():
    with portal("studio", primary_token=False) as site:
        client = site.client()
        factory = PortalDataFactory(client)
        with factory.owned("Synthetic draft") as draft_id:
            assert client.get_draft(draft_id)[0] == 200
            assert client.used_fallback is True
        assert client.get_draft(draft_id)[0] == 404
        with pytest.raises(AssertionError):
            with factory.owned("Synthetic failing draft") as other:
                assert client.get_draft(other)[0] == 200
                raise AssertionError("browser failed")
        assert client.get_draft(other)[0] == 404
        assert [event["kind"] for event in factory.events] == [
            "setup",
            "cleanup",
            "setup",
            "cleanup",
        ]
        assert (
            client._request("GET", f"/api/gallery/drafts/{draft_id}", token=client.token())[0]
            == 403
        )
    with portal("studio") as site:
        client = site.client()
        assert client.token() and client.used_fallback is False
