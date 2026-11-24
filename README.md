# Reddit Movie Title Extractor

Extracts movie titles from Reddit comments using Ollama, searches IMDb and generates an HTML report.

## Requirements

- Python 3.11+
- [uv](https://docs.astral.sh/uv/)
- [Ollama](https://ollama.com/)

## Setup

Install dependencies and the Chromium browser:

```bash
uv sync
uv run playwright install chromium
```

Download the default Ollama model:

```bash
ollama pull llama3.2:3b
```

Ensure Ollama is running and save the Reddit thread JSON as `reddit_post.json` in the project root.

## Usage

```bash
uv run extract_comments.py
uv run extract_titles.py
uv run scrape_titles.py
```

### Pipeline

| Script | Input | Output |
|---|---|---|
| `extract_comments.py` | `reddit_post.json` | `extracted_comments.json` |
| `extract_titles.py` | `extracted_comments.json` | `extracted_titles.json` |
| `scrape_titles.py` | `extracted_titles.json` | `verified_movies.html` |

### Examples

Use a different Ollama model:

```bash
uv run extract_titles.py --model qwen2.5:7b
```

Adjust extraction concurrency:

```bash
uv run extract_titles.py --concurrency 4 --retries 3
```

Run Chromium in headless mode:

```bash
uv run scrape_titles.py --headless
```

Display available arguments:

```bash
uv run extract_comments.py --help
uv run extract_titles.py --help
uv run scrape_titles.py --help
```
