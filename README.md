1. .venv setup:

```bash
python -m venv .venv

source .venv/bin/activate
```

2. pull requirements

```bash
pip install -r requirements.txt
```

3. create reddit_post.json and paste post data:

```bash
touch reddit_post.json
```

---

## Usage

```bash
python extract_movies.py --comments-only   # Export comments and stop
python extract_movies.py --from-comments   # Use the saved JSON and bypass cached titles
```
