"""Read-only access to the files in data/."""
from __future__ import annotations

import json
import re
from functools import cached_property
from pathlib import Path


class PolicyData:
    def __init__(self, data_dir: Path):
        self.dir = Path(data_dir)

    def _json(self, name: str):
        return json.loads((self.dir / name).read_text(encoding="utf-8"))

    @cached_property
    def employees(self) -> dict:
        return self._json("employees.json")

    @cached_property
    def past_claims(self) -> list:
        return self._json("past_claims.json")

    @cached_property
    def fx_rates(self) -> dict:
        return {k: v for k, v in self._json("fx_rates.json").items() if not k.startswith("_")}

    @cached_property
    def articles(self) -> dict[str, dict]:
        found = {}
        for path in [self.dir / "expense_policy.md", *sorted((self.dir / "kb").glob("*.md"))]:
            body = path.read_text(encoding="utf-8")
            article = re.search(r"\*\*Article ID:\*\*\s*(EX-\d+)", body)
            if not article:
                continue
            title = re.search(r"^#\s+(.+)$", body, re.M)
            tags = re.search(r"\*\*Tags:\*\*\s*(.+)", body)
            found[article.group(1)] = {
                "id": article.group(1),
                "title": title.group(1).strip() if title else path.stem,
                "tags": tags.group(1).strip() if tags else "",
                "body": body,
            }
        return found

    def employee(self, name: str) -> dict | None:
        wanted = " ".join(str(name).split()).casefold()
        for known, record in self.employees.items():
            if known.casefold() == wanted:
                return {"name": known, **record}
        return None

    def past_claims_for(self, name: str) -> list[dict]:
        wanted = " ".join(str(name).split()).casefold()
        return [c for c in self.past_claims if c["employee"].casefold() == wanted]

    def search(self, query: str, limit: int = 4) -> list[dict]:
        words = {w for w in re.findall(r"[a-z]+", query.lower()) if len(w) > 2}
        hits = []
        for article in self.articles.values():
            score = 0
            head = f"{article['title']} {article['tags']}".lower()
            for word in words:
                stem = word.rstrip("s")
                score += 5 * (stem in head) + min(article["body"].lower().count(stem), 5)
            if score:
                lines = [ln.strip() for ln in article["body"].splitlines()
                         if any(w.rstrip("s") in ln.lower() for w in words)
                         and not ln.startswith("**")]
                hits.append((score, {"article_id": article["id"], "title": article["title"],
                                     "matching_lines": lines[:3]}))
        hits.sort(key=lambda h: (-h[0], h[1]["article_id"]))
        return [h[1] for h in hits[:limit]]
