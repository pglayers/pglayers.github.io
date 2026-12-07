"""Static-site regression checks; Python standard library only."""

from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
import re
import unittest
from urllib.parse import urljoin, urlsplit, unquote
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
        "meta", "param", "source", "track", "wbr"}


class Element:
    def __init__(self, tag, attrs=()):
        self.tag = tag
        self.attrs = dict(attrs)
        self.children = []

    def elements(self, tag=None):
        for child in self.children:
            if isinstance(child, Element):
                if tag is None or child.tag == tag:
                    yield child
                yield from child.elements(tag)

    def text(self):
        return "".join(c.text() if isinstance(c, Element) else c for c in self.children)


class Page(HTMLParser):
    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.root = Element("document")
        self.stack = [self.root]
        self.feed(source)
        self.close()
        if len(self.stack) != 1:
            raise ValueError(f"Unclosed element: {self.stack[-1].tag}")

    def handle_starttag(self, tag, attrs):
        node = Element(tag, attrs)
        self.stack[-1].children.append(node)
        if tag not in VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag):
        if self.stack[-1].tag != tag:
            raise ValueError(f"Mismatched closing tag: {tag}, expected {self.stack[-1].tag}")
        self.stack.pop()

    def handle_data(self, data):
        self.stack[-1].children.append(data)


class SiteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pages = {p: Page(p.read_text()) for p in ROOT.rglob("*.html")}
        cls.home = cls.pages[ROOT / "index.html"].root

    def test_internal_links_and_unique_ids(self):
        for path, page in self.pages.items():
            elements = list(page.root.elements())
            ids = [e.attrs["id"] for e in elements if "id" in e.attrs]
            with self.subTest(page=path.name):
                self.assertEqual(len(ids), len(set(ids)), "Duplicate HTML IDs")
            for element in elements:
                href = element.attrs.get("href")
                if not href:
                    continue
                url = urlsplit(href)
                if url.scheme or url.netloc:
                    continue
                target = (ROOT / url.path.lstrip("/") if url.path.startswith("/")
                          else path.parent / url.path) if url.path else path
                if target.is_dir():
                    target /= "index.html"
                with self.subTest(page=path.name, href=href):
                    self.assertTrue(target.is_file(), f"Missing local target: {target}")
                    if url.fragment:
                        target_ids = {e.attrs.get("id") for e in self.pages[target].root.elements()}
                        self.assertIn(unquote(url.fragment), target_ids)

    def test_navigation_stays_in_sync(self):
        expected = None
        for path, page in self.pages.items():
            nav = next(page.root.elements("nav"))
            base = "https://pglayers.github.io/" + str(path.relative_to(ROOT)).removesuffix("index.html")
            links = [(urljoin(base, a.attrs["href"]), " ".join(a.text().split()))
                     for a in nav.elements("a")]
            if expected is None:
                expected = links
            with self.subTest(page=path.name):
                self.assertEqual(links, expected)

    def test_verified_support_counts(self):
        # Snapshot checked against the validated pglayers source configuration
        # and PG19 evaluation on 2026-12-07. Update with the homepage counts.
        rows = {r.attrs["data-pg"]: [c.text().strip() for c in r.elements("td")]
                for r in self.home.elements("tr") if "data-pg" in r.attrs}
        self.assertEqual(list(rows), ["19", "18", "17"])
        self.assertEqual(rows, {"19": ["69", "68", "27"],
                                "18": ["85", "84", "31"],
                                "17": ["85", "84", "31"]})
        text = self.home.text()
        self.assertIn("85 extensions in the catalog", text)
        self.assertIn("PostgreSQL 19 GA supported", text)
        self.assertIn("31 on PG17/18 · 27 on PG19", text)
        self.assertIn("84 on PG17/18 · 68 on PG19", text)
        self.assertIn("PG17/18 only, not PG19", text)
        self.assertIn("69 compatible layers, with 16 still waiting", text)
        self.assertNotIn("all 80+", text)
        self.assertNotIn("84 extensions in the catalog", text)
        stats = [e.text() for e in self.home.elements("div")
                 if e.attrs.get("class") == "stat-number"]
        self.assertEqual(stats, ["85", "3", "2", "0"])
        description = next(e.attrs["content"] for e in self.home.elements("meta")
                           if e.attrs.get("name") == "description")
        self.assertIn("85 pre-built PostgreSQL extensions", description)
        self.assertIn("69 layers", description)
        self.assertIn("68 extensions in Full and 27 in Azure", description)
        examples = [pre.text() for pre in self.home.elements("pre")]
        self.assertIn("# PostgreSQL 19 GA: 68 extensions, pre-configured", examples[0])
        self.assertIn("# Azure profile on PG19: 27 extensions", examples[0])

    def test_pg19_support_update_and_azure_blockers(self):
        update = next(e for e in self.home.elements() if e.attrs.get("id") == "pg19-update")
        self.assertEqual([code.text() for code in update.elements("code")],
                         ["pg_duckdb", "jsquery", "pg_failover_slots", "pgsphere",
                          "plprofiler", "tds_fdw", "pg_parquet"])
        self.assertIn("1.2.2", update.text())
        azure = next(e for e in self.home.elements() if e.attrs.get("id") == "azure-profile")
        details = next(azure.elements("details"))
        self.assertEqual([code.text() for code in details.elements("code")],
                         ["age", "documentdb", "rum", "timescaledb"])
        self.assertIn("All four lack PG19 PGDG packages", details.text())
        self.assertIn("gateway ported to PG19", details.text())

    def test_full_profile_conflict_and_duckdb_safety(self):
        full = next(e for e in self.home.elements() if e.attrs.get("id") == "full-profile")
        self.assertIn("pg_duckdb, pg_parquet", full.text())
        self.assertIn("All supported majors keep pg_duckdb", full.text())
        compatibility = next(e for e in self.home.elements()
                             if e.attrs.get("id") == "duckdb-compatibility")
        self.assertIn("duckdb.threads = 1", compatibility.text())
        self.assertIn("without this pair retain upstream parallelism", compatibility.text())

    def test_historical_pg19_post_keeps_release_counts(self):
        post = self.pages[ROOT / "blog" / "2026-11-25-postgresql-19-support.html"].root
        table = next(post.elements("table"))
        rows = [[c.text() for c in row.elements("td")] for row in table.elements("tr")
                if list(row.elements("td"))]
        self.assertEqual(rows, [["62", "62", "24"], ["84", "83", "31"], ["84", "83", "31"]])

    def test_homepage_has_no_displayed_dates(self):
        self.assertFalse(list(self.home.elements("time")))
        self.assertNotRegex(self.home.text(), r"\b20\d{2}\b")

    def test_pg19_examples_keep_isolated_paths_and_literal_gucs(self):
        examples = [pre.text() for pre in self.home.elements("pre")]
        self.assertEqual(len(examples), 2)
        dockerfile, pod = examples
        self.assertIn("FROM postgres:19", dockerfile)
        self.assertIn("pgx-pgvector:19 / /extensions/pgvector/", dockerfile)
        self.assertIn(r"/extensions/pgvector/share:\$system", dockerfile)
        self.assertIn(r"/extensions/pgvector/lib:\$libdir", dockerfile)
        self.assertIn("image: postgres:19", pod)
        self.assertIn("pgx-pgvector:19-0.8.7", pod)
        self.assertIn("pgx-postgis:19-3.7.0", pod)
        self.assertIn("/extensions/postgis/share:$system", pod)
        self.assertIn("/extensions/postgis/lib:$libdir", pod)
        self.assertNotIn("$$system", pod)
        self.assertNotIn("...", pod)

    def test_feed_and_historical_post_targets(self):
        feed = ET.parse(ROOT / "feed.xml")
        dates = [parsedate_to_datetime(i.findtext("pubDate")) for i in feed.findall("./channel/item")]
        self.assertEqual(dates, sorted(dates, reverse=True))
        self.assertGreaterEqual(parsedate_to_datetime(feed.findtext("./channel/lastBuildDate")), dates[0])
        for item in feed.findall("./channel/item"):
            path = ROOT / urlsplit(item.findtext("link")).path.lstrip("/")
            self.assertIn(path, self.pages)
            content = item.findtext("{http://purl.org/rss/1.0/modules/content/}encoded")
            self.assertTrue(content)
            Page(content)
            self.assertTrue(item.findtext("{http://purl.org/dc/elements/1.1/}creator").startswith("Ismaël Mejía"))
            self.assertTrue({"PostgreSQL", "Docker", "Containers"}.issubset(
                {category.text for category in item.findall("category")}))

    def test_all_code_blocks_are_colored(self):
        palette = {"#f59e0b", "#818cf8", "#10b981", "#3b82f6", "#8888a0", "#f87171"}
        for path, page in self.pages.items():
            for index, pre in enumerate(page.root.elements("pre"), 1):
                with self.subTest(page=path.name, block=index):
                    spans = list(pre.elements("span"))
                    self.assertTrue(spans, "Code block has no syntax coloring")
                    if path.parent.name == "blog":
                        for span in spans:
                            self.assertTrue(span.attrs.get("class", "").startswith("token-"))
                            color = re.fullmatch(r"color:\s*(#[0-9a-f]{6})", span.attrs.get("style", ""))
                            self.assertIsNotNone(color, "Blog tokens need inline colors for RSS")
                            self.assertIn(color.group(1), palette)
                    else:
                        self.assertTrue(any(span.attrs.get("class") in {"comment", "keyword", "string", "cmd"}
                                            for span in spans))

    def test_full_blog_content_and_highlighting_match_feed(self):
        def signature(element):
            if element.tag == "pre":
                return (element.tag, element.text(),
                        [(sorted(span.attrs.items()), span.text()) for span in element.elements("span")])
            children = []
            for child in element.children:
                if isinstance(child, Element):
                    children.append(signature(child))
                elif child.strip():
                    children.append(" ".join(child.split()))
            return (element.tag, sorted(element.attrs.items()), children)

        for item in ET.parse(ROOT / "feed.xml").findall("./channel/item"):
            path = ROOT / urlsplit(item.findtext("link")).path.lstrip("/")
            article = next(self.pages[path].root.elements("article"))
            body = next((e for e in article.elements("div") if e.attrs.get("id") == "post-content"), None)
            if body is None:
                body = Element("document")
                after_title = False
                for child in article.children:
                    if isinstance(child, Element) and child.tag == "h1":
                        after_title = True
                    elif after_title:
                        body.children.append(child)
            feed = Page(item.findtext("{http://purl.org/rss/1.0/modules/content/}encoded")).root
            # Ignore the article-body wrapper, which is page layout, not post content.
            body_signature = signature(body)[2]
            with self.subTest(post=path.name):
                self.assertEqual(body_signature, signature(feed)[2])

    def test_pg19_post_and_feed_have_identical_full_html(self):
        filename = "2026-11-25-postgresql-19-support.html"
        source = (ROOT / "blog" / filename).read_text()
        marker = '<div class="article-body" id="post-content">'
        self.assertIn(marker, source)
        content = source.split(marker, 1)[1].split("\n        </div>\n    </article>", 1)[0].strip()
        feed = ET.parse(ROOT / "feed.xml")
        item = next(i for i in feed.findall("./channel/item")
                    if i.findtext("link").endswith(filename))
        self.assertEqual(item.findtext("{http://purl.org/rss/1.0/modules/content/}encoded").strip(), content)
        self.assertEqual(item.findtext("title"), "PostgreSQL 19 is now supported in pglayers")
        self.assertEqual(parsedate_to_datetime(item.findtext("pubDate")).date().isoformat(), "2026-11-25")
        post = self.pages[ROOT / "blog" / filename].root
        self.assertEqual(next(post.elements("time")).attrs["datetime"], "2026-11-25")
        table = next(post.elements("table"))
        self.assertEqual([th.text() for th in table.elements("th") if th.attrs.get("scope") == "row"],
                         ["19", "18", "17"])

    def test_pg19_post_preserves_approved_draft(self):
        draft_path = ROOT / "drafts" / "2026-11-25-postgresql-19-support.md"
        if not draft_path.exists():
            self.skipTest("The local Markdown draft is not part of the published site")
        draft = draft_path.read_text()
        post = self.pages[ROOT / "blog" / "2026-11-25-postgresql-19-support.html"].root
        headings = re.findall(r"^## (.+)$", draft, re.MULTILINE)
        self.assertEqual([h.text() for h in post.elements("h2")], headings)
        blocks = re.findall(r"^```\w*\n(.*?)\n```", draft, re.MULTILINE | re.DOTALL)
        self.assertEqual([pre.text() for pre in post.elements("pre")], blocks)
        content = next(e for e in post.elements("div") if e.attrs.get("id") == "post-content")

        def plain(text):
            text = re.sub(r"\[([^]]+)\]\([^)]+\)", r"\1", text)
            return " ".join(text.replace("**", "").replace("`", "").split())

        paragraphs = []
        current = []
        in_code = False
        for line in draft.splitlines() + [""]:
            if line.startswith("```"):
                in_code = not in_code
                continue
            if in_code:
                continue
            if not line.strip():
                if current:
                    paragraphs.append(plain(" ".join(current)))
                    current = []
            elif not line.startswith(("#", "- ", "|", "*By ")):
                current.append(line)
        self.assertEqual([" ".join(p.text().split()) for p in content.elements("p")], paragraphs)
        self.assertEqual([" ".join(li.text().split()) for li in content.elements("li")],
                         [plain(line[2:]) for line in draft.splitlines() if line.startswith("- ")])


if __name__ == "__main__":
    unittest.main()
