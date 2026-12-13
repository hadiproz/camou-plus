"""Deterministic loopback pages shared by the SDK integration tests."""

import base64
import gzip
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Self
from urllib.parse import parse_qs, unquote, urlsplit

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)
PAGES = {
    "/": """<!doctype html><html lang="en"><head>
        <title>Fixture Home</title><meta name="description" content="Fixture description">
        <meta property="og:title" content="OG Fixture Title"><meta property="og:image" content="/img/og.png">
        <meta name="keywords" content="alpha,beta">
        <meta property="article:published_time" content="2024-01-02T03:04:05Z">
        <link rel="canonical" href="/"><link rel="icon" href="/favicon.ico"></head><body>
        <nav><a href="/nav-link">NavLink</a></nav><header>Header noise</header>
        <main><h1>Fixture Main Heading</h1>
          <p>This is the primary paragraph of the fixture document, long enough to be treated
             as real prose content by the summarizer heuristic and the markdown extraction path.</p>
          <p>Second paragraph with <a href="/page-a">Page A</a> and
             <a href="https://external.example.org/x">External</a>.</p>
          <ul><li>Item one</li><li>Item two</li></ul>
          <table><tr><th>H1</th><th>H2</th></tr><tr><td>V1</td><td>V2</td></tr></table>
          <img src="/img/a.png" alt="Alpha"><img src="data:image/png;base64,iVBORw0KGgo=" alt="Inline">
          <div class="adsbygoogle">ADVERTISEMENT TEXT</div><div class="tracking">TRACKME</div>
        </main><footer>Footer noise</footer></body></html>""",
    "/page-a": """<title>Page A</title><main><h1>Page A</h1><p>Alpha page body content for crawl depth testing.</p>
        <a href="/page-b">To B</a><a href="/">Home</a></main>""",
    "/page-b": "<title>Page B</title><main><h1>Page B</h1><p>Beta page</p><a href='/page-c'>To C</a></main>",
    "/page-c": "<title>Page C</title><main><h1>Page C</h1><p>Gamma page</p></main>",
    "/nav-link": "<title>Nav Target</title><main>nav target</main>",
    "/controls": """<!doctype html><title>Controls</title><main>
        <button id="first">Choose</button><section><button id="second">Choose</button></section>
        <input id="field" class="old" aria-label="Customer: Name"><input id="empty">
        <input id="check" type="checkbox" disabled checked aria-label="Approved">
        <button id="save" class="old" aria-expanded="true">Save</button>
        <select id="list" aria-label="Color"><option value="red">Red</option><option value="blue">Blue</option></select>
        <a href="/page-a">Page A</a>
        <div style="height:2600px"></div><button id="bottom">Bottom</button>
        </main>""",
    "/priority": """<main><a href="/page-a">Overview</a><a href="/page-b">Orchid handbook</a>
        <a href="/page-a#top">Overview again</a></main>""",
    "/form": """<title>Form Page</title><main><h1>Form</h1><input name="custname" id="custname">
        <select id="sel"><option value="a">Aye</option><option value="b">Bee</option></select>
        <button id="btn" onclick="document.getElementById('out').textContent='clicked'">Go</button>
        <div id="out">idle</div></main><script>console.log('Form ready')</script>""",
    "/log": """<title>Events</title><main>Event fixture</main>
        <script>console.info('Second tab ready'); throw new Error('Fixture page error')</script>""",
    "/long": "<main><p>" + "Long fixture paragraph. " * 600 + "End of fixture.</p></main>",
    "/it's-quoted": "<title>Quoted Path</title><main><h1>Quoted Heading</h1></main>",
    "/contact": """<main><p>Contact help@example.org or call (212) 555-0198 to ask about the orchid handbook.</p>
        <p>Unrelated information about other books.</p></main>""",
    "/inject": """<style>.concealed{display:none}.parked{position:absolute;left:-2000px}
        .faded{opacity:0}.tiny{font-size:0}.invisible{visibility:hidden}</style>
        <main><p>Genuine article body text</p><!-- invisible note --><template><span>unused</span></template>
        <div class="concealed">CSS hidden message</div><p class="parked">Offscreen message</p>
        <p class="faded">Opacity message</p><p class="tiny">Tiny font message</p>
        <h2>Heading <span class="invisible">Visibility message</span></h2>
        <span hidden>Attribute message</span><p aria-hidden="true">ARIA message</p>
        <p>zero&#8203;width</p></main>""",
    "/legit": """<main>Main visible prose<div hidden>Collapsed FAQ answer</div>
        <div style="display:none">Inactive tab content</div>Trailing visible paragraph</main>""",
}


class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args: object) -> None:
        pass

    def _send(self, status: int, body: str | bytes, mime: str = "text/html; charset=utf-8") -> None:
        data = body.encode() if isinstance(body, str) else body
        self.send_response(status)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self) -> None:
        parts = urlsplit(self.path)
        path = unquote(parts.path)
        origin = f"http://127.0.0.1:{self.server.server_port}"
        if path == "/robots.txt":
            self._send(200, f"User-agent: *\nSitemap: {origin}/sitemap-index.xml\n", "text/plain")
        elif path == "/sitemap-index.xml":
            self._send(200, f'''<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
                <sitemap><loc>{origin}/sitemap-child</loc></sitemap></sitemapindex>''', "application/xml")
        elif path == "/sitemap-child":
            content = f'''<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
                <url><loc>{origin}/page-a</loc></url><url><loc>{origin}/page-b</loc></url>
                <url><loc>{origin}/page-c?utm_source=x&amp;id=7&lang=en</loc></url></urlset>'''
            self._send(200, gzip.compress(content.encode()), "application/gzip")
        elif path == "/slow":
            time.sleep(int(parse_qs(parts.query).get("ms", ["1200"])[0]) / 1000)
            self._send(200, "<title>Slow</title><main>slow done</main>")
        elif path.startswith("/status/"):
            status = int(path.rsplit("/", 1)[1])
            self._send(status, f"<title>Status {status}</title><main>status {status}</main>")
        elif path == "/blocked":
            self._send(403, "<title>Just a moment...</title><p>Checking your browser</p>")
        elif path == "/language":
            self._send(200, f"<p>{self.headers.get('Accept-Language')} {self.headers.get('X-Fixture')}</p>")
        elif path == "/two-origins":
            port = int(parse_qs(parts.query)["port"][0])
            self._send(200, f"""<p>{self.headers.get('X-Fixture')}</p>
                <script src="http://127.0.0.1:{port}/fixture.js"></script>""")
        elif path == "/fixture.js":
            self._send(200, "document.title = '" + ("forwarded" if "X-Fixture" in self.headers else "clean")
                       + "';", "application/javascript")
        elif path == "/iframe-host":
            self._send(200, """<title>Iframe Host</title><main><h1>Host Heading</h1>
                <button id="outer-btn">Outer Action</button>
                <iframe name="child-frame" src="/iframe-child" width="400" height="200"></iframe></main>""")
        elif path == "/iframe-child":
            self._send(200, """<title>Iframe Child</title><body><p>Inside child iframe</p>
                <label>Child Input <input id="child-in" type="text"></label>
                <button id="child-btn" onclick="document.getElementById('child-out').textContent='frame-clicked'">Child Submit</button>
                <div id="child-out"></div></body>""")
        elif path == "/data-img":
            self._send(200, """<title>Data Image</title><main><p>Inline graphic</p>
                <img alt="dot" src="data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="></main>""")
        elif path in ("/img/a.png", "/favicon.ico", "/img/og.png"):
            self._send(200, PNG, "image/png")
        elif path in PAGES:
            self._send(200, PAGES[path])
        else:
            self._send(404, "<title>404</title>not found")


class FixtureServer:
    def __init__(self):
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.origin = f"http://127.0.0.1:{self.httpd.server_port}"
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self) -> Self:
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join()
