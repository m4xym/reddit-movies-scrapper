# Reddit Movie Title Extractor

Extracts movie titles from Reddit comments with Ollama, then searches IMDb and writes an HTML report.

## Setup

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m playwright install chromium
```

Save the Reddit post JSON, including its comments, as `reddit_post.json` beside the scripts. Make sure Ollama is running and the model is available:

```bash
ollama pull llama3.2:3b
```

## Run

```bash
python extract_comments.py
python extract_titles.py
python scrape_titles.py
```

The scripts create `extracted_comments.json`, `extracted_titles.json`, and `verified_movies.html`, respectively.

## Options

`extract_comments.py` accepts `--input` and `--output`. 


`extract_titles.py` accepts `--comments`, `--output`, `--endpoint`, `--model`, `--concurrency`, and `--retries`.  Its default model is `llama3.2:3b`. 


`scrape_titles.py` accepts `--input`, `--output`, `--headless`, and `--timeout-ms`.

Each script provides a full option list with `--help`.
