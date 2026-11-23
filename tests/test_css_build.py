"""The checked-in CSS bundle must be usable without the Tailwind CDN."""

from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent


def test_local_tailwind_bundle_is_served() -> None:
    html = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    css = (ROOT / "frontend" / "styles.css").read_text(encoding="utf-8")

    assert 'href="/frontend/styles.css"' in html
    assert "cdn.tailwindcss.com" not in html
    assert len(css) > 10_000
    for selector in (".hidden", ".min-h-screen", ".flex", ".bg-slate-950"):
        assert selector in css
