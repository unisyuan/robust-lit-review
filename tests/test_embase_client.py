"""Offline tests using synthetic XML (no Elsevier content or credentials)."""

import unittest

import httpx

from litreview.clients.embase import EmbaseClient, EmbaseError
from litreview.config import Config
from litreview.models import DatabaseSource


def page(n):
    record = """<item><bibrecord><item-info><itemidlist><ce:doi>10.0000/synthetic</ce:doi>
    <itemid idtype="MEDL">123</itemid></itemidlist></item-info><head>
    <citation-title><titletext>Synthetic trial</titletext></citation-title>
    <author-group><author seq="2"><ce:surname>Second</ce:surname></author>
    <author seq="1"><ce:surname>First</ce:surname><ce:given-name>A</ce:given-name></author></author-group>
    <abstracts><abstract xml:lang="en"><ce:para>Test abstract.</ce:para></abstract></abstracts>
    <source><sourcetitle>Test journal</sourcetitle><issn>0000-0000</issn>
    <publicationyear first="2024"/><volisspag><voliss volume="1" issue="2"/></volisspag>
    </source></head></bibrecord></item>"""
    return '<bibdataset xmlns:ce="urn:synthetic">' + record * n + '</bibdataset>'


class EmbaseTests(unittest.IsolatedAsyncioTestCase):
    async def test_native_pagination_and_mapping(self):
        calls = []
        def handler(request):
            self.assertEqual(request.url.path, "/content/embase/article")
            self.assertEqual(request.headers["X-ELS-APIKey"], "fake-key")
            self.assertEqual(request.headers["X-ELS-Insttoken"], "fake-token")
            self.assertEqual(request.headers["Accept"], "application/daas-xml")
            self.assertNotIn("fake-key", str(request.url))
            self.assertIn("[2020-2024]/py", request.url.params["query"])
            self.assertIn("'diabetes'", request.url.params["query"])
            start, count = int(request.url.params["start"]), int(request.url.params["count"])
            calls.append((start, count))
            return httpx.Response(200, text=page(count))
        async with EmbaseClient("fake-key", "fake-token", transport=httpx.MockTransport(handler)) as client:
            articles = await client.search_and_enrich('"diabetes"', 201, 2020, 2024)
        self.assertEqual(calls, [(1, 200), (201, 1)])
        self.assertEqual(len(articles), 201)
        a = articles[0]
        self.assertEqual(a.source_db, DatabaseSource.EMBASE)
        self.assertEqual(a.authors, ["First, A", "Second"])
        self.assertEqual(a.pmid, "123")
        self.assertEqual(a.year, 2024)
        self.assertEqual(a.abstract, "Test abstract.")

    async def test_entitlement_error_is_sanitized(self):
        def handler(request):
            return httpx.Response(403, text="fake-key confidential response")
        async with EmbaseClient("fake-key", transport=httpx.MockTransport(handler)) as client:
            with self.assertRaisesRegex(EmbaseError, "HTTP 403") as err:
                await client.probe()
        self.assertNotIn("fake-key", str(err.exception))

    async def test_invalid_schema_fails(self):
        async with EmbaseClient("fake-key", transport=httpx.MockTransport(
            lambda r: httpx.Response(200, text="<unexpected/>")
        )) as client:
            with self.assertRaisesRegex(EmbaseError, "bibdataset"):
                await client.probe()

    async def test_empty_results(self):
        async with EmbaseClient("fake-key", transport=httpx.MockTransport(
            lambda r: httpx.Response(200, text=page(0))
        )) as client:
            self.assertEqual(await client.search("diabetes"), [])

    def test_pipeline_not_implicitly_enabled(self):
        from unittest.mock import patch
        with patch.dict("os.environ", {"EMBASE_ENABLE_PIPELINE": "false"}):
            config = Config(embase_api_key="fake-key")
        self.assertFalse(config.embase_enable_pipeline)
        self.assertNotIn("fake-key", repr(config))
