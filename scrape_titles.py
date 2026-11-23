"""Search IMDb for titles in JSON and write an HTML report."""

import argparse
import asyncio
import html
import json
import logging
import random
import sys
import urllib.parse
from pathlib import Path
from typing import Any

from playwright.async_api import BrowserContext, async_playwright

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
)


def load_titles(path: Path) -> list[str]:
    try:
        with path.open("r", encoding="utf-8") as file:
            titles: Any = json.load(file)
    except FileNotFoundError:
        logger.error("Could not find '%s'. Run extract_titles.py first.", path)
        sys.exit(1)
    except json.JSONDecodeError as error:
        logger.error("Invalid JSON in '%s': %s", path, error)
        sys.exit(1)
    except (OSError, UnicodeError) as error:
        logger.error("Could not read '%s': %s", path, error)
        sys.exit(1)

    if not isinstance(titles, list) or any(
        not isinstance(title, str) for title in titles
    ):
        logger.error("Expected a JSON array of title strings in '%s'.", path)
        sys.exit(1)
    return titles


class IMDbScraper:
    def __init__(self, headless: bool, timeout_ms: int, user_agent: str):
        self.headless = headless
        self.timeout_ms = timeout_ms
        self.user_agent = user_agent

    async def scrape_one(
        self, context: BrowserContext, title: str, index: int, total: int
    ) -> dict[str, str]:
        search_url = (
            "https://www.imdb.com/find/?q="
            + urllib.parse.quote_plus(title)
        )
        await asyncio.sleep(random.uniform(2.0, 5.0))
        logger.info("IMDb [%d/%d] Searching for %s", index, total, title)

        page = await context.new_page()
        try:
            await page.goto(search_url, wait_until="domcontentloaded")
            link = page.locator("a[href^='/title/tt']").first
            try:
                await link.wait_for(state="visible", timeout=self.timeout_ms)
            except Exception:
                captcha = page.locator("text=Let's confirm you are human")
                if await captcha.is_visible():
                    logger.warning(
                        "IMDb requested CAPTCHA verification. Solve it in the browser."
                    )
                    await link.wait_for(state="visible", timeout=120000)
                else:
                    raise

            href = await link.get_attribute("href")
            if href:
                title_id = href.split("/")[2]
                return {
                    "title": title,
                    "imdb_url": f"https://www.imdb.com/title/{title_id}/",
                }
            return {"title": title, "imdb_url": "No link found in results"}
        except Exception as error:
            logger.warning("IMDb search failed for '%s': %s", title, error)
            return {"title": title, "imdb_url": "Scraping Error"}
        finally:
            await page.close()

    async def process_all(self, titles: list[str]) -> list[dict[str, str]]:
        logger.info("Searching IMDb for %d titles.", len(titles))
        async with async_playwright() as playwright:
            browser = await playwright.chromium.launch(headless=self.headless)
            try:
                context = await browser.new_context(user_agent=self.user_agent)
                await context.add_init_script(
                    "Object.defineProperty(navigator, 'webdriver', "
                    "{get: () => undefined})"
                )
                return [
                    await self.scrape_one(context, title, index, len(titles))
                    for index, title in enumerate(titles, start=1)
                ]
            finally:
                await browser.close()


def write_report(results: list[dict[str, str]], path: Path) -> None:
    with path.open("w", encoding="utf-8") as file:
        file.write(
            "<!doctype html>\n<html lang=\"en\">\n<head>\n"
            "<meta charset=\"utf-8\">\n<title>Movie search results</title>\n"
            "<style>body{font-family:sans-serif;padding:20px;line-height:1.6}</style>\n"
            "</head>\n<body>\n<h1>Movie search results</h1>\n<ul>\n"
        )
        for result in results:
            title = html.escape(result["title"])
            url = result["imdb_url"]
            if url.startswith("https://"):
                file.write(
                    f'  <li><a href="{html.escape(url, quote=True)}" '
                    f'target="_blank" rel="noopener noreferrer">{title}</a></li>\n'
                )
            else:
                file.write(f"  <li>{title} — <em>{html.escape(url)}</em></li>\n")
        file.write("</ul>\n</body>\n</html>\n")
    logger.info("Saved HTML report to '%s'.", path)


async def run(args: argparse.Namespace) -> None:
    titles = load_titles(args.input)
    scraper = IMDbScraper(args.headless, args.timeout_ms, USER_AGENT)
    results = await scraper.process_all(titles)
    try:
        write_report(results, args.output)
    except OSError as error:
        logger.error("Could not write '%s': %s", args.output, error)
        sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description="Search IMDb for extracted titles.")
    parser.add_argument("--input", type=Path, default=Path("extracted_titles.json"))
    parser.add_argument("--output", type=Path, default=Path("verified_movies.html"))
    parser.add_argument("--headless", action="store_true")
    parser.add_argument("--timeout-ms", type=int, default=15000)
    args = parser.parse_args()
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
