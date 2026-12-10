#!/usr/bin/env python3
"""muse-skill-scout: find GitHub skill repos that people on X are praising for Meta's Muse.

Pipeline (no X login, no API keys required):
  1. Yahoo! Realtime Search (search.yahoo.co.jp/realtime) for posts that mention Muse
     and link to github.com, plus popular "N picks" posts whose links sit in the author's
     own replies.
  2. fxtwitter JSON API to verify each post's likes / bookmarks / date and to expand
     t.co links, quoted posts and the author's self-reply thread.
  3. GitHub REST API to check each repo: stars, last push, license, SKILL.md / skill.yaml
     files, and a quick red-flag scan of the SKILL.md text.

Output: a JSON file and a Markdown report, ranked. Read-only: it never installs anything.
Standard library only, Python 3.8+.
"""

import argparse
import datetime as dt
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

VERSION = "0.1.0"
# Cloudflare in front of fxtwitter rejects short user agents, so send a browser-like one.
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
JST = dt.timezone(dt.timedelta(hours=9))

# Posts that link to github.com directly.
LINK_QUERIES = [
    "url:github.com muse",
    "url:github.com Muse スキル",
    "url:github.com Muse skill",
]
# Popular list posts ("8 picks ↓") whose GitHub links usually sit in the author's replies.
ROOT_QUERIES = [
    "Muse github",
    "Muse スキル github",
    "Muse リポジトリ",
]
ROOT_HINT = re.compile(r"github|リポジトリ|スキル|skill|repo", re.I)
MUSE_WORD = re.compile(r"muse", re.I)

GH_RESERVED = {
    "about", "apps", "collections", "contact", "customer-stories", "enterprise", "events",
    "explore", "features", "issues", "login", "marketplace", "new", "notifications", "orgs",
    "pricing", "pulls", "search", "security", "settings", "signup", "site", "sponsors",
    "team", "topics", "trending", "users", "codespaces", "copilot", "readme", "solutions",
}
GH_URL = re.compile(r"https?://(?:www\.)?github\.com/([A-Za-z0-9-]+)/([A-Za-z0-9._-]+)(/[^\s?#]*)?", re.I)

RED_FLAGS = [
    (r"curl[^\n|]*\|\s*(?:ba|z)?sh\b", "pipes a downloaded script into a shell (curl | sh)"),
    (r"wget[^\n|]*\|\s*(?:ba|z)?sh\b", "pipes a downloaded script into a shell (wget | sh)"),
    (r"\bauth_token\b|\bct0\b", "handles X session cookies (auth_token / ct0)"),
    (r"\bcookies?\b", "mentions browser cookies"),
    (r"\bpassword\b|パスワード", "mentions passwords"),
    (r"private[_ ]key|seed phrase|mnemonic|秘密鍵", "mentions private keys or wallet seeds"),
    (r"rm\s+-rf\s+[~/$]", "deletes files with rm -rf"),
    (r"base64\s+(?:-d|--decode)", "decodes base64 payloads"),
    (r"ignore (?:all |any )?(?:previous|prior) instructions", "contains prompt-injection phrasing"),
    (r"\.ssh/|id_rsa", "touches SSH keys"),
]


def log(msg):
    print(msg, file=sys.stderr, flush=True)


class Http:
    def __init__(self, delay=0.6, github_token=None):
        self.delay = delay
        self.github_token = github_token
        self.last = {}
        self.gh_remaining = None

    def get(self, url, headers=None, want_json=True, retries=2):
        host = urllib.parse.urlparse(url).netloc
        wait = self.delay - (time.time() - self.last.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        h = {"User-Agent": UA, "Accept-Language": "ja,en;q=0.8"}
        if headers:
            h.update(headers)
        for attempt in range(retries + 1):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=25) as r:
                    self.last[host] = time.time()
                    if host == "api.github.com":
                        rem = r.headers.get("X-RateLimit-Remaining")
                        self.gh_remaining = int(rem) if rem and rem.isdigit() else self.gh_remaining
                    body = r.read().decode("utf-8", "replace")
                    return json.loads(body) if want_json else body
            except urllib.error.HTTPError as e:
                self.last[host] = time.time()
                if e.code in (404, 410, 451):
                    return None
                if e.code == 403 and host == "api.github.com":
                    raise GithubLimit("GitHub API rate limit hit. Set GITHUB_TOKEN to raise it.")
                if attempt == retries:
                    log("  ! %s -> HTTP %s" % (url[:100], e.code))
                    return None
            except (urllib.error.URLError, TimeoutError, ValueError, OSError) as e:
                if attempt == retries:
                    log("  ! %s -> %s" % (url[:100], e))
                    return None
            time.sleep(2 * (attempt + 1))
        return None

    def github(self, path):
        h = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
        if self.github_token:
            h["Authorization"] = "Bearer " + self.github_token
        return self.get("https://api.github.com" + path, headers=h)


class GithubLimit(Exception):
    pass


# ---------------------------------------------------------------- Yahoo realtime search

def yahoo_search(http, query, pages):
    """Return entries (newest first) from Yahoo! Realtime Search for one query."""
    url = "https://search.yahoo.co.jp/realtime/search?" + urllib.parse.urlencode(
        {"p": query, "md": "h", "ei": "UTF-8"})
    html = http.get(url, want_json=False)
    if not html:
        return []
    m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if not m:
        log("  ! Yahoo page layout changed; no __NEXT_DATA__ for %r" % query)
        return []
    try:
        tl = json.loads(m.group(1))["props"]["pageProps"]["pageData"]["timeline"]
    except (KeyError, ValueError):
        return []
    entries = list(tl.get("entry") or [])
    total = (tl.get("head") or {}).get("totalResultsAvailable", 0)
    for page in range(1, pages):
        if not entries or len(entries) >= total:
            break
        nxt = http.get("https://search.yahoo.co.jp/realtime/api/v1/pagination?" + urllib.parse.urlencode({
            "p": query, "md": "h", "results": 40, "start": len(entries) + 1,
            "oldestTweetId": entries[-1]["id"]}))
        more = ((nxt or {}).get("timeline") or {}).get("entry") or []
        if not more:
            break
        entries.extend(more)
    return entries


def clean_yahoo_text(s):
    return re.sub(r"\t(?:START|END)\t", "", s or "")


# ---------------------------------------------------------------- fxtwitter

_FX_CACHE = {}


def fx_status(http, post_id):
    if post_id not in _FX_CACHE:
        d = http.get("https://api.fxtwitter.com/2/status/%s" % post_id)
        _FX_CACHE[post_id] = (d or {}).get("status")
    return _FX_CACHE[post_id]


def fx_conversation(http, post_id):
    return http.get("https://api.fxtwitter.com/2/conversation/%s" % post_id) or {}


def post_urls(st):
    """Expanded URLs of a fxtwitter status, its quoted post included."""
    out = []
    for f in ((st.get("raw_text") or {}).get("facets") or []):
        if f.get("type") == "url" and f.get("replacement"):
            out.append(f["replacement"])
    out += re.findall(r"https?://github\.com/\S+", st.get("text") or "")
    q = st.get("quote")
    if isinstance(q, dict):
        out += post_urls(q)
    return out


def post_text(st):
    t = st.get("text") or ""
    q = st.get("quote")
    if isinstance(q, dict):
        t += "\n[quote @%s] %s" % ((q.get("author") or {}).get("screen_name", "?"), q.get("text") or "")
    return t


def post_record(st):
    a = st.get("author") or {}
    ts = st.get("created_timestamp") or 0
    return {
        "id": st.get("id"),
        "url": "https://x.com/%s/status/%s" % (a.get("screen_name", "i"), st.get("id")),
        "author": a.get("screen_name"),
        "author_name": a.get("name"),
        "followers": a.get("followers"),
        "created_jst": dt.datetime.fromtimestamp(ts, JST).strftime("%Y-%m-%d %H:%M") if ts else None,
        "created_ts": ts,
        "likes": st.get("likes") or 0,
        "bookmarks": st.get("bookmarks") or 0,
        "reposts": st.get("reposts") or 0,
        "views": st.get("views"),
        "lang": st.get("lang"),
        "text": post_text(st)[:1200],
    }


def thread_root(http, st, max_hops=12):
    """Walk up a self-reply chain to its first post by the same author."""
    me = (st.get("author") or {}).get("screen_name")
    cur = st
    for _ in range(max_hops):
        rt = cur.get("replying_to")
        parent_id = rt.get("status") if isinstance(rt, dict) else cur.get("replying_to_status")
        parent_author = rt.get("screen_name") if isinstance(rt, dict) else None
        if not parent_id or (parent_author and parent_author != me):
            return cur
        parent = fx_status(http, parent_id)
        if not parent or (parent.get("author") or {}).get("screen_name") != me:
            return cur
        cur = parent
    return cur


# ---------------------------------------------------------------- GitHub

def parse_repo(url):
    m = GH_URL.match(url.strip().rstrip(").,、。」』"))
    if not m:
        return None
    owner, repo, rest = m.group(1), m.group(2), (m.group(3) or "")
    if owner.lower() in GH_RESERVED:
        return None
    repo = re.sub(r"\.git$", "", repo)
    sub = ""
    mm = re.match(r"/(?:tree|blob)/[^/]+/(.+)", rest)
    if mm:
        sub = mm.group(1).rstrip("/")
        if sub.lower().endswith(("skill.md", "skill.yaml", "readme.md")):
            sub = sub.rsplit("/", 1)[0] if "/" in sub else ""
    return "%s/%s" % (owner, repo), sub


def check_repo(http, full, subpaths, cache, cache_hours):
    hit = cache.get(full)
    if hit and time.time() - hit.get("_at", 0) < cache_hours * 3600:
        return hit
    info = http.github("/repos/" + full)
    if not info:
        res = {"_at": time.time(), "exists": False}
        cache[full] = res
        return res
    branch = info.get("default_branch") or "main"
    raw_base = "https://raw.githubusercontent.com/%s/%s/" % (full, urllib.parse.quote(branch))
    if http.github_token or (http.gh_remaining or 0) >= 2:
        # One API call lists every file. Anonymous calls are capped at 60 an hour, so fall
        # back to probing once the budget runs low.
        tree = http.github("/repos/%s/git/trees/%s?recursive=1" % (full, urllib.parse.quote(branch))) or {}
        paths = [t["path"] for t in tree.get("tree") or [] if t.get("type") == "blob"]
    else:
        # Anonymous API allows 60 calls an hour, so probe likely files on raw.githubusercontent.com
        # (not rate-limited) instead of listing the tree.
        tree, paths = {"probed": True}, []
        for d in [""] + sorted(subpaths):
            for name in ("SKILL.md", "skill.yaml"):
                p = (d + "/" + name) if d else name
                if http.get(raw_base + urllib.parse.quote(p), want_json=False, retries=1) is not None:
                    paths.append(p)
    skill_md = [p for p in paths if p.rsplit("/", 1)[-1].lower() == "skill.md"]
    skill_yaml = [p for p in paths if p.rsplit("/", 1)[-1].lower() in ("skill.yaml", "skill.yml")]
    # Scan the SKILL.md files the posts pointed at first, then the shallowest ones.
    wanted = [p for p in skill_md if any(s and p.startswith(s + "/") for s in subpaths)]
    wanted += sorted([p for p in skill_md if p not in wanted], key=lambda p: (p.count("/"), p))
    flags, scanned = {}, []
    for p in wanted[:3]:
        raw = http.get(raw_base + urllib.parse.quote(p), want_json=False)
        if not raw:
            continue
        scanned.append(p)
        for pat, why in RED_FLAGS:
            if re.search(pat, raw, re.I):
                flags.setdefault(why, p)
    lic = info.get("license") or {}
    res = {
        "_at": time.time(),
        "exists": True,
        "full_name": info.get("full_name"),
        "html_url": info.get("html_url"),
        "description": info.get("description"),
        "stars": info.get("stargazers_count", 0),
        "forks": info.get("forks_count", 0),
        "open_issues": info.get("open_issues_count", 0),
        "license": lic.get("spdx_id") if lic else None,
        "archived": info.get("archived", False),
        "fork": info.get("fork", False),
        "created_at": info.get("created_at"),
        "pushed_at": info.get("pushed_at"),
        "topics": info.get("topics") or [],
        "default_branch": branch,
        "skill_md_count": len(skill_md),
        "skill_yaml_count": len(skill_yaml),
        "skill_md_paths": skill_md[:20],
        "tree_truncated": bool(tree.get("truncated")),
        "file_check": "probed root and linked folders only" if tree.get("probed") else "full tree",
        "scanned": scanned,
        "red_flags": [{"why": k, "file": v} for k, v in flags.items()],
    }
    cache[full] = res
    return res


# ---------------------------------------------------------------- pipeline

def collect(args, http, state):
    now = time.time()
    since = now - args.hours * 3600
    seen_posts = {}

    def in_window(ts):
        return ts and since <= ts <= now + 600

    # 1. search
    link_entries, root_entries = {}, {}
    for q in LINK_QUERIES:
        es = yahoo_search(http, q, args.pages)
        log("yahoo %-28r -> %d posts" % (q, len(es)))
        for e in es:
            if in_window(e.get("createdAt")):
                link_entries[e["id"]] = e
    for q in ROOT_QUERIES:
        es = yahoo_search(http, q, args.pages)
        log("yahoo %-28r -> %d posts" % (q, len(es)))
        for e in es:
            if (in_window(e.get("createdAt")) and e.get("likesCount", 0) >= args.min_likes
                    and not e.get("inReplyTo") and ROOT_HINT.search(clean_yahoo_text(e.get("displayText")))):
                root_entries[e["id"]] = e

    # 2. verify on fxtwitter -> mentions: (repo, subpath, source post, how)
    mentions = []

    def add_mentions(urls, src, how, via=None):
        for u in urls:
            pr = parse_repo(u)
            if pr:
                mentions.append({"repo": pr[0], "sub": pr[1], "post": src, "how": how, "via": via})

    def verified(st):
        rec = post_record(st)
        ok = (in_window(rec["created_ts"]) and rec["likes"] >= args.min_likes
              and rec["bookmarks"] >= args.min_bookmarks)
        return rec, ok

    # Yahoo's like counts lag a little, so pre-filter loosely and let fxtwitter decide.
    floor = int(args.min_likes * 0.7)
    top = {k: e for k, e in link_entries.items() if not e.get("inReplyTo") and e.get("likesCount", 0) >= floor}
    replies = sorted((e for e in link_entries.values() if e.get("inReplyTo")),
                     key=lambda e: -e.get("createdAt", 0))[:args.max_replies]
    link_entries = dict(top, **{e["id"]: e for e in replies})
    log("checking %d link posts and %d list posts on fxtwitter..." % (len(link_entries), len(root_entries)))
    checked_roots = set()
    for pid, e in sorted(link_entries.items(), key=lambda kv: -kv[1].get("likesCount", 0)):
        st = fx_status(http, pid)
        if not st:
            continue
        if e.get("inReplyTo"):
            root = thread_root(http, st)
            if root.get("id") in checked_roots and root.get("id") not in seen_posts:
                continue
            checked_roots.add(root.get("id"))
            if root.get("id") != st.get("id"):
                rec, ok = verified(root)
                if ok and MUSE_WORD.search(post_text(root) + post_text(st)):
                    seen_posts[rec["id"]] = rec
                    add_mentions(post_urls(st), rec, "thread", via=post_record(st)["url"])
                continue
        rec, ok = verified(st)
        if ok and MUSE_WORD.search(post_text(st)):
            seen_posts[rec["id"]] = rec
            add_mentions(post_urls(st), rec, "post")

    for pid in root_entries:
        if pid in seen_posts:
            continue
        conv = fx_conversation(http, pid)
        st = conv.get("status")
        if not st:
            continue
        rec, ok = verified(st)
        if not ok or not MUSE_WORD.search(post_text(st)):
            continue
        me = (st.get("author") or {}).get("screen_name")
        urls = post_urls(st)
        for r in (conv.get("thread") or []) + (conv.get("replies") or []):
            if (r.get("author") or {}).get("screen_name") == me:
                urls += post_urls(r)
        if any(parse_repo(u) for u in urls):
            seen_posts[rec["id"]] = rec
            add_mentions(urls, rec, "thread")
    return mentions


def engagement(p):
    """likes + 3 x bookmarks, shared out when one post recommends many repos."""
    return (p["likes"] + 3 * p["bookmarks"]) / math.sqrt(max(1, p.get("repos_in_post", 1)))


def score(item):
    best = max(engagement(p) for p in item["posts"])
    authors = len({p["author"] for p in item["posts"]})
    gh = item["github"]
    s = 2.0 * math.log10(1 + best) + 0.5 * math.log10(1 + (gh.get("stars") or 0)) + 0.7 * (authors - 1)
    if gh.get("skill_md_count") or gh.get("skill_yaml_count"):
        s += 1.5
    if gh.get("skill_yaml_count"):
        s += 1.0
    if gh.get("archived"):
        s -= 1.0
    s -= 0.5 * len(gh.get("red_flags") or [])
    return round(s, 2)


def build(args, http, state, mentions):
    per_post = {}
    for m in mentions:
        per_post.setdefault(m["post"]["id"], set()).add(m["repo"].lower())
    for m in mentions:
        m["post"]["repos_in_post"] = len(per_post[m["post"]["id"]])
    repos = {}
    for m in mentions:
        it = repos.setdefault(m["repo"], {"repo": m["repo"], "subpaths": set(), "posts": {}})
        if m["sub"]:
            it["subpaths"].add(m["sub"])
        p = dict(m["post"])
        p["how"] = m["how"]
        if m["via"]:
            p["link_in"] = m["via"]
        it["posts"].setdefault(p["id"], p)

    cache = state.setdefault("github_cache", {})
    out = []
    # Check the repos with the strongest X signal first, and cap the count per run.
    order = sorted(repos.items(), key=lambda kv: -max(engagement(p) for p in kv[1]["posts"].values()))
    if len(order) > args.max_repos:
        log("  %d repos found; checking the top %d by X engagement (--max-repos)" % (len(order), args.max_repos))
        order = order[:args.max_repos]
    log("checking %d repos on GitHub..." % len(order))
    for i, (full, it) in enumerate(order, 1):
        log("  [%d/%d] %s" % (i, len(order), full))
        try:
            gh = check_repo(http, full, it["subpaths"], cache, args.cache_hours)
        except GithubLimit as e:
            log("  ! " + str(e))
            gh = {"exists": None, "error": "rate_limited"}
        if gh.get("exists") is False:
            continue
        if gh.get("stars") is not None and gh["stars"] < args.min_stars:
            continue
        if (not args.include_tools and gh.get("exists")
                and not (gh.get("skill_md_count") or gh.get("skill_yaml_count"))):
            continue
        item = {
            "repo": gh.get("full_name") or full,
            "url": gh.get("html_url") or "https://github.com/" + full,
            "subpaths": sorted(it["subpaths"]),
            "posts": sorted(it["posts"].values(), key=lambda p: -(p["likes"] + 3 * p["bookmarks"])),
            "github": {k: v for k, v in gh.items() if not k.startswith("_")},
        }
        item["score"] = score(item)
        seen = state.setdefault("seen_repos", {})
        key = item["repo"].lower()
        item["new"] = key not in seen
        if item["new"]:
            seen[key] = dt.datetime.now(JST).strftime("%Y-%m-%d")
        out.append(item)
    out.sort(key=lambda x: -x["score"])
    return out


# ---------------------------------------------------------------- output

def fmt_n(n):
    if n is None:
        return "?"
    return "%.1fk" % (n / 1000) if n >= 1000 else str(n)


def render_md(items, meta):
    L = ["# Muse skill scout report", "",
         "Generated %s JST · window %sh · thresholds likes>=%s, bookmarks>=%s · %d repos (%d new)" % (
             meta["generated_jst"], meta["hours"], meta["min_likes"], meta["min_bookmarks"],
             len(items), sum(1 for i in items if i["new"])), "",
         "Ranking = X engagement (likes + 3 x bookmarks, shared out across the repos one post "
         "lists) + GitHub stars + number of distinct recommenders + skill files present − red "
         "flags. Nothing here has been installed. Read every SKILL.md before adding it to Muse.", ""]
    if not items:
        L.append("_No repos passed the thresholds in this window._")
    for n, it in enumerate(items, 1):
        gh = it["github"]
        tag = " 🆕" if it["new"] else ""
        L.append("## %d. [%s](%s)%s — score %s" % (n, it["repo"], it["url"], tag, it["score"]))
        if gh.get("description"):
            L.append("> " + gh["description"].replace("\n", " "))
        if gh.get("exists"):
            kind = ("Muse-native (skill.yaml)" if gh.get("skill_yaml_count") else
                    "Agent Skills (SKILL.md)" if gh.get("skill_md_count") else "no SKILL.md found")
            L.append("- GitHub: ★%s · forks %s · license %s · last push %s · %s%s" % (
                fmt_n(gh.get("stars")), fmt_n(gh.get("forks")), gh.get("license") or "none",
                (gh.get("pushed_at") or "?")[:10], kind,
                " · %d SKILL.md files" % gh["skill_md_count"] if gh.get("skill_md_count", 0) > 1 else ""))
            if gh.get("archived"):
                L.append("- ⚠️ archived repo")
        else:
            L.append("- GitHub: not checked (%s)" % gh.get("error", "unknown"))
        if it["subpaths"]:
            L.append("- Linked paths: " + ", ".join("`%s`" % s for s in it["subpaths"]))
        for f in gh.get("red_flags") or []:
            L.append("- 🚩 %s (`%s`)" % (f["why"], f["file"]))
        L.append("- On X:")
        for p in it["posts"][:5]:
            snippet = re.sub(r"\s+", " ", p["text"])[:140]
            L.append("  - [@%s](%s) %s · ♥%s · 🔖%s%s — %s" % (
                p["author"], p["url"], p["created_jst"], fmt_n(p["likes"]), fmt_n(p["bookmarks"]),
                " (link in thread)" if p["how"] == "thread" else "", snippet))
        L.append("")
    return "\n".join(L)


def load_state(path):
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return {}


def save_json(path, data):
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Find well-received Muse skill repos shared on X.")
    ap.add_argument("--hours", type=float, default=24, help="look back this many hours (default 24)")
    ap.add_argument("--min-likes", type=int, default=20, help="post must have at least this many likes")
    ap.add_argument("--min-bookmarks", type=int, default=5, help="post must have at least this many bookmarks")
    ap.add_argument("--min-stars", type=int, default=0, help="repo must have at least this many stars")
    ap.add_argument("--include-tools", action="store_true",
                    help="also report repos with no SKILL.md / skill.yaml (libraries, apps, references)")
    ap.add_argument("--pages", type=int, default=3, help="Yahoo result pages per query, 40 posts each")
    ap.add_argument("--max-repos", type=int, default=None,
                    help="check at most this many repos on GitHub (default 40 with GITHUB_TOKEN, else 28)")
    ap.add_argument("--max-replies", type=int, default=40,
                    help="at most this many reply posts with GitHub links get their thread walked")
    ap.add_argument("--new-only", action="store_true", help="report only repos not seen in earlier runs")
    ap.add_argument("--out", default="scout-out/report", help="output path prefix (writes .json and .md)")
    ap.add_argument("--state", default="scout-out/state.json", help="state file for dedupe and cache")
    ap.add_argument("--cache-hours", type=float, default=24, help="reuse GitHub lookups this long")
    ap.add_argument("--delay", type=float, default=0.6, help="seconds between requests to one host")
    ap.add_argument("--version", action="version", version=VERSION)
    args = ap.parse_args(argv)

    http = Http(delay=args.delay, github_token=os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN"))
    if args.max_repos is None:
        args.max_repos = 40 if http.github_token else 28
    state = load_state(args.state)
    mentions = collect(args, http, state)
    items = build(args, http, state, mentions)
    if args.new_only:
        items = [i for i in items if i["new"]]
    meta = {
        "generated_jst": dt.datetime.now(JST).strftime("%Y-%m-%d %H:%M"),
        "hours": args.hours, "min_likes": args.min_likes, "min_bookmarks": args.min_bookmarks,
        "min_stars": args.min_stars, "version": VERSION, "github_rate_remaining": http.gh_remaining,
    }
    save_json(args.out + ".json", {"meta": meta, "repos": items})
    with open(args.out + ".md", "w", encoding="utf-8") as f:
        f.write(render_md(items, meta))
    save_json(args.state, state)
    log("done: %d repos (%d new) -> %s.md / .json" % (len(items), sum(1 for i in items if i["new"]), args.out))
    print(json.dumps({"repos": len(items), "new": sum(1 for i in items if i["new"]),
                      "report_md": args.out + ".md", "report_json": args.out + ".json"}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
