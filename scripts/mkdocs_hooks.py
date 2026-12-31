"""Hooks of the documentation site (mkdocs.yml).

The pages are written to be read on GitHub too. These differences remain:

- A link to a file outside docs/, such as an example, goes to GitHub.
- A nav entry that ends in `/` stands for all the pages of that directory.
- Headings get the anchors that GitHub gives them, also in Japanese.
- A line break between two Japanese characters does not become a space.
- Pygments does not know rw; its Python highlighting is close enough.
"""

import posixpath
import re
from pathlib import Path

CJK = r"[\u3000-\u30ff\u4e00-\u9fff\uff00-\uffef]"
FENCE = re.compile(r"^(```.*?^```$)", re.M | re.S)
LINK = re.compile(r"\]\((\.\./[^)\s]*)\)")


def github_slug(text, separator):
    return re.sub(r"[^\w\- ]", "", text.strip().lower()).replace(" ", separator)


def on_config(config):
    config["mdx_configs"]["toc"]["slugify"] = github_slug
    docs = Path(config["docs_dir"])

    def expand(node):
        if isinstance(node, list):
            return [expand(n) for n in node]
        if isinstance(node, dict):
            return {title: expand(n) for title, n in node.items()}
        if node.endswith("/"):
            pages = sorted((docs / node).glob("*.md"), key=lambda p: (p.name != "README.md", p.name))
            return [str(p.relative_to(docs)) for p in pages]
        return node

    config["nav"] = expand(config["nav"])
    return config


def on_page_markdown(markdown, page, config, **_):
    here = posixpath.dirname("docs/" + page.file.src_uri)

    def link(m):
        path, _, anchor = m[1].partition("#")
        target = posixpath.normpath(posixpath.join(here, path))
        if target.startswith("docs/"):
            return m[0]
        kind = "blob" if posixpath.splitext(target)[1] or target == "Dockerfile" else "tree"
        return f"]({config['repo_url']}/{kind}/main/{target}{'#' + anchor if anchor else ''})"

    markdown = LINK.sub(link, markdown)
    # Every second part is a code block.
    parts = [part if i % 2 else re.sub(rf"(?<={CJK})\n *(?={CJK})", "", part)
             for i, part in enumerate(FENCE.split(markdown))]
    return re.sub(r"^(\s*)```rw\b", r"\1```python", "".join(parts), flags=re.M)
