"""Send each extracted Reddit comment to Ollama and save unique movie titles."""

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path
from time import perf_counter
from typing import Any

import aiohttp

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)


def load_comments(path: Path) -> list[str]:
    try:
        with path.open("r", encoding="utf-8") as file:
            comments: Any = json.load(file)
    except FileNotFoundError:
        logger.error("Could not find '%s'. Run extract_comments.py first.", path)
        sys.exit(1)
    except json.JSONDecodeError as error:
        logger.error("Invalid JSON in '%s': %s", path, error)
        sys.exit(1)
    except (OSError, UnicodeError) as error:
        logger.error("Could not read '%s': %s", path, error)
        sys.exit(1)

    if not isinstance(comments, list) or any(
        not isinstance(comment, str) for comment in comments
    ):
        logger.error("Expected a JSON array of comment strings in '%s'.", path)
        sys.exit(1)
    return comments


class MovieExtractor:
    def __init__(
        self,
        endpoint: str,
        model: str,
        concurrency: int,
        retries: int,
    ):
        self.endpoint = endpoint
        self.model = model
        self.concurrency = concurrency
        self.semaphore = asyncio.Semaphore(concurrency)
        self.retries = retries
        self.prompt_template = (
            "Extract all movie titles mentioned in the following Reddit comment. "
            "Ignore general conversation, TV shows, actors, and books. "
            "Correct capitalization and expand acronyms.\nComment:\n{comment}"
        )
        self.json_schema = {
            "type": "object",
            "properties": {"movies": {"type": "array", "items": {"type": "string"}}},
            "required": ["movies"],
        }

    async def extract(
        self, session: aiohttp.ClientSession, comment: str, index: int, total: int
    ) -> list[str]:
        payload = {
            "model": self.model,
            "messages": [
                {
                    "role": "user",
                    "content": self.prompt_template.format(comment=comment),
                }
            ],
            "format": self.json_schema,
            "stream": False,
            "options": {"temperature": 0.0},
        }

        async with self.semaphore:
            for attempt in range(self.retries):
                label = f"comment {index}/{total}, attempt {attempt + 1}/{self.retries}"
                started_at = perf_counter()
                logger.info(
                    "Ollama [%s] Sending request (%d comment characters)",
                    label,
                    len(comment),
                )
                try:
                    async with session.post(
                        self.endpoint, json=payload, timeout=120
                    ) as response:
                        response.raise_for_status()
                        data = await response.json()
                        content = data.get("message", {}).get(
                            "content", '{"movies":[]}'
                        )
                        parsed = json.loads(content)
                        titles = parsed.get("movies", [])
                        if not isinstance(titles, list) or any(
                            not isinstance(title, str) for title in titles
                        ):
                            raise ValueError(
                                "Ollama response has an invalid movies field"
                            )
                        logger.info(
                            "Ollama [%s] HTTP %d in %.2fs, extracted %d titles",
                            label,
                            response.status,
                            perf_counter() - started_at,
                            len(titles),
                        )
                        return titles
                except (
                    TimeoutError,
                    aiohttp.ClientError,
                    json.JSONDecodeError,
                    ValueError,
                ) as error:
                    logger.warning(
                        "Ollama [%s] Failed after %.2fs (%s): %s",
                        label,
                        perf_counter() - started_at,
                        type(error).__name__,
                        error,
                    )
                    if attempt + 1 < self.retries:
                        delay = 2**attempt
                        logger.info("Ollama [%s] Retrying in %ds", label, delay)
                        await asyncio.sleep(delay)

        logger.error(
            "Ollama failed for comment %d after %d attempts.", index, self.retries
        )
        return []

    async def process_all(self, comments: list[str]) -> list[str]:
        logger.info(
            "Starting Ollama extraction for %d comments (model=%s, concurrency=%d)",
            len(comments),
            self.model,
            self.concurrency,
        )
        started_at = perf_counter()
        timeout = aiohttp.ClientTimeout(total=None, sock_read=120)
        async with aiohttp.ClientSession(timeout=timeout) as session:
            results = await asyncio.gather(
                *(
                    self.extract(session, comment, index, len(comments))
                    for index, comment in enumerate(comments, start=1)
                )
            )

        unique_titles = sorted(
            {title.strip() for titles in results for title in titles if title.strip()},
            key=str.casefold,
        )
        logger.info(
            "Ollama extraction finished in %.2fs with %d unique titles",
            perf_counter() - started_at,
            len(unique_titles),
        )
        return unique_titles


async def run(args: argparse.Namespace) -> None:
    comments = load_comments(args.comments)
    extractor = MovieExtractor(
        args.endpoint, args.model, args.concurrency, args.retries
    )
    titles = await extractor.process_all(comments)

    try:
        with args.output.open("w", encoding="utf-8") as file:
            json.dump(titles, file, indent=2, ensure_ascii=False)
            file.write("\n")
    except OSError as error:
        logger.error("Could not write '%s': %s", args.output, error)
        sys.exit(1)
    logger.info("Saved %d titles to '%s'.", len(titles), args.output)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Extract movie titles from comments using Ollama."
    )
    parser.add_argument(
        "--comments", type=Path, default=Path("extracted_comments.json")
    )
    parser.add_argument("--output", type=Path, default=Path("extracted_titles.json"))
    parser.add_argument("--endpoint", default="http://localhost:11434/api/chat")
    parser.add_argument("--model", default="llama3.2:3b")
    parser.add_argument("--concurrency", type=int, default=2)
    parser.add_argument("--retries", type=int, default=3)
    args = parser.parse_args()
    if args.concurrency < 1 or args.retries < 1:
        parser.error("--concurrency and --retries must be at least 1")

    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
