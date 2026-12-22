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


def test_detail_starts_folded_and_linked_studies_exist():
    home, judges = ((PAGES / f"{n}.html").read_text() for n in ("index", "judges"))
    assert home.count('<details class="panel fold">') == 6 and "<details open" not in home + judges
    for name in ("settlement", "crate", "comparison"):
        assert f'<details class="fold" id="{name}">' in judges
    for target in re.findall(r'href="#([\w-]+)"', judges):
        assert f'id="{target}"' in judges
    assert 'href="/judges#settlement"' in (PAGES / "studio.html").read_text()
