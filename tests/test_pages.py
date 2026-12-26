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


def test_a_shared_link_shows_a_picture_and_says_what_the_page_is():
    from neurons.dashboard import ROOT
    assert (PAGES / "og.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n" and '"/og.png"' in (ROOT / "neurons/dashboard.py").read_text()
    titles = set()
    for name, route in ROUTES.items():
        page = (PAGES / f"{name}.html").read_text()
        assert 'content="https://quenchai.duckdns.org/og.png"' in page and f'og:url" content="https://quenchai.duckdns.org{route}"' in page
        titles.add(re.search(r'og:title" content="([^"]+)"', page)[1])
    assert len(titles) == len(ROUTES)


def test_every_page_can_be_light_or_dark():
    script = (PAGES / "theme.js").read_text()
    assert "localStorage" in script and "themechange" in (PAGES / "play/wall.js").read_text()
    for name in ROUTES:
        page = (PAGES / f"{name}.html").read_text()
        device, chosen = re.search(r':root:not\(\[data-theme="dark"\]\) \{([^}]*)\}', page)[1], re.search(r':root\[data-theme="light"\] \{([^}]*)\}', page)[1]
        assert device.split() == chosen.split() and len(device.split()) > 40    # the same colours, whoever asked for them
        assert page.index('src="/theme.js"') < page.index("<style>")            # before anything is drawn
