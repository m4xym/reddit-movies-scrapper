import asyncio
import json
import logging
import random
import sys
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter

import aiohttp
from playwright.async_api import BrowserContext, async_playwright

# --- Logging Setup ---
logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)


# --- Configuration ---
@dataclass
class Config:
    INPUT_FILE: Path = Path("reddit_post.json")
    TITLES_FILE: Path = Path("extracted_titles.json")
    OUTPUT_FILE: Path = Path("verified_movies.html")
    OLLAMA_URL: str = "http://localhost:11434/api/chat"
    MODEL_NAME: str = "llama3.2:3b"
    MAX_CONCURRENT_OLLAMA: int = 2  # Reduced to 2 to prevent RTX 2050 VRAM swapping
    MAX_RETRIES: int = 3  # Added retry limit
    HEADLESS_BROWSER: bool = False
    IMDB_TIMEOUT_MS: int = 15000
    USER_AGENT: str = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
    )


# --- Core Logic Components ---
class RedditParser:
    """Handles file I/O and parsing of nested Reddit JSON data."""

    @staticmethod
    def load_json(file_path: Path) -> dict:
        try:
            with file_path.open("r", encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            logger.error(
                f"Error: Could not find '{file_path}'. Make sure the file exists."
            )
            sys.exit(1)
        except json.JSONDecodeError as e:
            logger.error(f"Error parsing JSON from '{file_path}': {e}")
            sys.exit(1)

    @classmethod
    def extract_comments(cls, children: list) -> list[str]:
        comments = []

        def _process(items: list):
            if not items or not isinstance(items, list):
                return

            for item in items:
                if not isinstance(item, dict) or item.get("kind") != "t1":
                    continue

                data = item.get("data", {})
                body = data.get("body", "").strip()
                if body:
                    comments.append(body)

                replies = data.get("replies")
                if isinstance(replies, dict) and "data" in replies:
                    _process(replies["data"].get("children", []))

        _process(children)
        return comments


class MovieExtractor:
    """Manages asynchronous communication with the local Ollama LLM."""

    def __init__(self, config: Config):
        self.config = config
        self.semaphore = asyncio.Semaphore(config.MAX_CONCURRENT_OLLAMA)

        # Simplified prompt since the API handles formatting
        self.prompt_template = (
            "Extract all movie titles mentioned in the following Reddit comment. "
            "Ignore general conversation, TV shows, actors, and books. "
            "Correct capitalization and expand acronyms. "
            "Comment:\n{comment}"
        )

        # Formal JSON Schema for Ollama's structured output
        self.json_schema = {
            "type": "object",
            "properties": {"movies": {"type": "array", "items": {"type": "string"}}},
            "required": ["movies"],
        }

    async def extract(
        self,
        session: aiohttp.ClientSession,
        comment: str,
        *,
        label: str = "comment",
    ) -> list[str]:
        payload = {
            "model": self.config.MODEL_NAME,
            "messages": [
                {
                    "role": "user",
                    "content": self.prompt_template.format(comment=comment),
                }
            ],
            "format": self.json_schema,  # Force strict JSON compliance at the API level
            "stream": False,
            "options": {
                "temperature": 0.0  # Zero temperature prevents creative hallucinations
            },
        }

        async with self.semaphore:
            for attempt in range(self.config.MAX_RETRIES):
                attempt_label = f"{label}, attempt {attempt + 1}/{self.config.MAX_RETRIES}"
                started_at = perf_counter()
                logger.info("Ollama [%s] Sending request", attempt_label)
                try:
                    async with session.post(
                        self.config.OLLAMA_URL, json=payload, timeout=120
                    ) as response:
                        response.raise_for_status()
                        data = await response.json()

                        # Ollama guarantees this structure because of our schema
                        result_text = data.get("message", {}).get(
                            "content", '{"movies": []}'
                        )
                        parsed_data = json.loads(result_text)

                        titles = parsed_data.get("movies", [])
                        logger.info(
                            "Ollama [%s] HTTP %d in %.2fs, extracted %d titles",
                            attempt_label,
                            response.status,
                            perf_counter() - started_at,
                            len(titles),
                        )
                        return titles

                except asyncio.TimeoutError:
                    logger.warning(
                        "Ollama [%s] Timed out after %.2fs",
                        attempt_label,
                        perf_counter() - started_at,
                    )
                except json.JSONDecodeError:
                    logger.warning(
                        "Ollama [%s] Returned invalid JSON after %.2fs",
                        attempt_label,
                        perf_counter() - started_at,
                    )
                except Exception as e:
                    logger.warning(
                        "Ollama [%s] Failed after %.2fs (%s): %s",
                        attempt_label,
                        perf_counter() - started_at,
                        type(e).__name__,
                        e,
                    )

                if attempt + 1 < self.config.MAX_RETRIES:
                    delay = 2**attempt
                    logger.info("Ollama [%s] Retrying in %ds", attempt_label, delay)
                    await asyncio.sleep(delay)

            logger.error("Ollama [%s] Attempts exhausted. Skipping comment.", label)
            return []

    async def process_all(self, comments: list[str]) -> list[str]:
        logger.info(
            "Ollama extraction started for %d comments (model=%s, endpoint=%s, concurrency=%d)",
            len(comments),
            self.config.MODEL_NAME,
            self.config.OLLAMA_URL,
            self.config.MAX_CONCURRENT_OLLAMA,
        )
        started_at = perf_counter()
        unique_titles = set()

        async with aiohttp.ClientSession() as session:
            tasks = [
                self.extract(session, comment, label=f"comment {index}/{len(comments)}")
                for index, comment in enumerate(comments, start=1)
            ]
            results = await asyncio.gather(*tasks)

            for titles in results:
                unique_titles.update(titles)

        logger.info(
            "Ollama extraction finished in %.2fs with %d unique titles",
            perf_counter() - started_at,
            len(unique_titles),
        )
        return list(unique_titles)


class TitlesCache:
    """Manages saving and loading extracted titles to avoid re-running Ollama."""

    @staticmethod
    def load(file_path: Path) -> list[str]:
        if not file_path.exists():
            return []

        try:
            with file_path.open("r", encoding="utf-8") as f:
                data = json.load(f)
                return data if isinstance(data, list) else []
        except (json.JSONDecodeError, OSError) as e:
            logger.warning(
                f"Failed to read cache file '{file_path}': {e}. Will re-extract."
            )
            return []

    @staticmethod
    def save(titles: list[str], file_path: Path) -> None:
        try:
            with file_path.open("w", encoding="utf-8") as f:
                json.dump(titles, f, indent=4, ensure_ascii=False)
            logger.info(f"Successfully cached {len(titles)} titles to '{file_path}'.")
        except OSError as e:
            logger.error(f"Failed to save titles to cache: {e}")


class IMDbScraper:
    """Manages the headless browser context to bypass WAFs and scrape IMDb entries."""

    def __init__(self, config: Config):
        self.config = config

    async def scrape_single(
        self, context: BrowserContext, title: str
    ) -> dict[str, str]:
        encoded_title = urllib.parse.quote_plus(title)
        search_url = f"https://www.imdb.com/find/?q={encoded_title}"

        await asyncio.sleep(random.uniform(2.0, 5.0))
        logger.info(f"Scraping IMDb for: {title}...")

        page = await context.new_page()
        try:
            await page.goto(search_url, wait_until="domcontentloaded")

            captcha_locator = page.locator("text=Let's confirm you are human")
            if await captcha_locator.is_visible():
                logger.warning(
                    f"  -> WAF BLOCKED '{title}'. Please solve the CAPTCHA in the browser window!"
                )
                link_locator = page.locator("a[href^='/title/tt']").first
                await link_locator.wait_for(state="visible", timeout=120000)
                logger.info("  -> CAPTCHA solved! Resuming automation...")
            else:
                link_locator = page.locator("a[href^='/title/tt']").first
                await link_locator.wait_for(
                    state="visible", timeout=self.config.IMDB_TIMEOUT_MS
                )

            href = await link_locator.get_attribute("href")
            if href:
                clean_id = href.split("/")[2]
                return {
                    "title": title,
                    "imdb_url": f"https://www.imdb.com/title/{clean_id}/",
                }

            return {"title": title, "imdb_url": "No link found in results"}

        except Exception:
            logger.warning(f"  -> Error scraping '{title}': Timeout or Not Found")
            return {"title": title, "imdb_url": "Scraping Error"}
        finally:
            await page.close()

    async def process_all(self, titles: list[str]) -> list[dict[str, str]]:
        logger.info(
            f"\nFound {len(titles)} unique titles. Scraping IMDb sequentially..."
        )

        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=self.config.HEADLESS_BROWSER)
            context = await browser.new_context(user_agent=self.config.USER_AGENT)

            await context.add_init_script(
                "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
            )

            results = []
            for title in titles:
                result = await self.scrape_single(context, title)
                results.append(result)

            await browser.close()
            return results


class HTMLReport:
    """Generates the final frontend UI artifact."""

    @staticmethod
    def generate(results: list[dict[str, str]], output_path: Path) -> None:
        with output_path.open("w", encoding="utf-8") as f:
            f.write("<!DOCTYPE html>\n<html lang='en'>\n<head>\n")
            f.write("<meta charset='UTF-8'>\n<title>Extracted Movies</title>\n")
            f.write(
                "<style>body { font-family: sans-serif; padding: 20px; line-height: 1.6; }</style>\n"
            )
            f.write("</head>\n<body>\n<h2>Extracted Movie Suggestions</h2>\n<ul>\n")

            for movie in results:
                title = movie.get("title", "Unknown Title")
                url = movie.get("imdb_url", "")

                if url.startswith("http"):
                    f.write(f'  <li><a href="{url}" target="_blank">{title}</a></li>\n')
                else:
                    f.write(f"  <li>{title} - <em>{url}</em></li>\n")

            f.write("</ul>\n</body>\n</html>\n")

        logger.info(f"\nDone! Results saved to '{output_path}'")


# --- Main Orchestration ---
async def main():
    config = Config()

    # 1. Attempt to load titles from the JSON cache file
    movie_titles = TitlesCache.load(config.TITLES_FILE)

    if movie_titles:
        logger.info(
            f"Loaded {len(movie_titles)} titles from '{config.TITLES_FILE}'. Skipping Reddit/Ollama extraction."
        )
    else:
        logger.info(
            f"Cache file '{config.TITLES_FILE}' is missing or empty. Proceeding with Reddit extraction..."
        )

        # 1a. Load & Parse Reddit JSON
        logger.info(f"Loading raw JSON from '{config.INPUT_FILE}'...")
        raw_json = RedditParser.load_json(config.INPUT_FILE)

        try:
            top_level_children = raw_json[1]["data"]["children"]
        except (IndexError, KeyError, TypeError):
            logger.error("Error: Invalid Reddit JSON structure received.")
            sys.exit(1)

        comments = RedditParser.extract_comments(top_level_children)
        logger.info(f"Extracted {len(comments)} comments.")

        if not comments:
            logger.info("No comments found to process.")
            return

        # 1b. Extract Titles (Ollama LLM)
        extractor = MovieExtractor(config)
        movie_titles = await extractor.process_all(comments)

        if not movie_titles:
            logger.info("No movies found during extraction.")
            return

        # 1c. Cache the extracted titles
        TitlesCache.save(movie_titles, config.TITLES_FILE)

    # 2. Scrape Links sequentially (Playwright WAF bypass)
    scraper = IMDbScraper(config)
    final_results = await scraper.process_all(movie_titles)

    # 3. Generate Output Report
    HTMLReport.generate(final_results, config.OUTPUT_FILE)


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(main())
