import re
from pathlib import Path

PAGES = Path(__file__).resolve().parents[1] / "dashboard"
ROUTES = {"judges": "/judges", "studio": "/studio", "playground": "/playground", "operators": "/operators", "index": "/"}


def test_every_page_has_the_same_menu_and_marks_itself():
    menus = set()
    for name, route in ROUTES.items():
        menu = re.search(r'<div class="pages">(.*?)</div>', (PAGES / f"{name}.html").read_text())[1]
        assert re.findall(r'href="([^"]+)" aria-current="page"', menu) == [route]
        menus.add(menu.replace(' aria-current="page"', ""))
    assert len(menus) == 1 and re.findall(r'href="([^"]+)"', menus.pop()) == list(ROUTES.values())
