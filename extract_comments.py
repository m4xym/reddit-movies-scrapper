"""Extract Reddit comments and replies into a JSON array of strings."""

import argparse
import json
import logging
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger(__name__)


def load_json(path: Path) -> Any:
    try:
        with path.open("r", encoding="utf-8") as file:
            return json.load(file)
    except FileNotFoundError:
        logger.error("Could not find '%s'.", path)
    except json.JSONDecodeError as error:
        logger.error("Invalid JSON in '%s': %s", path, error)
    except (OSError, UnicodeError) as error:
        logger.error("Could not read '%s': %s", path, error)
    sys.exit(1)


def extract_comments(children: list[Any]) -> list[str]:
    comments = []

    def visit(items: list[Any]) -> None:
        for item in items:
            if not isinstance(item, dict) or item.get("kind") != "t1":
                continue

            data = item.get("data", {})
            if not isinstance(data, dict):
                continue

            body = data.get("body", "")
            if isinstance(body, str) and body.strip():
                comments.append(body.strip())

            replies = data.get("replies")
            if isinstance(replies, dict):
                reply_children = replies.get("data", {}).get("children", [])
                if isinstance(reply_children, list):
                    visit(reply_children)

    visit(children)
    return comments


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Extract Reddit comments and nested replies into JSON."
    )
    parser.add_argument("--input", type=Path, default=Path("reddit_post.json"))
    parser.add_argument("--output", type=Path, default=Path("extracted_comments.json"))
    args = parser.parse_args()

    raw_data = load_json(args.input)
    try:
        children = raw_data[1]["data"]["children"]
    except (IndexError, KeyError, TypeError):
        logger.error("The input does not have the expected Reddit thread structure.")
        sys.exit(1)
    if not isinstance(children, list):
        logger.error("Expected a list of Reddit comments.")
        sys.exit(1)

    comments = extract_comments(children)
    temporary_path = None
    try:
        with NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=args.output.parent,
            delete=False,
        ) as file:
            temporary_path = Path(file.name)
            json.dump(comments, file, indent=2, ensure_ascii=False)
            file.write("\n")
        temporary_path.replace(args.output)
    except (OSError, UnicodeError) as error:
        logger.error("Could not write '%s': %s", args.output, error)
        sys.exit(1)
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)

    logger.info("Exported %d comments to '%s'.", len(comments), args.output)


if __name__ == "__main__":
    main()
