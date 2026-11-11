"""Playwright automation engine for eLearning Quran."""
from __future__ import annotations

import os
import re
from pathlib import Path

from playwright.sync_api import FrameLocator, Page, sync_playwright

from . import selectors as S
from . import surahs
from . import syllabus
from .models import EntryAction, Status

ROOT = Path(__file__).resolve().parent.parent
AUTH_STATE = ROOT / "state" / "auth.json"


class Bot:
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self._pw = self._browser = self._ctx = None
        self.page: Page | None = None
        self.frame: FrameLocator | None = None

    def __enter__(self):
        import os
        b = self.cfg["browser"]
        self._pw = sync_playwright().start()
        is_ci = bool(os.getenv("CI") or os.getenv("HEADLESS", "").lower() in ("1", "true", "yes"))
        launch_kwargs = {
            "headless": True if is_ci else b.get("headless", False),
            "slow_mo": b.get("slow_mo_ms", 200),
        }
        if not is_ci and b.get("channel"):
            launch_kwargs["channel"] = b.get("channel")
        self._browser = self._pw.chromium.launch(**launch_kwargs)
        kwargs = {"storage_state": str(AUTH_STATE)} if AUTH_STATE.exists() else {}
        self._ctx = self._browser.new_context(
            viewport={"width": 1400, "height": 900},
            **kwargs
        )
        self._ctx.set_default_timeout(b.get("default_timeout_ms", 15000))
        self.page = self._ctx.new_page()
        return self

    def __exit__(self, *exc):
        if self._ctx:
            try:
                (ROOT / "state").mkdir(exist_ok=True)
                self._ctx.storage_state(path=str(AUTH_STATE))
            except Exception:
                pass
        if self._browser:
            self._browser.close()
        if self._pw:
            self._pw.stop()

    def ensure_logged_in_and_on_student_manager(self):
        p = self.page
        mgr_url = self.cfg["site"]["manager_url"]
        login_url = self.cfg["site"].get("login_url", "https://www.elearningquran.com/Login.aspx")

        print("Navigating to Student Manager...")
        p.goto(mgr_url)
        p.wait_for_timeout(2500)

        # Check if session is expired or redirected away
        is_logged_out = (
            "login" in p.url.lower()
            or "logout" in p.url.lower()
            or "default.aspx" in p.url.lower()
            or p.locator(S.FRAME_STUDENT_MANAGER).count() == 0
        )

        if is_logged_out:
            print("\n🔑 Portal session expired. Need to log in...")
            p.goto("https://www.elearningquran.com/")
            p.wait_for_timeout(1000)
            try:
                if p.locator(S.LOGIN_USERNAME).count() == 0:
                    p.click("a.dropdown-toggle:has-text('Login')", timeout=5000)
                    p.wait_for_timeout(500)
                    p.click("a#Home_Menu_New_desk_teacher1_link", timeout=5000)
                    p.wait_for_selector(S.LOGIN_USERNAME, timeout=10000)
            except Exception:
                p.goto(login_url)
            p.wait_for_timeout(1500)

            uname = os.environ.get("SITE_USERNAME", "").strip()
            pwd = os.environ.get("SITE_PASSWORD", "").strip()

            if uname and pwd:
                print(f"Logging in automatically as {uname}...")
                p.fill(S.LOGIN_USERNAME, uname)
                p.fill(S.LOGIN_PASSWORD, pwd)
                p.click(S.LOGIN_SUBMIT)
                p.wait_for_timeout(4000)
            else:
                print("\n" + "=" * 65)
                print(">>> Please LOG IN in the Chrome window.")
                print(">>> Once logged in, press ENTER here in the terminal to continue...")
                print("=" * 65 + "\n")
                input()

            # Save fresh session state
            (ROOT / "state").mkdir(exist_ok=True)
            self._ctx.storage_state(path=str(AUTH_STATE))
            print("Session saved. Navigating to Student Manager...")
            p.goto(mgr_url)
            p.wait_for_timeout(2500)

        # If on dashboard, click "My Student(s) List"
        if p.locator(S.FRAME_STUDENT_MANAGER).count() == 0:
            menu_btn = p.locator(S.MENU_STUDENT_LIST)
            if menu_btn.count() > 0:
                print("Clicking 'My Student(s) List' menu...")
                menu_btn.click()
                p.wait_for_timeout(3000)

        self.frame = p.frame_locator(S.FRAME_STUDENT_MANAGER)
        try:
            self.frame.locator("button[id^='arr_container']").first.wait_for(timeout=25000)
            print("✅ Student Manager successfully loaded.")
            self._select_all_alphabet_filter()
        except Exception as e:
            self.screenshot("student_manager_load_failed")
            print(f"❌ Could not load student cards in frame. Current URL: {p.url}")
            raise

    def _confirm_swal(self, frame_or_page=None, timeout_ms: int = 5000, force_cleanup: bool = False) -> str:
        """Dismisses any SweetAlert modal (both in iframe and top page)."""
        text = ""
        p = self.page
        f = self.frame

        # Always check both iframe and top page
        targets = []
        if f:
            targets.append(f)
        if p and p not in targets:
            targets.append(p)

        for target in targets:
            try:
                # Give SweetAlert up to 1200ms to mount/fade-in if active
                swal_loc = target.locator(".swal-modal, .swal2-modal, div.swal-overlay--show-modal")
                try:
                    swal_loc.first.wait_for(state="visible", timeout=1200)
                except Exception:
                    pass
                modals = swal_loc
                if modals.count() > 0:
                    for i in range(modals.count()):
                        m = modals.nth(i)
                        if m.is_visible():
                            m_text = m.inner_text().strip()
                            if m_text:
                                text = m_text
                            for btn_sel in [
                                "button.swal-button--confirm",
                                "button.swal-button",
                                ".swal2-confirm",
                                "button:has-text('OK')",
                                "button:has-text('Ok')",
                                ".swal-footer button",
                            ]:
                                btn = m.locator(btn_sel)
                                if btn.count() > 0 and btn.first.is_visible():
                                    btn.first.click(force=True)
                                    p.wait_for_timeout(600)
                                    break
                            else:
                                p.keyboard.press("Enter")
                                p.wait_for_timeout(400)
            except Exception:
                pass

        if force_cleanup:
            try:
                p.evaluate("() => document.querySelectorAll('.swal-overlay, .swal-modal, .swal2-container').forEach(el => el.remove())")
            except Exception:
                pass
            if f:
                try:
                    f.locator("body").evaluate("el => document.querySelectorAll('.swal-overlay, .swal-modal, .swal2-container').forEach(el => el.remove())")
                except Exception:
                    pass

        return text

    def _set_jadeed_ayah(self, frame: FrameLocator, target_ayah: int | str) -> int:
        cur_loc = frame.locator(S.JADEED_AYAH_SELECTED)
        btn_down = frame.locator(S.JADEED_AYAH_DOWN)
        btn_up = frame.locator(S.JADEED_AYAH_UP)

        target_ayah = int(target_ayah)
        cur_text = cur_loc.inner_text().strip()
        if not cur_text.isdigit():
            btn_down.click()
            self.page.wait_for_timeout(200)
            cur_text = cur_loc.inner_text().strip()
            if not cur_text.isdigit():
                btn_up.click()
                self.page.wait_for_timeout(200)
                cur_text = cur_loc.inner_text().strip()

        last_valid_val = int(cur_text) if cur_text.isdigit() else 1

        for _ in range(250):
            if cur_text.isdigit():
                val = int(cur_text)
                last_valid_val = val
                if val == target_ayah:
                    break
                if val < target_ayah:
                    btn_down.click()
                else:
                    btn_up.click()
            else:
                # If touched non-digit (e.g. 'Select' at boundary), nudge back to valid number
                btn_up.click()
                self.page.wait_for_timeout(150)
                cur_text = cur_loc.inner_text().strip()
                if cur_text.isdigit():
                    last_valid_val = int(cur_text)
                break
            self.page.wait_for_timeout(100)
            cur_text = cur_loc.inner_text().strip()

        return last_valid_val

    def _set_jadeed_surah(self, frame: FrameLocator, target_surah: str | int) -> bool:
        import unicodedata

        def _norm_s(txt: str) -> str:
            nfkd = unicodedata.normalize("NFKD", str(txt or ""))
            ascii_txt = nfkd.encode("ascii", "ignore").decode("ascii").lower()
            clean = re.sub(r"[^a-z0-9]", "", ascii_txt)
            for prefix in ("al", "an", "at", "adh", "az", "as", "ar", "ad", "ash"):
                if clean.startswith(prefix) and len(clean) > len(prefix) + 2:
                    clean = clean[len(prefix):]
                    break
            return clean

        cur_loc = frame.locator(S.JADEED_SURAH_SELECTED)
        btn_down = frame.locator(S.JADEED_SURAH_DOWN)
        btn_up = frame.locator(S.JADEED_SURAH_UP)

        res = surahs.resolve(target_surah)
        canonical_name = res[1] if res else str(target_surah)
        target_norm = _norm_s(canonical_name)

        cur_text = cur_loc.inner_text().strip()
        if target_norm and (target_norm in _norm_s(cur_text) or _norm_s(cur_text) in target_norm):
            return True

        # Try scrolling down first
        for _ in range(60):
            btn_down.click()
            self.page.wait_for_timeout(150)
            cur_text = cur_loc.inner_text().strip()
            if target_norm and (target_norm in _norm_s(cur_text) or _norm_s(cur_text) in target_norm):
                return True

        # Fallback: try scrolling up if not found
        for _ in range(120):
            btn_up.click()
            self.page.wait_for_timeout(150)
            cur_text = cur_loc.inner_text().strip()
            if target_norm and (target_norm in _norm_s(cur_text) or _norm_s(cur_text) in target_norm):
                return True

        print(f"  ⚠️ Warning: Could not select Surah '{target_surah}' (norm: {target_norm}); currently on '{cur_text}'")
        return False

    def _select_all_alphabet_filter(self):
        """Clicks 'ALL' in the alphabet filter so every student card is visible."""
        p = self.page
        f = self.frame
        if not f:
            return
        try:
            all_btn = f.locator(S.ALPHABET_ALL_BTN)
            if all_btn.count() > 0:
                selected = f.locator("div.alphabox.alphaselected:has-text('ALL')")
                if selected.count() == 0:
                    print("  🔘 Clicking 'ALL' alphabet filter to display all students...")
                    all_btn.last.click()
                    p.wait_for_timeout(1500)
        except Exception as e:
            print(f"  ⚠️ Warning when clicking 'ALL' filter: {e}")

    def _ensure_on_student_list(self):
        """Ensure the browser is cleanly back on the student grid before processing the next student."""
        p = self.page
        mgr_url = self.cfg["site"]["manager_url"]

        # 1. Dismiss any lingering modals
        self._confirm_swal(force_cleanup=True)

        # 2. Always re-navigate to manager_url to guarantee a 100% pristine clean slate
        p.goto(mgr_url)
        p.wait_for_timeout(1500)
        self.frame = p.frame_locator(S.FRAME_STUDENT_MANAGER)
        try:
            self.frame.locator("button[id^='arr_container']").first.wait_for(timeout=20000)
        except Exception:
            pass

        # 3. Always ensure 'ALL' alphabet filter is active
        self._select_all_alphabet_filter()

    def enter(self, act: EntryAction) -> str:
        rec = act.record
        self._ensure_on_student_list()
        f = self.frame
        if not f:
            raise RuntimeError("Student manager frame not initialized")

        # Guard 1: Student not on page
        btn = f.locator(S.STUDENT_BUTTON.format(its=rec.its))
        if btn.count() == 0:
            self._select_all_alphabet_filter()
            btn = f.locator(S.STUDENT_BUTTON.format(its=rec.its))
            if btn.count() == 0:
                return "NOT_FOUND_ON_PORTAL"

        # Guard 2: Check if already completed today (green dot on card)
        container = f.locator(S.STUDENT_CONTAINER.format(its=rec.its))
        if self.cfg["run"].get("skip_if_already_completed", True):
            if container.locator(S.EVALUATION_COMPLETED_DOT).count() > 0:
                return "SKIPPED (Evaluation already completed today on portal)"

        # Guard 3: Check "No class Found" / "No class today" banner before click
        no_class_box = f.locator(S.NO_CLASS_CONTAINER.format(its=rec.its))
        if no_class_box.count() > 0 and "no class" in no_class_box.inner_text().lower():
            cancel_btn = f.locator(S.NO_CLASS_CANCEL.format(its=rec.its))
            if cancel_btn.count() > 0 and cancel_btn.is_visible():
                cancel_btn.click()
            return "SKIPPED (No class today on portal)"

        # Scroll into view and click student arrow
        btn.scroll_into_view_if_needed()
        btn.click()

        # Guard 4: Check if alert appears after clicking student
        self.page.wait_for_timeout(600)
        swal = f.locator(S.SWAL_MODAL)
        if swal.count() > 0:
            msg = swal.first.inner_text().lower()
            if "first time" in msg or "evaluating this student for the first time" in msg:
                self._confirm_swal()
                self._ensure_on_student_list()
                return "SKIPPED (First time evaluation - skipped per instruction)"
            if "no class" in msg or "class not found" in msg or "not scheduled" in msg:
                self._confirm_swal()
                self._ensure_on_student_list()
                return "SKIPPED (No class today alert)"
            if "already completed" in msg or "already evaluated" in msg or "already entered" in msg:
                self._confirm_swal()
                self._ensure_on_student_list()
                return "SKIPPED (Evaluation already completed today on portal)"
            if "marhala" in msg or "ikhtebaar" in msg:
                self._confirm_swal()
                self._ensure_on_student_list()
                return "SKIPPED (Marhala Ikhtebaar pending on portal - evaluation blocked by portal)"

        # Determine which section we landed on: Attendance, Murajaah, or Jadeed
        attendance_visible = False
        murajaah_visible = False
        jadeed_visible = False

        for _ in range(20):
            swal_now = f.locator(S.SWAL_MODAL)
            if swal_now.count() > 0:
                break
            swal_page = self.page.locator(S.SWAL_MODAL)
            if swal_page.count() > 0:
                break

            if f.locator(S.BTN_PRESENT).is_visible():
                attendance_visible = True
                break
            if f.locator("button#button_murajahSubmit, .juz-selection-container").first.is_visible():
                murajaah_visible = True
                break
            if f.locator(".surat-ayyat-container, div:has-text('Previous Hifz Entered')").first.is_visible():
                jadeed_visible = True
                break
            self.page.wait_for_timeout(500)

        if not (attendance_visible or murajaah_visible or jadeed_visible):
            swal_now = f.locator(S.SWAL_MODAL)
            if swal_now.count() > 0:
                alert_text = self._confirm_swal()
                self._ensure_on_student_list()
                if "marhala" in alert_text.lower() or "ikhtebaar" in alert_text.lower():
                    return "SKIPPED (Marhala Ikhtebaar pending on portal - evaluation blocked by portal)"
                return f"SKIPPED ({alert_text})"
            swal_page = self.page.locator(S.SWAL_MODAL)
            if swal_page.count() > 0:
                alert_text = self._confirm_swal()
                self._ensure_on_student_list()
                if "marhala" in alert_text.lower() or "ikhtebaar" in alert_text.lower():
                    return "SKIPPED (Marhala Ikhtebaar pending on portal - evaluation blocked by portal)"
                return f"SKIPPED ({alert_text})"
            if f.locator("*:has-text('already completed'), *:has-text('already entered'), *:has-text('already evaluated')").count() > 0:
                self._ensure_on_student_list()
                return "SKIPPED (Evaluation already completed today on portal)"
            raise TimeoutError("Timed out waiting for student evaluation screen (Attendance, Murajaah, or Jadeed)")

        # Section 1: Attendance
        if attendance_visible:
            # Check inline banner for first-time evaluation
            if f.locator(S.FIRST_TIME_BANNER).count() > 0 or f.locator("*:has-text('evaluating this student for the first time')").count() > 0:
                self._ensure_on_student_list()
                return "SKIPPED (First time evaluation - skipped per instruction)"

            # Non-present statuses
            if rec.status == Status.ABSENT:
                f.locator(S.BTN_ABSENT).click()
                self._confirm_swal(f)
                self._ensure_on_student_list()
                return "DONE (Absent marked)"
            if rec.status == Status.HOLIDAY:
                f.locator(S.BTN_HOLIDAY).click()
                self._confirm_swal(f)
                self._ensure_on_student_list()
                return "DONE (Holiday marked)"
            if rec.status == Status.UZUR:
                f.locator(S.BTN_UZUR).click()
                self._confirm_swal(f)
                self._ensure_on_student_list()
                return "DONE (Uzur marked)"

            # Present status -> Murajaah
            f.locator(S.BTN_PRESENT).click()
            self.page.wait_for_timeout(600)

            # Check if first-time banner or modal appears after Present click
            if f.locator(S.FIRST_TIME_BANNER).count() > 0 or f.locator("*:has-text('evaluating this student for the first time')").count() > 0:
                self._ensure_on_student_list()
                return "SKIPPED (First time evaluation - skipped per instruction)"

            swal = f.locator(S.SWAL_MODAL)
            if swal.count() > 0:
                modal_text = swal.first.inner_text().lower()
                if "first time" in modal_text or "evaluating this student for the first time" in modal_text:
                    self._confirm_swal(f)
                    self._ensure_on_student_list()
                    return "SKIPPED (First time evaluation - skipped per instruction)"

            try:
                f.locator(".juz-selection-container, button#button_murajahSubmit").first.wait_for(timeout=10000)
                murajaah_visible = True
            except Exception:
                if f.locator(".surat-ayyat-container, div:has-text('Previous Hifz Entered')").first.is_visible():
                    jadeed_visible = True

        # Section 2: Murajaah
        if murajaah_visible:
            if not rec.murajaah:
                skip_btn = f.locator("button.custom-btn:has-text('Skip'), div.juz-selection-container ~ div button:has-text('Skip')")
                if skip_btn.count() > 0 and skip_btn.first.is_visible():
                    skip_btn.first.click()
                    self.page.wait_for_timeout(800)
                    self._confirm_swal(f)
                    self.page.wait_for_timeout(800)
            else:
                for j_eval in rec.murajaah:
                    lbl = f.locator(S.MURAJAAH_JUZ_LABEL.format(juz=j_eval.juz))
                    lbl.scroll_into_view_if_needed()
                    lbl.click()
                    self.page.wait_for_timeout(200)

                    star = f.locator(S.MURAJAAH_RATE_STAR.format(mark=j_eval.marks, juz=j_eval.juz))
                    star.scroll_into_view_if_needed()
                    star.click()
                    self.page.wait_for_timeout(200)

                f.locator(S.MURAJAAH_SUBMIT).click()
                self.page.wait_for_timeout(1000)

            # Check for Marhala pending, first time, or regular confirmation
            self.page.wait_for_timeout(500)
            swal = f.locator(S.SWAL_MODAL)
            if swal.count() > 0:
                modal_text = swal.first.inner_text().lower()
                if "first time" in modal_text or "evaluating this student for the first time" in modal_text:
                    self._confirm_swal()
                    self._ensure_on_student_list()
                    return "SKIPPED (First time evaluation - skipped per instruction)"
                if "marhala" in modal_text or "ikhtebaar" in modal_text:
                    self._confirm_swal()
                    self._ensure_on_student_list()
                    return "SKIPPED (Marhala Ikhtebaar pending on portal - evaluation blocked by portal)"
                self._confirm_swal()

            try:
                f.locator(".surat-ayyat-container, button:has-text('Submit'), div:has-text('Previous Hifz Entered')").first.wait_for(timeout=12000)
                jadeed_visible = True
            except Exception:
                self._ensure_on_student_list()
                return "DONE (Completed Murajaah; no Jadeed section displayed)"

        # Section 3: Jadeed
        if jadeed_visible or f.locator(".surat-ayyat-container, div:has-text('Previous Hifz Entered')").first.is_visible():
            # Check if Marhala modal popped up late
            swal = f.locator(S.SWAL_MODAL)
            if swal.count() > 0 and swal.first.is_visible():
                modal_text = swal.first.inner_text().lower()
                if "marhala" in modal_text or "ikhtebaar" in modal_text:
                    self._confirm_swal()
                    self._ensure_on_student_list()
                    return "SKIPPED (Marhala Ikhtebaar pending on portal - evaluation blocked by portal)"
                self._confirm_swal()

            if rec.marhala_pending or not rec.jadeed_surat or not rec.jadeed_ayah:
                skip_btn = f.locator(S.JADEED_SKIP)
                if skip_btn.count() > 0 and skip_btn.is_visible():
                    skip_btn.click()
                    self._confirm_swal()
                    self.page.wait_for_timeout(500)
                self._ensure_on_student_list()
                return "DONE (Murajaah submitted; Jadeed skipped per instruction)"

            # Read Previous Hifz Entered from header (poll briefly to avoid reading "undefined" during AJAX load)
            prev_hifz_text = ""
            for _ in range(6):
                matches = f.locator(S.PREVIOUS_HIFZ_HEADER)
                if matches.count() > 0:
                    candidate = matches.last.inner_text().strip()
                    if "undefined" not in candidate and len(candidate) > 20:
                        prev_hifz_text = candidate
                        break
                    elif candidate:
                        prev_hifz_text = candidate
                self.page.wait_for_timeout(500)

            prev_pos = syllabus.parse_web_previous_hifz(prev_hifz_text)
            if prev_pos:
                web_surah_num, web_ayah = prev_pos
                # Compare using Misri Quran Syllabus progression (Phase 1: 114 down to 46, Phase 2: 1 up to 45)
                cmp = syllabus.compare_progress(web_surah_num, web_ayah, rec.jadeed_surat, rec.jadeed_ayah)

                # If website is already forward or matched (cmp >= 0), skip Jadeed
                if cmp >= 0:
                    print(f"  ℹ️ Portal is already forward/matched ({prev_hifz_text}). Skipping Jadeed.")
                    skip_btn = f.locator(S.JADEED_SKIP)
                    if skip_btn.count() > 0 and skip_btn.first.is_visible():
                        skip_btn.first.click()
                        self._confirm_swal()
                        self.page.wait_for_timeout(500)
                    self._ensure_on_student_list()
                    return f"DONE (Jadeed skipped: portal already at/ahead of target at Surah {web_surah_num}:{web_ayah})"
                else:
                    print(f"  ℹ️ Portal is backward ({prev_hifz_text}). Advancing to target {rec.jadeed_surat} Ayah {rec.jadeed_ayah}...")

            # Step to target Surah & Ayah
            surah_ok = self._set_jadeed_surah(f, rec.jadeed_surat)
            if not surah_ok:
                # Target surah is ahead in Supabase, but not reachable on portal wheel yet.
                # Per user rule: advance current/closest available Surah to the max allowed (~1 page forward)
                cur_surah_name = f.locator(S.JADEED_SURAH_SELECTED).inner_text().strip()
                print(f"  ℹ️ Target Surah '{rec.jadeed_surat}' not on portal wheel yet. Advancing current Surah '{cur_surah_name}' to max allowed (~1 page forward)...")
                actual_ayah = self._set_jadeed_ayah(f, 999)

                j_mark = rec.jadeed_marks or 8
                star = f.locator(S.JADEED_RATE_STAR.format(mark=j_mark))
                if star.count() > 0:
                    star.first.scroll_into_view_if_needed()
                    star.first.click()
                self.page.wait_for_timeout(250)

                f.locator(S.JADEED_SUBMIT).first.click()
                self.page.wait_for_timeout(1000)
                self._confirm_swal()
                self.page.wait_for_timeout(1000)
                self._ensure_on_student_list()

                return f"DONE (Portal backward: advanced {cur_surah_name} to max Ayah {actual_ayah} towards target {rec.jadeed_surat} A:{rec.jadeed_ayah})"

            actual_ayah = self._set_jadeed_ayah(f, rec.jadeed_ayah)

            j_mark = rec.jadeed_marks or 8
            star = f.locator(S.JADEED_RATE_STAR.format(mark=j_mark))
            if star.count() > 0:
                star.first.scroll_into_view_if_needed()
                star.first.click()
            self.page.wait_for_timeout(250)

            if self.cfg["run"].get("confirm_each_save"):
                input(f">>> Press Enter to confirm save for ITS {rec.its}...")

            f.locator(S.JADEED_SUBMIT).first.click()
            self.page.wait_for_timeout(1000)
            self._confirm_swal()
            self.page.wait_for_timeout(1000)
            self._ensure_on_student_list()

            return f"DONE (Jadeed updated to {rec.jadeed_surat} Ayah {actual_ayah})"

        self._ensure_on_student_list()
        return "DONE"

    def screenshot(self, name: str) -> str:
        d = ROOT / "screenshots"
        d.mkdir(exist_ok=True)
        path = d / f"{name}.png"
        self.page.screenshot(path=str(path), full_page=True)
        return str(path)
