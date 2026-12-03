"""確認画面の操作を Playwright で録画する（見た目用のカーソル付き）。
使い方: python record_review.py <URL> <出力フォルダ>"""
import shutil
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

URL, OUT = sys.argv[1], Path(sys.argv[2])
VW, VH = 1440, 810

CURSOR = """
(() => {
  const c = document.createElement('div');
  c.innerHTML = '<svg width="28" height="28" viewBox="0 0 28 28"><path d="M3 2 L3 22 L8.5 17 L12.5 26 L16 24.5 L12 15.5 L19.5 15.5 Z" fill="white" stroke="black" stroke-width="1.6" stroke-linejoin="round"/></svg>';
  Object.assign(c.style, {position: 'fixed', left: '0', top: '0', zIndex: 2147483647, pointerEvents: 'none', transform: 'translate(-3px,-2px)', transition: 'none'});
  const ring = document.createElement('div');
  Object.assign(ring.style, {position: 'fixed', width: '34px', height: '34px', borderRadius: '50%', border: '3px solid #ff9f43', zIndex: 2147483646, pointerEvents: 'none', opacity: 0, transform: 'translate(-17px,-17px)', transition: 'opacity .25s'});
  const add = () => { document.body.append(ring, c); };
  document.readyState === 'loading' ? addEventListener('DOMContentLoaded', add) : add();
  addEventListener('mousemove', e => { c.style.left = e.clientX + 'px'; c.style.top = e.clientY + 'px'; ring.style.left = e.clientX + 'px'; ring.style.top = e.clientY + 'px'; }, true);
  addEventListener('mousedown', () => { ring.style.opacity = 1; }, true);
  addEventListener('mouseup', () => { setTimeout(() => ring.style.opacity = 0, 200); }, true);
  // キー操作を画面下に表示する
  const k = document.createElement('div');
  Object.assign(k.style, {position: 'fixed', right: '24px', bottom: '24px', zIndex: 2147483647, pointerEvents: 'none', font: '600 22px -apple-system, sans-serif', color: '#fff', background: 'rgba(20,20,28,.85)', padding: '8px 16px', borderRadius: '10px', opacity: 0, transition: 'opacity .2s'});
  let timer;
  addEventListener('keydown', e => { if (!document.body.contains(k)) document.body.append(k);
    const name = {' ': 'Space', 'ArrowLeft': '←', 'ArrowRight': '→'}[e.key] || e.key.toUpperCase();
    k.textContent = (e.shiftKey && e.key.startsWith('Arrow') ? 'Shift + ' : '') + name; k.style.opacity = 1;
    clearTimeout(timer); timer = setTimeout(() => k.style.opacity = 0, 700); }, true);
})();
"""


def main():
    tmp = OUT / "_pw"
    shutil.rmtree(tmp, ignore_errors=True)
    with sync_playwright() as p:
        b = p.chromium.launch()
        ctx = b.new_context(viewport={"width": VW, "height": VH}, record_video_dir=str(tmp), record_video_size={"width": VW, "height": VH},
                            color_scheme="dark")
        ctx.add_init_script(CURSOR)
        pg = ctx.new_page()
        t0 = time.time()
        marks = {}
        mark = lambda name: marks.__setitem__(name, round(time.time() - t0, 2))
        pg.goto(URL)
        pg.wait_for_function("document.querySelectorAll('video').length > 0 && [...document.querySelectorAll('video')].slice(0,4).every(v => v.readyState >= 2)")
        pg.mouse.move(VW * 0.55, VH * 0.45)
        pg.wait_for_timeout(1200)
        mark("loaded")

        # 一覧をゆっくりスクロールして、セッションが並んでいることを見せる
        for _ in range(14):
            pg.mouse.wheel(0, 90); pg.wait_for_timeout(70)
        pg.wait_for_timeout(500)
        for _ in range(14):
            pg.mouse.wheel(0, -90); pg.wait_for_timeout(50)
        pg.wait_for_timeout(300)
        mark("scrolled")

        # s01（2枚目のカード）の開始側へ
        card = pg.locator("section.card").nth(1)
        card.scroll_into_view_if_needed()
        pg.evaluate("window.scrollBy(0, document.querySelectorAll('section.card')[1].getBoundingClientRect().top - 70)")
        pg.wait_for_timeout(600)
        canvas = card.locator("canvas.tl").first
        box = canvas.bounding_box()
        y = box["y"] + box["height"] * 0.55
        cut_x = box["x"] + box["width"] * 0.5  # 初期表示は切り位置 ±15 秒なので中央が切り位置
        mark("s01")

        # 呼び込みの声が入っているあたりをクリックして再生
        pg.mouse.move(box["x"] + box["width"] * 0.3, y, steps=25)
        pg.mouse.down(); pg.mouse.up()
        pg.wait_for_timeout(300)
        pg.keyboard.press(" ")
        pg.wait_for_timeout(2600)
        pg.keyboard.press(" ")
        pg.wait_for_timeout(500)
        mark("played")

        # 赤線をドラッグして、呼び込みの声を含める
        pg.mouse.move(cut_x, box["y"] + 6, steps=20)
        pg.wait_for_timeout(300)
        pg.mouse.down()
        pg.mouse.move(box["x"] + box["width"] * 0.36, box["y"] + 6, steps=35)
        pg.mouse.up()
        pg.wait_for_timeout(900)
        mark("dragged")

        # ±2秒に寄せてコマ送り → I で確定
        pg.mouse.move(box["x"] + box["width"] * 0.36, y, steps=10)
        card.get_by_role("button", name="±2秒").first.click()
        pg.wait_for_timeout(600)
        for _ in range(4):
            pg.keyboard.press("ArrowLeft"); pg.wait_for_timeout(330)
        pg.keyboard.press("i")
        pg.wait_for_timeout(1800)
        mark("set")
        # 新しい切り位置から再生して、呼び込み → 本編が始まるところを見せる
        btn = card.get_by_role("button", name="▶ 切り位置から").first
        bb = btn.bounding_box()
        pg.mouse.move(bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2, steps=20)
        pg.mouse.down(); pg.mouse.up()
        pg.wait_for_timeout(7000)
        mark("end")
        ctx.close(); b.close()
    vid = next(tmp.glob("*.webm"))
    dst = OUT / "review.webm"
    vid.replace(dst)
    shutil.rmtree(tmp, ignore_errors=True)
    print(dst, marks)


main()
