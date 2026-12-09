"""Playwright automation engine for eLearning Quran."""
from __future__ import annotations

import os
import random
import re
from pathlib import Path

from playwright.sync_api import FrameLocator, Page, sync_playwright

from . import selectors as S
from . import surahs
from . import syllabus
from .models import EntryAction, JuzEvaluation, Status

ROOT = Path(__file__).resolve().parent.parent
AUTH_STATE = ROOT / "state" / "auth.json"


class Bot:
    def __init__(self, cfg: dict, teacher_id: str | None = None):
        self.cfg = cfg
        self.teacher_id = (teacher_id or "").strip() or None
        self.auth_state = ROOT / "state" / (f"auth_{self.teacher_id}.json" if self.teacher_id else "auth.json")
        self._pw = self._browser = self._ctx = None
        self.page: Page | None = None
        self.frame: FrameLocator | None = None
        self.last_audit: dict = {}

    def __enter__(self):
        import os
        b = self.cfg["browser"]
        self._pw = sync_playwright().start()
        is_ci = bool(os.getenv("CI"))
        is_headless = is_ci or os.getenv("HEADLESS", "").lower() in ("1", "true", "yes")
        launch_kwargs = {
            "headless": True if is_headless else b.get("headless", False),
            "slow_mo": b.get("slow_mo_ms", 200),
        }
        if not is_ci and b.get("channel"):
            launch_kwargs["channel"] = b.get("channel")
        self._browser = self._pw.chromium.launch(**launch_kwargs)
        kwargs = {"storage_state": str(self.auth_state)} if self.auth_state.exists() else {}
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
                self._ctx.storage_state(path=str(self.auth_state))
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
                login_dialogs: list[str] = []

                def _on_login_dialog(dlg):
                    login_dialogs.append(dlg.message)
                    try:
                        dlg.accept()
                    except Exception:
                        pass

                p.on("dialog", _on_login_dialog)
                try:
                    p.fill(S.LOGIN_USERNAME, uname)
                    p.fill(S.LOGIN_PASSWORD, pwd)
                    p.locator(S.LOGIN_SUBMIT).click(timeout=25000, no_wait_after=True)
                    for _ in range(16):
                        p.wait_for_timeout(500)
                        u_now = p.url.lower()
                        if (
                            "teacher.elearningquran.com" in u_now
                            or "teachers.elearningquran.com" in u_now
                        ) and "login" not in u_now:
                            break
                        if login_dialogs:
                            break
                    p.wait_for_timeout(1000)
                finally:
                    try:
                        p.remove_listener("dialog", _on_login_dialog)
                    except Exception:
                        pass

                u_after = p.url.lower()
                logged_in_ok = (
                    "teacher.elearningquran.com" in u_after
                    or "teachers.elearningquran.com" in u_after
                ) and "login" not in u_after
                if not logged_in_ok:
                    err_parts = list(login_dialogs)
                    try:
                        inline_err = p.evaluate(
                            """() => {
                                const sels = ['.swal-text', '.swal-title', '[id*="lblErr"]', '[id*="lblMsg"]', '.alert-danger', '.text-danger', '#lblMessage'];
                                const found = [];
                                for (const s of sels) {
                                    document.querySelectorAll(s).forEach(el => {
                                        const t = (el.innerText || '').trim();
                                        if (t && t.length > 2) found.push(t);
                                    });
                                }
                                return [...new Set(found)].join(' | ');
                            }"""
                        )
                        if inline_err:
                            err_parts.append(inline_err)
                    except Exception:
                        pass
                    self.screenshot("login_failed")
                    detail = " | ".join(err_parts) if err_parts else f"Did not redirect to Teacher Portal (stayed on {p.url})"
                    raise RuntimeError(f"LOGIN_ERROR: {detail}")
            else:
                if os.getenv("CI"):
                    raise RuntimeError("LOGIN_ERROR: Missing SITE_USERNAME or SITE_PASSWORD in CI environment.")
                print("\n" + "=" * 65)
                print(">>> Please LOG IN in the Chrome window.")
                print(">>> Once logged in, press ENTER here in the terminal to continue...")
                print("=" * 65 + "\n")
                input()

            # Save fresh session state
            (ROOT / "state").mkdir(exist_ok=True)
            self._ctx.storage_state(path=str(self.auth_state))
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
        # Click 'ALL' alphabet filter FIRST so teachers with 0 students starting with 'A'
        # (e.g. Abbas Khuzema) still load all their students instead of timing out!
        try:
            self.frame.locator(S.ALPHABET_ALL_BTN).last.wait_for(timeout=15000)
            self._select_all_alphabet_filter()
        except Exception:
            pass

        try:
            self.frame.locator("button[id^='arr_container']").first.wait_for(timeout=20000)
            print("✅ Student Manager successfully loaded.")
        except Exception:
            # Verify whether the Student Manager frame actually loaded (just with 0 students)
            if p.locator(S.FRAME_STUDENT_MANAGER).count() > 0 and self.frame.locator(S.ALPHABET_ALL_BTN).count() > 0:
                print("ℹ️ Student Manager loaded with 0 student cards for this teacher.")
            else:
                self.screenshot("student_manager_load_failed")
                print(f"❌ Could not load student cards in frame. Current URL: {p.url}")
                raise

    def get_portal_roster(self) -> dict[str, dict]:
        """Read-only scan of all visible student cards in Student Manager.
        Returns { its: { 'name': str, 'completed_today': bool, 'no_class_today': bool } }.
        """
        if not self.frame:
            return {}
        self._select_all_alphabet_filter()
        # Evaluate inside frame DOM in a single fast JS pass (<100ms even for 300+ cards)
        try:
            frame_obj = self.page.frame_locator(S.FRAME_STUDENT_MANAGER)
            cards_data = frame_obj.locator("button[id^='arr_container']").evaluate_all(
                """(buttons) => {
                    const out = {};
                    for (const btn of buttons) {
                        const rawId = btn.getAttribute('id') || '';
                        const its = rawId.replace('arr_container', '').trim();
                        if (!its) continue;
                        const card = btn.parentElement;
                        let name = '';
                        if (card) {
                            const uname = (card.querySelector('p.user_name')?.innerText || '').trim();
                            const skill = (card.querySelector('p.skill')?.innerText || '').trim();
                            name = `${uname} ${skill}`.trim();
                            if (!name) {
                                const txt = (card.innerText || '').split(/\\r?\\n/).map(s => s.trim()).filter(Boolean);
                                for (const line of txt) {
                                    if (line === its || /^\\d{6,10}$/.test(line)) continue;
                                    if (/no class|evaluation|completed|cancel|ok/i.test(line)) continue;
                                    if (line.length >= 3) { name = line; break; }
                                }
                            }
                        }
                        const statusTitles = [...(card?.querySelectorAll('div.status [title]') || [])].map(e => e.getAttribute('title') || '');
                        const completed = statusTitles.some(t => /evaluation completed/i.test(t));
                        const noClassEl = document.querySelector(`div#left_container${CSS.escape(its)}`);
                        const noClass = noClassEl ? /no class/i.test(noClassEl.innerText || '') : false;
                        out[its] = { name, completed_today: completed, no_class_today: noClass, status_titles: statusTitles };
                    }
                    return out;
                }"""
            )
            if isinstance(cards_data, dict):
                return cards_data
        except Exception:
            pass

        # Fallback: simple button ID scan
        roster: dict[str, dict] = {}
        buttons = self.frame.locator("button[id^='arr_container']")
        count = buttons.count()
        for i in range(count):
            btn_id = buttons.nth(i).get_attribute("id") or ""
            its = btn_id.replace("arr_container", "").strip()
            if its:
                roster[its] = {"name": "", "completed_today": False, "no_class_today": False}
        return roster

    def get_portal_roster_its(self) -> set[str]:
        """Scan all visible student card buttons in Student Manager to discover this teacher's portal ITS roster."""
        return set(self.get_portal_roster().keys())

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

    @staticmethod
    def _read_wheel_text(loc) -> str:
        """Safely read active wheel span even when eLearning marks both 'Select' and a Surah/Ayah as .selected."""
        try:
            texts = [t.strip() for t in loc.all_inner_texts() if t and t.strip()]
        except Exception:
            try:
                return loc.first.inner_text().strip()
            except Exception:
                return ""
        if not texts:
            return ""
        non_select = [t for t in texts if t.lower() != "select"]
        return non_select[0] if non_select else texts[0]

    def _set_jadeed_ayah(self, frame: FrameLocator, target_ayah: int | str) -> int:
        def _check_modal():
            if frame.locator(".swal-modal, .swal-overlay--show-modal").count() > 0 or self.page.locator(".swal-modal, .swal-overlay--show-modal").count() > 0:
                txt = self._confirm_swal(force_cleanup=True).lower()
                if "marhala" in txt or "ikhtebaar" in txt:
                    raise RuntimeError("Marhala Ikhtebaar pending on portal - evaluation blocked by portal")

        _check_modal()
        cur_loc = frame.locator(S.JADEED_AYAH_SELECTED)
        btn_down = frame.locator(S.JADEED_AYAH_DOWN)
        btn_up = frame.locator(S.JADEED_AYAH_UP)

        target_ayah = int(target_ayah)
        cur_text = self._read_wheel_text(cur_loc)
        if not cur_text.isdigit():
            _check_modal()
            try:
                btn_down.click(timeout=2500)
            except Exception:
                _check_modal()
            self.page.wait_for_timeout(200)
            cur_text = self._read_wheel_text(cur_loc)
            if not cur_text.isdigit():
                _check_modal()
                try:
                    btn_up.click(timeout=2500)
                except Exception:
                    _check_modal()
                self.page.wait_for_timeout(200)
                cur_text = self._read_wheel_text(cur_loc)

        last_valid_val = int(cur_text) if cur_text.isdigit() else 1
        no_change_count = 0

        for _ in range(250):
            _check_modal()
            prev_text = cur_text
            if cur_text.isdigit():
                val = int(cur_text)
                last_valid_val = val
                if val == target_ayah:
                    break
                try:
                    if val < target_ayah:
                        btn_down.click(timeout=2500)
                    else:
                        btn_up.click(timeout=2500)
                except Exception:
                    _check_modal()
                    break
            else:
                # If touched non-digit (e.g. 'Select' at boundary), nudge back to valid number
                try:
                    btn_up.click(timeout=2500)
                except Exception:
                    _check_modal()
                self.page.wait_for_timeout(150)
                cur_text = self._read_wheel_text(cur_loc)
                if cur_text.isdigit():
                    last_valid_val = int(cur_text)
                break
            self.page.wait_for_timeout(100)
            cur_text = self._read_wheel_text(cur_loc)
            if cur_text == prev_text:
                no_change_count += 1
                if no_change_count >= 3:
                    break
            else:
                no_change_count = 0

        return last_valid_val

    def _set_jadeed_surah(
        self,
        frame: FrameLocator,
        target_surah: str | int,
        nizam: str = "new",
    ) -> tuple[bool, str, int]:
        """Navigate the Surah wheel to target_surah or the best available Surah towards target.

        Returns (is_exact_match, selected_surah_name, selected_surah_no).
        """
        def _check_modal():
            if frame.locator(".swal-modal, .swal-overlay--show-modal").count() > 0 or self.page.locator(".swal-modal, .swal-overlay--show-modal").count() > 0:
                txt = self._confirm_swal(force_cleanup=True).lower()
                if "marhala" in txt or "ikhtebaar" in txt:
                    raise RuntimeError("Marhala Ikhtebaar pending on portal - evaluation blocked by portal")

        _check_modal()
        cur_loc = frame.locator(S.JADEED_SURAH_SELECTED)
        btn_down = frame.locator(S.JADEED_SURAH_DOWN)
        btn_up = frame.locator(S.JADEED_SURAH_UP)

        target_res = surahs.resolve(target_surah)
        if not target_res:
            cur_text = self._read_wheel_text(cur_loc)
            res = surahs.resolve(cur_text)
            return (False, res[1] if res else cur_text, res[0] if res else 0)

        target_num, target_name, _ = target_res
        target_rank = syllabus.syllabus_rank(target_num, 1, nizam=nizam)

        def _get_cur_surah() -> tuple[int, str] | None:
            txt = self._read_wheel_text(cur_loc)
            r = surahs.resolve(txt)
            return (r[0], r[1]) if r else None

        # Check initial surah on wheel
        init_info = _get_cur_surah()
        seen_surahs: dict[int, str] = {}
        if init_info:
            seen_surahs[init_info[0]] = init_info[1]
            if init_info[0] == target_num:
                return (True, target_name, target_num)

        # Explore wheel in both directions (down and up) to find target or all available surahs
        # 1. Scan down
        no_change = 0
        last_txt = self._read_wheel_text(cur_loc)
        for _ in range(25):
            _check_modal()
            try:
                btn_down.click(timeout=2500)
            except Exception:
                _check_modal()
                break
            self.page.wait_for_timeout(180)
            cur_txt = self._read_wheel_text(cur_loc)
            info = _get_cur_surah()
            if info:
                seen_surahs[info[0]] = info[1]
                if info[0] == target_num:
                    return (True, target_name, target_num)
            if cur_txt == last_txt:
                no_change += 1
                if no_change >= 2:
                    break
            else:
                no_change = 0
            last_txt = cur_txt

        # 2. Scan up (scroll back up past start towards the other end)
        no_change = 0
        last_txt = self._read_wheel_text(cur_loc)
        for _ in range(50):
            _check_modal()
            try:
                btn_up.click(timeout=2500)
            except Exception:
                _check_modal()
                break
            self.page.wait_for_timeout(180)
            cur_txt = self._read_wheel_text(cur_loc)
            info = _get_cur_surah()
            if info:
                seen_surahs[info[0]] = info[1]
                if info[0] == target_num:
                    return (True, target_name, target_num)
            if cur_txt == last_txt:
                no_change += 1
                if no_change >= 2:
                    break
            else:
                no_change = 0
            last_txt = cur_txt

        # If target was not found on the wheel, pick best available Surah towards target:
        # Highest syllabus rank <= target_rank in this student's Nizam (old or new)
        valid_candidates = [
            (s_no, s_name, syllabus.syllabus_rank(s_no, 1, nizam=nizam))
            for s_no, s_name in seen_surahs.items()
            if syllabus.syllabus_rank(s_no, 1, nizam=nizam) <= target_rank
        ]

        if valid_candidates:
            best_no, best_name, _ = max(valid_candidates, key=lambda c: c[2])
        elif seen_surahs:
            best_no, best_name = min(
                seen_surahs.items(),
                key=lambda item: abs(syllabus.syllabus_rank(item[0], 1, nizam=nizam) - target_rank)
            )
        else:
            info = _get_cur_surah()
            return (False, info[1] if info else "", info[0] if info else 0)

        # Navigate the wheel to best_no
        cur_info = _get_cur_surah()
        if cur_info and cur_info[0] == best_no:
            print(f"  ℹ️ Target Surah '{target_name}' (Surah {target_num}) not on wheel. Selected best available '{best_name}' (Surah {best_no}).")
            return (False, best_name, best_no)

        # Scroll down to find best_no
        for _ in range(25):
            cur_info = _get_cur_surah()
            if cur_info and cur_info[0] == best_no:
                break
            btn_down.click()
            self.page.wait_for_timeout(180)

        cur_info = _get_cur_surah()
        if not (cur_info and cur_info[0] == best_no):
            # Scroll up to find best_no
            for _ in range(50):
                cur_info = _get_cur_surah()
                if cur_info and cur_info[0] == best_no:
                    break
                btn_up.click()
                self.page.wait_for_timeout(180)

        cur_info = _get_cur_surah()
        final_name = cur_info[1] if cur_info else best_name
        final_no = cur_info[0] if cur_info else best_no

        print(f"  ℹ️ Target Surah '{target_name}' (Surah {target_num}) not on wheel. Selected best available '{final_name}' (Surah {final_no}).")
        return (False, final_name, final_no)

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
        self.last_audit = {
            "its": rec.its,
            "software_surah": rec.jadeed_surat,
            "software_ayah": rec.jadeed_ayah,
        }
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
                self.last_audit["already_completed"] = True
                return "SKIPPED (Evaluation already completed today on portal)"

        # Guard 3: Check "No class Found" / "No class today" banner before click
        no_class_box = f.locator(S.NO_CLASS_CONTAINER.format(its=rec.its))
        if no_class_box.count() > 0 and "no class" in no_class_box.inner_text().lower():
            cancel_btn = f.locator(S.NO_CLASS_CANCEL.format(its=rec.its))
            if cancel_btn.count() > 0 and cancel_btn.is_visible():
                cancel_btn.click()
            self.last_audit["no_class"] = True
            return "SKIPPED (No class today on portal)"

        # Scroll into view and click student arrow
        btn.scroll_into_view_if_needed()
        btn.click()

        # Guard 4: Check if alert appears after clicking student
        self.page.wait_for_timeout(600)
        swal = f.locator(S.SWAL_MODAL)
        if swal.count() > 0:
            raw_msg = swal.first.inner_text().strip()
            msg = raw_msg.lower()
            if "first time" in msg or "evaluating this student for the first time" in msg:
                self._confirm_swal(force_cleanup=True)
                self._ensure_on_student_list()
                self.last_audit["first_time"] = True
                return "SKIPPED (First time evaluation - skipped per instruction)"
            if "no class" in msg or "class not found" in msg or "not scheduled" in msg:
                self._confirm_swal(force_cleanup=True)
                self._ensure_on_student_list()
                self.last_audit["no_class"] = True
                return "SKIPPED (No class today alert)"
            if "already completed" in msg or "already evaluated" in msg or "already entered" in msg:
                self._confirm_swal(force_cleanup=True)
                self._ensure_on_student_list()
                self.last_audit["already_completed"] = True
                return "SKIPPED (Evaluation already completed today on portal)"
            if "marhala" in msg or "ikhtebaar" in msg:
                self._confirm_swal(force_cleanup=True)
                self._ensure_on_student_list()
                self.last_audit.update({
                    "marhala_pending": True,
                    "marhala_stage": "card_click",
                    "portal_message": raw_msg[:200],
                })
                return "SKIPPED (Marhala Ikhtebaar pending on portal - evaluation blocked by portal)"

        # Determine which section we landed on: Attendance, Murajaah, or Jadeed
        attendance_visible = False
        murajaah_visible = False
        jadeed_visible = False

        for _ in range(12):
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
                alert_text = self._confirm_swal(force_cleanup=True)
                self._ensure_on_student_list()
                if "marhala" in alert_text.lower() or "ikhtebaar" in alert_text.lower():
                    return "SKIPPED (Marhala Ikhtebaar pending on portal - evaluation blocked by portal)"
                return f"SKIPPED ({alert_text})"
            swal_page = self.page.locator(S.SWAL_MODAL)
            if swal_page.count() > 0:
                alert_text = self._confirm_swal(force_cleanup=True)
                self._ensure_on_student_list()
                if "marhala" in alert_text.lower() or "ikhtebaar" in alert_text.lower():
                    return "SKIPPED (Marhala Ikhtebaar pending on portal - evaluation blocked by portal)"
                return f"SKIPPED ({alert_text})"
            if container.locator(S.EVALUATION_COMPLETED_DOT).count() > 0 or f.locator("*:has-text('already completed'), *:has-text('already entered'), *:has-text('already evaluated')").count() > 0:
                self._ensure_on_student_list()
                return "SKIPPED (Evaluation already completed today on portal)"
            self._ensure_on_student_list()
            return "SKIPPED (Evaluation screen did not open on portal)"

        # Section 1: Attendance
        if attendance_visible:
            # Check inline banner for first-time evaluation
            if f.locator(S.FIRST_TIME_BANNER).count() > 0 or f.locator("*:has-text('evaluating this student for the first time')").count() > 0:
                self._ensure_on_student_list()
                return "SKIPPED (First time evaluation - skipped per instruction)"

            # User Rule: "no absences in any case" - always mark Present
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

            # Present status (and any student without entry) -> Murajaah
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
            selected_juz_list: list[JuzEvaluation] = []
            selected_juz_numbers: set[int] = set()

            # Check if on "Select Juz" screen (book icons container)
            juz_container = f.locator(".juz-selection-container")
            if juz_container.count() > 0 and juz_container.first.is_visible():
                # Phase 1: Click recited Murajat Juz (if student has entries)
                for j_eval in rec.murajaah:
                    lbl = f.locator(S.MURAJAAH_JUZ_LABEL.format(juz=j_eval.juz))
                    if lbl.count() > 0 and lbl.first.is_visible():
                        chk = f.locator(f"input[id='{j_eval.juz}']")
                        if chk.count() == 0 or not chk.is_checked():
                            lbl.first.scroll_into_view_if_needed()
                            lbl.first.click()
                            selected_juz_list.append(j_eval)
                            selected_juz_numbers.add(j_eval.juz)
                            print(f"  ✅ Selected recited Juz {j_eval.juz} ({j_eval.marks if j_eval.marks is not None else 8}★)")
                            self.page.wait_for_timeout(350)

                            # If clicking this Juz satisfied the portal cycle and opened the rating screen, stop!
                            if not juz_container.first.is_visible():
                                break
                    else:
                        print(f"  ℹ️ Recited Juz {j_eval.juz} not in portal available books.")

                # Phase 2: If the portal is STILL on "Select Juz" (needs more Juz to fulfill cycle quota,
                # or student had no murajah recited today):
                # Try clicking unselected visible books up to a maximum of 5 until marks screen appears!
                max_attempts = 5
                while juz_container.first.is_visible() and max_attempts > 0:
                    max_attempts -= 1
                    avail_labels = juz_container.locator("label")
                    count = avail_labels.count()
                    if count == 0:
                        break

                    # Collect unselected visible book labels
                    unselected = []
                    for i in range(count):
                        cand = avail_labels.nth(i)
                        if not cand.is_visible():
                            continue
                        cand_for = cand.get_attribute("for")
                        if cand_for:
                            chk = f.locator(f"input[id='{cand_for}']")
                            if chk.count() == 0 or not chk.is_checked():
                                unselected.append((cand, cand_for))

                    if not unselected:
                        break

                    # Pick a RANDOM unselected book (instead of always picking first book / Sipara 30)
                    cand_lbl, cand_for = random.choice(unselected)
                    cand_lbl.scroll_into_view_if_needed()
                    cand_lbl.click()
                    self.page.wait_for_timeout(350)

                    try:
                        j_num = int(cand_for)
                        rand_mark = random.choice([7, 8, 9])
                        if j_num not in selected_juz_numbers:
                            selected_juz_list.append(JuzEvaluation(juz=j_num, marks=rand_mark))
                            selected_juz_numbers.add(j_num)
                            print(f"  🎲 Auto-selected random Juz {j_num} ({rand_mark}★)")
                    except ValueError:
                        pass

                    # Check if rating screen opened
                    if not juz_container.first.is_visible():
                        break

            # Phase 3: Wait for rating screen to appear
            try:
                f.locator(".select-grade-hifz, .grade-container, .star-widget").first.wait_for(timeout=6000)
            except Exception:
                pass

            # Phase 4: Rate each selected Juz
            if not selected_juz_list and rec.murajaah:
                selected_juz_list = list(rec.murajaah)

            for j_eval in selected_juz_list:
                mark = j_eval.marks if j_eval.marks is not None else 8
                juz = j_eval.juz
                # 1. Try label[for='rate-{mark}{juz}']
                star = f.locator(S.MURAJAAH_RATE_STAR.format(mark=mark, juz=juz))
                if star.count() == 0 or not star.first.is_visible():
                    # 2. Try generic label[for='rate-{mark}']
                    star = f.locator(f"label[for='rate-{mark}']")
                if star.count() == 0 or not star.first.is_visible():
                    # 3. Try input name
                    star = f.locator(f"input[name='rate{juz}'][value='{mark}'] ~ label, input[name='rate'][value='{mark}'] ~ label")

                if star.count() > 0 and star.first.is_visible():
                    star.first.scroll_into_view_if_needed()
                    star.first.click()
                    self.page.wait_for_timeout(250)
                else:
                    print(f"  ⚠️ Could not locate star rating {mark} for Juz {juz}")

            # Ensure any remaining unrated star widgets receive a default rating of 8
            unrated_groups = f.locator(".star-widget")
            for i in range(unrated_groups.count()):
                group = unrated_groups.nth(i)
                if group.locator("input:checked").count() == 0:
                    star_8 = group.locator("label[for*='-8'], input[value='8'] ~ label, label.fas.fa-star").nth(2)
                    if star_8.count() > 0 and star_8.is_visible():
                        star_8.click()
                        self.page.wait_for_timeout(200)

            # Phase 5: Submit Murajaah
            submit_btn = f.locator(S.MURAJAAH_SUBMIT)
            if submit_btn.count() > 0 and submit_btn.first.is_visible():
                submit_btn.first.click()
                self.page.wait_for_timeout(1000)
            else:
                skip_btn = f.locator("button.custom-btn:has-text('Skip')")
                if skip_btn.count() > 0 and skip_btn.first.is_visible():
                    skip_btn.first.click()
                    self.page.wait_for_timeout(800)

            # Check for Marhala pending, first time, or regular confirmation
            self.page.wait_for_timeout(800)
            swal = f.locator(S.SWAL_MODAL)
            if swal.count() == 0:
                swal = self.page.locator(S.SWAL_MODAL)
            if swal.count() > 0:
                modal_text = swal.first.inner_text().lower()
                if "first time" in modal_text or "evaluating this student for the first time" in modal_text:
                    self._confirm_swal(force_cleanup=True)
                    self._ensure_on_student_list()
                    return "SKIPPED (First time evaluation - skipped per instruction)"
                if "marhala" in modal_text or "ikhtebaar" in modal_text:
                    self._confirm_swal(force_cleanup=True)
                    self._ensure_on_student_list()
                    return "SKIPPED (Marhala Ikhtebaar pending on portal - evaluation blocked by portal)"
                self._confirm_swal(force_cleanup=True)

            try:
                f.locator(".surat-ayyat-container, button:has-text('Submit'), div:has-text('Previous Hifz Entered')").first.wait_for(timeout=12000)
                jadeed_visible = True
            except Exception:
                if f.locator(S.SWAL_MODAL).count() > 0 or self.page.locator(S.SWAL_MODAL).count() > 0:
                    alert_text = self._confirm_swal(force_cleanup=True)
                    self._ensure_on_student_list()
                    if "marhala" in alert_text.lower() or "ikhtebaar" in alert_text.lower():
                        return "SKIPPED (Marhala Ikhtebaar pending on portal - evaluation blocked by portal)"
                    return f"SKIPPED ({alert_text})"
                self._ensure_on_student_list()
                return "DONE (Completed Murajaah; no Jadeed section displayed)"

        # Section 3: Jadeed
        if jadeed_visible or f.locator(".surat-ayyat-container, div:has-text('Previous Hifz Entered')").first.is_visible():
            try:
                # Check if Marhala modal popped up late
                swal = f.locator(S.SWAL_MODAL)
                if swal.count() == 0:
                    swal = self.page.locator(S.SWAL_MODAL)
                if swal.count() > 0 and swal.first.is_visible():
                    modal_text = swal.first.inner_text().lower()
                    if "marhala" in modal_text or "ikhtebaar" in modal_text:
                        self._confirm_swal(force_cleanup=True)
                        self._ensure_on_student_list()
                        return "SKIPPED (Marhala Ikhtebaar pending on portal - evaluation blocked by portal)"
                    self._confirm_swal(force_cleanup=True)

                if rec.marhala_pending or not rec.jadeed_surat or not rec.jadeed_ayah:
                    skip_btn = f.locator(S.JADEED_SKIP)
                    if skip_btn.count() > 0 and skip_btn.is_visible():
                        skip_btn.click()
                        self._confirm_swal(force_cleanup=True)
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

                student_nizam = "old" if str(getattr(rec, "nizam", "new") or "new").strip().lower() == "old" else "new"
                prev_pos = syllabus.parse_web_previous_hifz(prev_hifz_text)
                if prev_pos:
                    web_surah_num, web_ayah = prev_pos
                    # Compare using this student's Nizam ('old': 30 rev then 1->29 fwd, 'new': 30->26 rev then 1->25 fwd)
                    cmp = syllabus.compare_progress(
                        web_surah_num, web_ayah, rec.jadeed_surat, rec.jadeed_ayah, nizam=student_nizam
                    )
                    self.last_audit.update({
                        "nizam": student_nizam,
                        "web_surah": web_surah_num,
                        "web_ayah": web_ayah,
                        "web_raw": prev_hifz_text[:200],
                        "cmp": cmp,
                        "position": "AHEAD" if cmp > 0 else ("SYNCED" if cmp == 0 else "BEHIND"),
                    })

                    # If website is already forward or matched (cmp >= 0), skip Jadeed
                    if cmp >= 0:
                        print(f"  ℹ️ Portal is already forward/matched [{student_nizam} nizam] ({prev_hifz_text}). Skipping Jadeed.")
                        skip_btn = f.locator(S.JADEED_SKIP)
                        if skip_btn.count() > 0 and skip_btn.first.is_visible():
                            skip_btn.first.click()
                            self._confirm_swal(force_cleanup=True)
                            self.page.wait_for_timeout(500)
                        self._ensure_on_student_list()
                        return f"DONE (Jadeed skipped: portal already at/ahead of target at Surah {web_surah_num}:{web_ayah})"
                    else:
                        print(f"  ℹ️ Portal is backward [{student_nizam} nizam] ({prev_hifz_text}). Advancing to target {rec.jadeed_surat} Ayah {rec.jadeed_ayah}...")

                # Step to target Surah & Ayah
                is_exact, actual_surah_name, actual_surah_no = self._set_jadeed_surah(
                    f, rec.jadeed_surat, nizam=student_nizam
                )

                # Wait for Ayah wheel to update to the selected Surah
                self.page.wait_for_timeout(600)

                if not is_exact:
                    # Target surah is ahead in Supabase, but not reachable on portal wheel yet.
                    # Per user rule: advance best available Surah (e.g. An-Najm) to max allowed (~1 page forward)
                    print(f"  ℹ️ Target Surah '{rec.jadeed_surat}' not on wheel. Selected best available Surah '{actual_surah_name}' (Surah {actual_surah_no}). Advancing to max allowed Ayah...")
                    actual_ayah = self._set_jadeed_ayah(f, 999)

                    j_mark = rec.jadeed_marks if (rec.jadeed_marks and rec.jadeed_marks >= 8) else random.choice([8, 9])
                    star = f.locator(S.JADEED_RATE_STAR.format(mark=j_mark))
                    if star.count() > 0:
                        star.first.scroll_into_view_if_needed()
                        star.first.click()
                    self.page.wait_for_timeout(250)

                    f.locator(S.JADEED_SUBMIT).first.click()
                    self.page.wait_for_timeout(1000)
                    self._confirm_swal(force_cleanup=True)
                    self.page.wait_for_timeout(1000)
                    self._ensure_on_student_list()

                    return f"DONE (Portal backward: advanced {actual_surah_name} to max Ayah {actual_ayah} [{j_mark}★] towards target {rec.jadeed_surat} A:{rec.jadeed_ayah})"

                actual_ayah = self._set_jadeed_ayah(f, rec.jadeed_ayah)

                j_mark = rec.jadeed_marks if (rec.jadeed_marks and rec.jadeed_marks >= 8) else random.choice([8, 9])
                star = f.locator(S.JADEED_RATE_STAR.format(mark=j_mark))
                if star.count() > 0:
                    star.first.scroll_into_view_if_needed()
                    star.first.click()
                self.page.wait_for_timeout(250)

                if self.cfg["run"].get("confirm_each_save"):
                    input(f">>> Press Enter to confirm save for ITS {rec.its}...")

                f.locator(S.JADEED_SUBMIT).first.click()
                self.page.wait_for_timeout(1000)
                self._confirm_swal(force_cleanup=True)
                self.page.wait_for_timeout(1000)
                self._ensure_on_student_list()

                return f"DONE (Jadeed updated to {actual_surah_name} Ayah {actual_ayah} [{j_mark}★])"
            except RuntimeError as e:
                err_str = str(e)
                if "marhala" in err_str.lower() or "ikhtebaar" in err_str.lower():
                    self.last_audit.update({
                        "marhala_pending": True,
                        "marhala_stage": "jadeed",
                        "portal_message": err_str[:200],
                    })
                self._confirm_swal(force_cleanup=True)
                self._ensure_on_student_list()
                return f"SKIPPED ({err_str})"

        self._ensure_on_student_list()
        return "DONE"

    def screenshot(self, name: str) -> str:
        d = ROOT / "screenshots"
        d.mkdir(exist_ok=True)
        path = d / f"{name}.png"
        self.page.screenshot(path=str(path), full_page=True)
        return str(path)
