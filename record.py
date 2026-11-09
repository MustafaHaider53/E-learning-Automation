"""Session recorder: you use the site normally; every click / field change / scroll is logged
with full element details, plus a screenshot and page HTML after each step.

Passwords are never logged (password fields are masked).
Output: recordings/<stamp>/events.jsonl, NNN.png, NNN.html
Usage:  .venv/bin/python record.py https://site-url
"""
from __future__ import annotations

import json
import sys
import time
from collections import deque
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent

JS = r"""
(() => {
  if (window.__recInstalled) return; window.__recInstalled = true;
  const cssPath = (el) => {
    const parts = [];
    while (el && el.nodeType === 1 && parts.length < 8) {
      let s = el.tagName.toLowerCase();
      if (el.id) { s += '#' + el.id; parts.unshift(s); break; }
      const cls = [...el.classList].slice(0, 3).join('.');
      if (cls) s += '.' + cls;
      const sib = el.parentElement ? [...el.parentElement.children].filter(c => c.tagName === el.tagName) : [];
      if (sib.length > 1) s += `:nth-of-type(${sib.indexOf(el) + 1})`;
      parts.unshift(s); el = el.parentElement;
    }
    return parts.join(' > ');
  };
  const isSecret = (el) => el && (el.type === 'password' || /pass|pwd|otp/i.test((el.name || '') + (el.id || '')));
  const describe = (el) => {
    if (!el || el.nodeType !== 1) return null;
    const attrs = {};
    for (const a of el.attributes) attrs[a.name] = isSecret(el) && a.name === 'value' ? '***' : a.value.slice(0, 200);
    const clickable = el.closest('a,button,[role=button],[onclick],input,select,label,li,td') || el;
    const r = el.getBoundingClientRect();
    return {
      tag: el.tagName.toLowerCase(), attrs, text: (el.innerText || '').trim().slice(0, 150),
      outer: el.outerHTML.slice(0, 1000), path: cssPath(el),
      clickable: clickable !== el ? { tag: clickable.tagName.toLowerCase(), path: cssPath(clickable),
                  outer: clickable.outerHTML.slice(0, 1000), text: (clickable.innerText || '').trim().slice(0, 150) } : null,
      context: (el.closest('tr,li,.card,.row,form,section') || {}).innerText?.trim().slice(0, 250) || '',
      rect: { x: Math.round(r.x), y: Math.round(r.y), w: Math.round(r.width), h: Math.round(r.height) },
    };
  };
  const snap = () => {
    const c = document.documentElement.cloneNode(true);
    c.querySelectorAll('script,style,link,meta,noscript').forEach(n => n.remove());
    c.querySelectorAll('input[type=password]').forEach(n => n.removeAttribute('value'));
    c.querySelectorAll('path').forEach(n => n.removeAttribute('d'));
    return c.outerHTML;
  };
  const popupText = () => {
    const m = document.querySelector('.swal-overlay--show-modal .swal-modal, .swal2-popup, .modal.show, .ant-modal, .ant-message, .toast');
    return m ? m.innerText.trim().slice(0, 500) : '';
  };
  document.addEventListener('click', e => window.__rec({ type: 'click', target: describe(e.target),
      x: e.clientX, y: e.clientY, url: location.href, title: document.title,
      popup: popupText(), frame_html: snap() }), true);
  // log every popup/toast the moment it appears (they often vanish before a screenshot)
  let lastPopup = '';
  new MutationObserver(() => {
    const t = popupText();
    if (t && t !== lastPopup) { lastPopup = t; window.__rec({ type: 'popup', text: t, url: location.href, frame_html: snap() }); }
    if (!t) lastPopup = '';
  }).observe(document, { childList: true, subtree: true, attributes: true, attributeFilter: ['class'] });
  document.addEventListener('change', e => {
    const el = e.target; let v = el.value;
    if (isSecret(el)) v = '***';
    else if (el.tagName === 'SELECT') v = (el.options[el.selectedIndex] || {}).text + ' [value=' + el.value + ']';
    else if (el.type === 'checkbox' || el.type === 'radio') v = el.checked;
    window.__rec({ type: 'change', target: describe(el), value: v, url: location.href });
  }, true);
  let st;
  document.addEventListener('scroll', e => {
    clearTimeout(st);
    st = setTimeout(() => {
      const t = e.target === document ? null : describe(e.target);
      window.__rec({ type: 'scroll', windowY: window.scrollY, container: t ? t.path : 'window',
                     containerY: t ? e.target.scrollTop : null, url: location.href });
    }, 500);
  }, true);
})();
"""


def main() -> None:
    url = sys.argv[1] if len(sys.argv) > 1 else "about:blank"
    out = ROOT / "recordings" / time.strftime("%Y%m%d_%H%M%S")
    out.mkdir(parents=True)
    log = (out / "events.jsonl").open("a", encoding="utf-8")
    queue: deque = deque()
    n = 0

    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="chrome", headless=False)
        ctx = browser.new_context(viewport={"width": 1400, "height": 850})
        ctx.expose_binding("__rec", lambda src, data: queue.append((src["page"], data)))
        ctx.add_init_script(JS)

        def on_nav(frame):
            if frame == frame.page.main_frame:
                queue.append((frame.page, {"type": "navigate", "url": frame.url}))

        ctx.on("page", lambda p: (p.on("framenavigated", on_nav),
                                  queue.append((p, {"type": "new_tab", "url": p.url}))))
        page = ctx.new_page()
        page.goto(url)
        print(f"\nRecording to {out}\nUse the site normally. Close the browser window when finished.\n")

        while True:
            pages = [p for p in ctx.pages if not p.is_closed()]
            if not pages:
                break
            try:
                pages[-1].wait_for_timeout(400)
            except Exception:
                break
            while queue:
                pg, data = queue.popleft()
                n += 1
                data["step"], data["ts"] = n, time.strftime("%H:%M:%S")
                fh = data.pop("frame_html", None)
                if fh:  # DOM of the frame (incl. iframes) exactly at click time
                    (out / f"{n:03d}_frame.html").write_text(fh, encoding="utf-8")
                if data["type"] == "click" and len(queue) > 3:
                    pass  # rapid clicks (e.g. arrow spinners): skip screenshot to keep up
                else:
                    try:
                        pg.wait_for_timeout(300 if data["type"] == "popup" else 700)
                        pg.screenshot(path=str(out / f"{n:03d}.png"))
                    except Exception as e:  # page closed / navigating
                        data["capture_error"] = str(e)[:120]
                log.write(json.dumps(data, ensure_ascii=False) + "\n")
                log.flush()
                t = data.get("target") or {}
                label = data.get("text") or t.get("text") or t.get("tag") or data.get("url", "")
                print(f"[{n:03d}] {data['type']:<9} {label[:70]!r}")

        try:
            (ROOT / "state").mkdir(exist_ok=True)
            ctx.storage_state(path=str(ROOT / "state" / "auth.json"))
        except Exception:
            pass
        browser.close()
    print(f"\nSaved {n} steps to {out}")


if __name__ == "__main__":
    main()

