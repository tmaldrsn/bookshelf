"""An updated app has to reach phones that already have it."""

import asyncio
import unittest

import httpx

from app import main


class UpdateTests(unittest.TestCase):
    def test_app_files_are_checked_for_a_newer_version_each_time(self):
        async def get(path, **headers):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=main.app), base_url="http://app") as c:
                return await c.get(path, headers=headers)
        for path in ("/", "/static/app.js", "/static/styles.css", "/sw.js", "/manifest.webmanifest"):
            first = asyncio.run(get(path))
            self.assertEqual((first.status_code, first.headers.get("cache-control")), (200, "no-cache"), path)
        again = asyncio.run(get("/static/app.js", **{"if-none-match": asyncio.run(get("/static/app.js")).headers["etag"]}))
        self.assertEqual((again.status_code, again.headers.get("cache-control")), (304, "no-cache"))


if __name__ == "__main__":
    unittest.main()
