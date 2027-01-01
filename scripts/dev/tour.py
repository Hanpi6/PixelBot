"""用浏览器打开后台的每一页，检查报错、横向溢出和读不到的内容，截图存到 logs/dev/site/。

先在另一个终端运行 python scripts/dev/site.py，再：
    python scripts/dev/tour.py              # 全部页面：电脑浅色、手机深色、只读账号
    python scripts/dev/tour.py names cards  # 只看这几页

需要 pip install playwright。会用电脑上的 Chrome 或 Edge，都没有时运行 playwright install chromium。
"""

from __future__ import annotations

import sys

from _env import OUT, PASSWORD, ROOT
from playwright.sync_api import Error, sync_playwright

for stream in (sys.stdout, sys.stderr):
    stream.reconfigure(encoding="utf-8", errors="replace")
BASE = "http://127.0.0.1:8080"
READY = "#main .page-body > :not(.loading)"
FOLDER = OUT / "site"
# 名称、宽、高、主题、账号
VIEWS = [("desktop", 1360, 860, "light", "owner"), ("mobile", 390, 844, "dark", "owner"), ("viewer", 1360, 860, "light", "viewer")]
BAD = ("undefined", "NaN", "[object", "加载失败", "Invalid Date")


def launch(pw):
    for channel in ("chrome", "msedge", None):
        try:
            return pw.chromium.launch(channel=channel, args=["--no-proxy-server"])
        except Error:
            continue
    raise SystemExit("没有可用的浏览器，运行 playwright install chromium")


def login(context, user: str = "owner"):
    """返回 (页面, 错误列表)。写自己的检查脚本时可以 from tour import launch, login, go。"""
    page, errors = context.new_page(), []
    page.on("pageerror", lambda e: errors.append(f"{page.url} {e}"))
    page.on("console", lambda m: m.type == "error" and errors.append(f"{page.url} {m.text}"))
    page.goto(BASE + "/login")
    page.fill("#username", user)
    page.fill("#password", PASSWORD)
    page.click("#submit")
    page.wait_for_selector(READY, timeout=20000)
    return page, errors


def go(page, name: str) -> None:
    page.evaluate("h => { location.hash = h }", f"#/{name}")
    page.wait_for_timeout(150)
    page.wait_for_selector(READY, timeout=25000)
    page.wait_for_timeout(250)


def main() -> None:
    FOLDER.mkdir(parents=True, exist_ok=True)
    names = sys.argv[1:] or sorted(p.stem for p in (ROOT / "frontend" / "static" / "admin" / "pages").glob("*.js"))
    problems = 0
    with sync_playwright() as pw:
        browser = launch(pw)
        for view, width, height, scheme, user in VIEWS:
            page, errors = login(browser.new_context(viewport={"width": width, "height": height}, color_scheme=scheme), user)
            for name in names:
                go(page, name)
                wide = page.evaluate("document.documentElement.scrollWidth - innerWidth")
                found = [w for w in BAD if w in page.inner_text(".page-body")]
                if wide > 0 or found:
                    problems += 1
                    print(f"{view} {name}: 超出 {wide}px {found}")
                page.screenshot(path=str(FOLDER / f"{view}-{name}.png"), full_page=view == "desktop")
            problems += len(errors)
            print(f"{view}: {len(names)} 页，浏览器报错 {errors or '没有'}")
        browser.close()
    print(f"截图在 {FOLDER}，{problems} 个问题")


if __name__ == "__main__":
    main()
