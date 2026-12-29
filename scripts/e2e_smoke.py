"""End-to-end smoke test of the running app in Chromium with a virtual passkey.

Start Cadence first (python scripts/start_cadence.py), then:

    python scripts/e2e_smoke.py --origin http://localhost:5193 --api http://localhost:5193/api/v1

It signs up, creates a passkey, saves recovery codes, teaches a rhythm by free
writing, works in the note, saves it, then hands the session to scripted
"someone else" behavior, unlocks with the passkey and signs in again. Scripted
input is not human behavior: whether the takeover is detected here says nothing
about accuracy (see docs/ML_EVALUATION.md). The script fails on broken flows,
not on detection outcomes.
"""
import argparse
import json
import os
from pathlib import Path
import random
import sys
import time
from uuid import uuid4

import httpx
from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tests.dpop_testing import sign_in as dpop_sign_in

OWNER = {"dwell": (90, 15), "gap": (150, 40), "pause": 60}
OTHER = {"dwell": (45, 10), "gap": (320, 120), "pause": 15}
TEXT = "planning the week with a few notes about meetings travel and dinner with friends "


def type_like(page, style, rng, seconds):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        for char in TEXT:
            if time.monotonic() >= deadline:
                return
            key = "Space" if char == " " else char
            page.keyboard.down(key)
            page.wait_for_timeout(max(20, rng.gauss(*style["dwell"])))
            page.keyboard.up(key)
            page.wait_for_timeout(max(15, rng.gauss(*style["gap"])))


def move_like(page, style, rng, steps=30):
    x, y = 400, 400
    for _ in range(steps):
        x = min(1100, max(80, x + rng.gauss(0, 60 if style is OWNER else 220)))
        y = min(800, max(80, y + rng.gauss(0, 40 if style is OWNER else 200)))
        page.mouse.move(x, y, steps=4)
        page.wait_for_timeout(style["pause"] + rng.random() * 20)


def work(page, field, style, rng, seconds=16):
    field.click()
    end = time.monotonic() + seconds
    while time.monotonic() < end and field.count() and field.is_enabled():
        type_like(page, style, rng, 4)
        move_like(page, style, rng, 12)


def verify_solo(page, note, rng):
    """Requires a launcher started with BBA_RESEARCH_MODE=true."""
    page.locator(".cx-research > summary").click()
    page.get_by_role("button", name="Start solo check").click()
    finish = page.get_by_role("button", name="Finish run")
    expect(finish).to_be_visible()
    work(page, note, OWNER, rng, 36)
    finish.click()
    expect(page.locator(".solo-results li").first).to_be_visible()
    with page.expect_download() as download:
        page.get_by_role("button", name="Download results").click()
    export = json.loads(download.value.path().read_bytes())
    assert export["solo"] == {"pace": "usual", "task": "writing"}
    assert export["windows"] and export["control"]
    page.set_viewport_size({"width": 375, "height": 840})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--origin", default="http://localhost:5193")
    parser.add_argument("--api", default="http://localhost:5193/api/v1")
    parser.add_argument("--headed", action="store_true")
    parser.add_argument("--takeover-windows", type=int, default=6)
    parser.add_argument("--save-only", action="store_true", help="Stop after the signed protected save")
    parser.add_argument("--solo", action="store_true", help="Check a solo study after enrollment in research mode")
    args = parser.parse_args()
    rng = random.Random(7)
    username = "e2e-" + uuid4().hex[:10]
    password = "E2e-" + uuid4().hex
    executable = os.getenv("CADENCE_CHROMIUM")
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=not args.headed, executable_path=executable or None)
        context = browser.new_context(viewport={"width": 1280, "height": 900})
        page = context.new_page()
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        cdp = context.new_cdp_session(page)
        cdp.send("WebAuthn.enable")
        cdp.send("WebAuthn.addVirtualAuthenticator", {"options": {
            "protocol": "ctap2", "transport": "internal", "hasResidentKey": True, "hasUserVerification": True,
            "isUserVerified": True, "automaticPresenceSimulation": True}})

        print("1. sign up (signs straight in)")
        page.goto(args.origin + "/register")
        page.locator("#reg-username").fill(username)
        page.locator("#reg-password").fill(password)
        page.get_by_role("button", name="Create account").click()
        expect(page.get_by_role("heading", name="Create your passkey")).to_be_visible(timeout=20_000)

        print("2. passkey and recovery codes")
        page.get_by_role("button", name="Create passkey").click()
        expect(page.get_by_role("heading", name="Save your recovery codes")).to_be_visible(timeout=20_000)
        codes = page.locator(".cx-code-list code").all_inner_texts()
        assert len(codes) == 8, codes
        page.get_by_label("I saved these codes somewhere safe").check()
        page.get_by_role("button", name="Continue").click()

        print("3. teach the rhythm by free writing (about 90 seconds)")
        page.get_by_role("button", name="Agree and start").click()
        field = page.get_by_label("Write here (this text is not saved)")
        save = page.get_by_role("button", name="Save with passkey")
        for _ in range(12):
            if save.is_enabled() and page.get_by_text("That’s enough to learn your rhythm.").count():
                break
            work(page, field, OWNER, rng)
        expect(save).to_be_enabled()
        save.click()
        expect(page.get_by_text("Your rhythm is saved. Protection is on.")).to_be_visible(timeout=20_000)

        print("4. work in the note and save")
        note = page.locator("#cadence-note")
        if args.solo:
            page.get_by_role("button", name="Sign out").click()
            page.locator("#lgn-username").fill(username)
            page.locator("#lgn-password").fill(password)
            page.get_by_role("button", name="Sign in").click()
            verify_solo(page, note, rng)
            assert not errors, errors
            print("Solo study OK")
            return
        work(page, note, OWNER, rng, 17)
        expect(page.locator(".cx-status-last .outcome-badge")).to_be_visible(timeout=20_000)
        print("   owner check:", page.locator(".cx-status-last").inner_text())
        text = note.input_value()
        with page.expect_response(lambda r: r.url.endswith("/api/v1/cadence/step-up/note_write/verify")) as verified:
            page.get_by_role("button", name="Save note").click()
        assert verified.value.ok
        expect(page.get_by_text("Saved.", exact=True)).to_be_visible(timeout=20_000)
        page.reload()
        expect(note).to_have_value(text, timeout=20_000)
        if args.save_only:
            assert not errors, errors
            print("Protected save verified with the Chromium virtual authenticator")
            return

        print("5. someone else takes over")
        locked = False
        for index in range(args.takeover_windows):
            if page.get_by_role("button", name="Use my passkey").count():
                locked = True
                print(f"   restricted after {index} takeover windows")
                break
            if not note.count():
                break
            work(page, note, OTHER, rng, 17)
            page.wait_for_timeout(1500)
            if page.locator(".cx-status-last").count():
                print("   check:", page.locator(".cx-status-last").inner_text())
        locked = locked or page.get_by_role("button", name="Use my passkey").count() > 0
        if locked:
            expect(page.get_by_role("heading", name="Let’s confirm it’s you")).to_be_focused()
        else:
            print("   not restricted by scripted input (informational only)")

        print("6. fail-closed: a session that never sends behavior cannot save")
        with httpx.Client(base_url=args.api, timeout=10) as api:
            session = dpop_sign_in(api, username, password, path="/auth/login")
            response = api.post("/cadence/note", json={"note": "no evidence"}, auth=session)
            print("   save without evidence ->", response.status_code, response.json()["error"]["code"])
            assert response.status_code == 403

        if locked:
            page.get_by_role("button", name="Use my passkey").click()
            # With an admin to read reports, Cadence asks whether the lock was right instead of only saying thanks.
            asked = page.get_by_text("Was that lock a mistake?")
            expect(asked.or_(page.get_by_text("Thanks, you’re verified."))).to_be_visible(timeout=20_000)
            if asked.count():
                page.get_by_role("button", name="Yes, tell the admin").click()
                page.get_by_role("button", name="Send to the admin").click()
                expect(page.get_by_role("heading", name="Sent. Thank you.")).to_be_visible(timeout=20_000)
                page.get_by_role("button", name="Done").click()
                print("   wrong lock reported")
        print("7. sign out and back in")
        page.get_by_role("button", name="Sign out").click()
        expect(page).to_have_url(args.origin + "/login", timeout=20_000)
        page.locator("#lgn-username").fill(username)
        page.locator("#lgn-password").fill(password)
        page.get_by_role("button", name="Sign in").click()
        expect(page.get_by_role("heading", name="Just start typing.")).to_be_visible(timeout=20_000)
        expect(page.locator("#cadence-note")).to_be_visible()
        assert not errors, errors
        page.screenshot(path="e2e-final.png", full_page=True)
        browser.close()
    print("E2E OK")


if __name__ == "__main__":
    main()
