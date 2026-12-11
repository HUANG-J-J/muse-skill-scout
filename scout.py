#!/usr/bin/env python3
"""muse-skill-scout: find GitHub skill repos that people on X are praising for Meta's Muse.

Pipeline:
  1. Find candidate X posts that mention Muse and point at GitHub. Every source that is set
     up runs and the results are merged; a source that fails is skipped:
       cookie    X's own search signed in as a burner account (twscrape), free
       xkit      muse-xkit's login-free search (search-engine indexes + Nitter), free
       x-api     official X API v2 recent search (X_BEARER_TOKEN, pay-per-use)
       xai       xAI Responses API with the x_search tool (XAI_API_KEY)
       grok-cli  Grok Build CLI's x_search (SuperGrok / X Premium sign-in)
       posts     post URLs you pass in (--post / --posts-file), free
  2. fxtwitter JSON API (free, no login) to verify each post's likes / bookmarks / date and
     to expand t.co links, quoted posts and the author's self-reply thread.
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
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

VERSION = "0.4.0"
# Cloudflare in front of fxtwitter rejects short user agents, so send a browser-like one.
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
JST = dt.timezone(dt.timedelta(hours=9))

# X API recent-search queries. The first finds posts with a GitHub link; the second finds
# popular list posts ("8 picks ↓") whose links sit in the author's own replies.
X_API_QUERIES = [
    "muse url:github.com -is:retweet",
    "muse (github OR リポジトリ OR スキル OR skill OR skills) -is:retweet -is:reply -url:github.com",
]
# Prompt for the Grok-based sources (xAI API and Grok CLI).
GROK_PROMPT = (
    "Use X search only (no web search). This is a read-only task: never post, reply, like, "
    "repost or follow. Find X posts from {since} to {until} (UTC) about Meta's personal AI "
    "agent \"Muse\" that recommend GitHub repositories, skills or tools to add to Muse, in any "
    "language (Japanese posts are common, e.g. \"Muse スキル\", \"GitHub\", \"○選\"). Include list "
    "posts whose GitHub links are in the author's own replies. Ignore the band Muse and other "
    "products named Muse. Prefer posts with many likes and bookmarks. Return up to {n} posts, "
    "one per line, each as its direct URL in the form https://x.com/<handle>/status/<id> . "
    "If nothing matches, answer exactly: NOT FOUND."
)
MUSE_WORD = re.compile(r"muse", re.I)
STATUS_URL = re.compile(r"(?:x|twitter)\.com/[A-Za-z0-9_]{1,15}/status(?:es)?/(\d{8,20})", re.I)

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

    def get(self, url, headers=None, want_json=True, retries=2, data=None, timeout=25, strict=False):
        """GET (or POST JSON when data is given). Returns None on failure unless strict."""
        host = urllib.parse.urlparse(url).netloc
        wait = self.delay - (time.time() - self.last.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        h = {"User-Agent": UA, "Accept-Language": "ja,en;q=0.8"}
        body_bytes = None
        if data is not None:
            body_bytes = json.dumps(data).encode("utf-8")
            h["Content-Type"] = "application/json"
        if headers:
            h.update(headers)
        for attempt in range(retries + 1):
            try:
                req = urllib.request.Request(url, headers=h, data=body_bytes)
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    self.last[host] = time.time()
                    if host == "api.github.com":
                        rem = r.headers.get("X-RateLimit-Remaining")
                        self.gh_remaining = int(rem) if rem and rem.isdigit() else self.gh_remaining
                    body = r.read().decode("utf-8", "replace")
                    return json.loads(body) if want_json else body
            except urllib.error.HTTPError as e:
                self.last[host] = time.time()
                if e.code == 403 and host == "api.github.com":
                    raise GithubLimit("GitHub API rate limit hit. Set GITHUB_TOKEN to raise it.")
                if strict and (e.code < 500 and e.code != 429 or attempt == retries):
                    detail = e.read().decode("utf-8", "replace")[:300]
                    raise SourceError("%s -> HTTP %s %s" % (host, e.code, detail))
                if e.code in (404, 410, 451):
                    return None
                if attempt == retries:
                    log("  ! %s -> HTTP %s" % (url[:100], e.code))
                    return None
            except (urllib.error.URLError, TimeoutError, ValueError, OSError) as e:
                if attempt == retries:
                    if strict:
                        raise SourceError("%s -> %s" % (host, e))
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


class SourceError(Exception):
    pass


# ---------------------------------------------------------------- X post sources
#
# Each source returns candidates: {"id": "<post id>", "likes": int or None}. Everything after
# this step (thresholds, threads, GitHub) is the same whichever source found the post.

def ids_from_text(text):
    out = []
    for pid in STATUS_URL.findall(text or ""):
        if pid not in out:
            out.append(pid)
    return out


def iso_utc(ts):
    return dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def source_x_api(http, args, since, until):
    """Official X API v2 recent search. Billed per post returned (about $0.005 each)."""
    token = os.environ.get("X_BEARER_TOKEN") or os.environ.get("TWITTER_BEARER_TOKEN")
    if not token:
        raise SourceError("x-api needs X_BEARER_TOKEN (console.x.com, pay-per-use credits).")
    since = max(since, time.time() - 7 * 86400 + 120)  # recent search covers 7 days
    until = min(until, time.time() - 30)
    per_query = max(10, args.max_posts // len(X_API_QUERIES))
    out, read = {}, 0
    for q in X_API_QUERIES:
        got, token_next = 0, None
        while got < per_query:
            params = {
                "query": q, "max_results": max(10, min(100, per_query - got)),
                "start_time": iso_utc(since), "end_time": iso_utc(until),
                "sort_order": "relevancy", "tweet.fields": "public_metrics,referenced_tweets",
            }
            if token_next:
                params["next_token"] = token_next
            d = http.get("https://api.x.com/2/tweets/search/recent?" + urllib.parse.urlencode(params),
                         headers={"Authorization": "Bearer " + token}, strict=True) or {}
            posts = d.get("data") or []
            got += len(posts)
            read += len(posts)
            for p in posts:
                likes = (p.get("public_metrics") or {}).get("like_count")
                out.setdefault(p["id"], {"id": p["id"], "likes": likes})
            token_next = (d.get("meta") or {}).get("next_token")
            if not posts or not token_next:
                break
        log("x-api %-60r -> %d posts" % (q[:60], got))
    log("x-api read %d posts (about $%.2f at $0.005 a post)" % (read, read * 0.005))
    return list(out.values())


def grok_prompt(since, until, n):
    fmt = "%Y-%m-%d %H:%M"
    return GROK_PROMPT.format(since=dt.datetime.fromtimestamp(since, dt.timezone.utc).strftime(fmt),
                              until=dt.datetime.fromtimestamp(until, dt.timezone.utc).strftime(fmt), n=n)


def source_xai(http, args, since, until):
    """xAI Responses API with the x_search tool. Billed per post fetched plus tokens."""
    key = os.environ.get("XAI_API_KEY")
    if not key:
        raise SourceError("xai needs XAI_API_KEY (console.x.ai).")
    day = lambda ts: dt.datetime.fromtimestamp(ts, dt.timezone.utc).strftime("%Y-%m-%d")
    body = {
        "model": args.xai_model,
        "input": [{"role": "user", "content": grok_prompt(since, until, 40)}],
        # to_date is exclusive, so add a day.
        "tools": [{"type": "x_search", "from_date": day(since), "to_date": day(until + 86400)}],
        "max_turns": 4,
    }
    d = http.get("https://api.x.ai/v1/responses", data=body, timeout=240, retries=1, strict=True,
                 headers={"Authorization": "Bearer " + key}) or {}
    usage = ((d.get("usage") or {}).get("server_side_tool_usage_details") or {})
    if usage:
        log("xai usage: %s" % json.dumps(usage))
    ids = ids_from_text(json.dumps(d, ensure_ascii=False))
    log("xai x_search -> %d posts" % len(ids))
    return [{"id": i, "likes": None} for i in ids]


def find_grok():
    for c in (shutil.which("grok"), os.path.expanduser("~/.grok/bin/grok")):
        if c and os.path.exists(c):
            return c
    return None


def source_grok_cli(http, args, since, until):
    """Grok Build CLI (1.x) x_search, signed in with a SuperGrok / X Premium account."""
    grok = find_grok()
    if not grok:
        raise SourceError("grok-cli needs the Grok Build CLI on PATH (~/.grok/bin/grok).")
    chk = subprocess.run([grok, "models"], capture_output=True, text=True, timeout=60)
    if "not authenticated" in (chk.stdout + chk.stderr).lower():
        raise SourceError("Grok CLI is signed out. Run `grok login --device-code` and sign in, "
                          "then retry.")
    cmd = [grok, "--no-subagents", "--max-turns", "6", "--reasoning-effort", "low",
           "-p", grok_prompt(since, until, 40)]
    log("grok-cli: searching X (takes 30 s to a few minutes)...")
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    text = r.stdout + "\n" + r.stderr
    if "not signed in" in text.lower():
        raise SourceError("Grok CLI session expired. Run `grok login --device-code`, then retry.")
    ids = ids_from_text(text)
    log("grok-cli x_search -> %d posts" % len(ids))
    return [{"id": i, "likes": None} for i in ids]


DEFAULT_COOKIES_FILE = "~/.config/muse-skill-scout/x_cookies.txt"


def load_x_cookies(args):
    """auth_token + ct0 of a burner X account, from env vars or the cookies file."""
    tok, ct0 = os.environ.get("X_AUTH_TOKEN"), os.environ.get("X_CT0")
    if tok and ct0:
        return "auth_token=%s; ct0=%s" % (tok.strip(), ct0.strip())
    path = os.path.expanduser(args.cookies_file or DEFAULT_COOKIES_FILE)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        raw = f.read().strip()
    if raw.startswith("{"):
        d = json.loads(raw)
        return "auth_token=%s; ct0=%s" % (d["auth_token"], d["ct0"])
    # Accepts "auth_token=..; ct0=..", "auth_token: ..", and tab-separated rows copied from DevTools.
    found = dict(re.findall(r"""(auth_token|ct0)["']?[\s=:]+["']?([A-Za-z0-9%_-]{3,})""", raw))
    if "auth_token" in found and "ct0" in found:
        return "auth_token=%s; ct0=%s" % (found["auth_token"], found["ct0"])
    raise SourceError("Cookies file %s needs both auth_token and ct0." % path)


def source_cookie(http, args, since, until):
    """X's own search, signed in as a burner account through its browser cookies (twscrape).

    Free, but automated use of a logged-in account is against X's rules and the account can
    be locked. Use a throwaway account, never your main one.
    """
    cookies = load_x_cookies(args)
    if not cookies:
        raise SourceError("cookie source needs X_AUTH_TOKEN + X_CT0, or a cookies file at %s."
                          % (args.cookies_file or DEFAULT_COOKIES_FILE))
    try:
        import asyncio
        from twscrape import API, gather
    except ImportError:
        raise SourceError("cookie source needs twscrape: python3 -m pip install --user 'twscrape>=0.21' "
                          "(Python 3.10+).")
    try:
        from twscrape import set_log_level
        set_log_level("WARNING")
    except Exception:
        pass

    stamp = dt.datetime.fromtimestamp(since, dt.timezone.utc).strftime("%Y-%m-%d_%H:%M:%S_UTC")
    floor = max(1, int(args.min_likes * 0.7))
    queries = [
        "muse url:github.com min_faves:%d since:%s -filter:retweets" % (floor, stamp),
        "muse (github OR リポジトリ OR スキル OR skill OR skills) min_faves:%d since:%s "
        "-filter:replies -filter:retweets" % (floor, stamp),
    ]
    db = os.path.join(os.path.dirname(os.path.abspath(args.state)), "x_session.db")

    async def run():
        api = API(db, raise_when_no_account=True, wait_timeout=90)
        await api.pool.add_account_cookies("scout", cookies)
        out = {}
        for q in queries:
            got = await gather(api.search(q, limit=max(20, args.max_posts // len(queries))))
            log("cookie %-60r -> %d posts" % (q[:60], len(got)))
            for t in got:
                out.setdefault(str(t.id), {"id": str(t.id), "likes": getattr(t, "likeCount", None)})
        return list(out.values())

    try:
        return asyncio.run(run())
    except SourceError:
        raise
    except Exception as e:  # twscrape raises its own types; keep the message, drop the cookies
        msg = re.sub(r"(auth_token|ct0)=[^;\s]+", r"\1=***", str(e))[:300]
        raise SourceError("X search with the burner account failed: %s: %s. If the account was "
                          "locked or logged out, sign in on x.com again and refresh the cookies."
                          % (type(e).__name__, msg))


DEFAULT_XKIT = "~/workspace/custom-skills/muse-xkit/scripts/xkit.py"
# xkit drops search operators, so plain words only.
XKIT_QUERIES = ["Muse github", "Muse スキル github", "Muse skill github"]


def find_xkit(args):
    for c in (args.xkit, os.environ.get("MUSE_XKIT"), DEFAULT_XKIT):
        if c and os.path.isfile(os.path.expanduser(c)):
            return os.path.expanduser(c)
    return None


def source_xkit(http, args, since, until):
    """muse-xkit's login-free search (search-engine indexes of x.com plus public Nitter).

    Free and account-free, but not real-time and it cannot filter by date, links or likes;
    the fxtwitter checks after this step apply those filters.
    """
    path = find_xkit(args)
    if not path:
        raise SourceError("xkit source needs muse-xkit (github.com/Jonnyhlkw/muse-xkit); "
                          "pass --xkit or set MUSE_XKIT to its scripts/xkit.py.")
    ids = []
    for q in XKIT_QUERIES:
        try:
            r = subprocess.run([sys.executable, path, "search", q, "--count", "20"],
                               capture_output=True, text=True, encoding="utf-8", errors="replace",
                               timeout=240)
        except subprocess.TimeoutExpired:
            log("xkit %-24r -> timeout" % q)
            continue
        got = ids_from_text(r.stdout)
        log("xkit %-24r -> %d posts" % (q, len(got)))
        ids += [i for i in got if i not in ids]
    return [{"id": i, "likes": None} for i in ids]


SOURCES = {"cookie": source_cookie, "xkit": source_xkit, "grok-cli": source_grok_cli,
           "x-api": source_x_api, "xai": source_xai}
FREE_SOURCES = ["cookie", "xkit", "grok-cli"]   # tried together, results merged
PAID_SOURCES = ["x-api", "xai"]                 # auto mode: only if the free ones find nothing

SETUP_HELP = (
    "No way to search X is set up. Any of these works, and several can run together:\n"
    "  cookie     throwaway X account cookies + twscrape, free\n"
    "             (X_AUTH_TOKEN + X_CT0, or ~/.config/muse-skill-scout/x_cookies.txt)\n"
    "  xkit       muse-xkit installed (login-free, search-engine indexes), free\n"
    "  grok-cli   Grok Build 1.x signed in with SuperGrok / X Premium, no extra cost\n"
    "  x-api      X_BEARER_TOKEN, official X API, about $0.005 a post read\n"
    "  xai        XAI_API_KEY, xAI x_search, about $5 per 1k posts plus tokens\n"
    "  --post     post URLs you found yourself, free")


def source_ready(name, args):
    if name == "cookie":
        try:
            return bool(load_x_cookies(args))
        except SourceError:
            return True  # a broken cookies file should surface its error, not be skipped
    if name == "xkit":
        return bool(find_xkit(args))
    if name == "grok-cli":
        return bool(find_grok())
    if name == "x-api":
        return bool(os.environ.get("X_BEARER_TOKEN") or os.environ.get("TWITTER_BEARER_TOKEN"))
    if name == "xai":
        return bool(os.environ.get("XAI_API_KEY"))
    return False


def plan_sources(args):
    """Return (primary, fallback): primary sources run and merge; fallback runs only if
    primary found nothing, stopping at the first fallback that returns posts."""
    spec = (args.source or "auto").strip().lower()
    if spec == "auto":
        return ([n for n in FREE_SOURCES if source_ready(n, args)],
                [n for n in PAID_SOURCES if source_ready(n, args)])
    if spec == "all":
        return [n for n in FREE_SOURCES + PAID_SOURCES if source_ready(n, args)], []
    names = [n.strip() for n in spec.split(",") if n.strip()]
    bad = [n for n in names if n not in SOURCES and n != "posts"]
    if bad:
        raise SourceError("Unknown source(s): %s. Use auto, all, or a comma list of: %s, posts."
                          % (", ".join(bad), ", ".join(SOURCES)))
    return [n for n in names if n != "posts"], []


def manual_posts(args):
    text = " ".join(args.post or [])
    if args.posts_file:
        with open(args.posts_file, encoding="utf-8") as f:
            text += "\n" + f.read()
    ids = ids_from_text(text) + [t for t in re.findall(r"(?<![\d/])\d{15,20}(?!\d)", text)]
    seen = []
    for i in ids:
        if i not in seen:
            seen.append(i)
    return [{"id": i, "likes": None, "manual": True} for i in seen]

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

def collect(args, http):
    now = time.time()
    since = now - args.hours * 3600

    # 1. candidates from every planned source, merged, plus any posts passed in by hand
    report, by_source = [], {}

    def run(name):
        t0 = time.time()
        try:
            got = SOURCES[name](http, args, since, now)
            report.append({"source": name, "ok": True, "posts": len(got), "secs": round(time.time() - t0)})
        except SourceError as e:
            log("  ! %s: %s" % (name, e))
            report.append({"source": name, "ok": False, "error": str(e)[:300]})
            got = []
        except Exception as e:  # one broken source must never stop the others
            msg = re.sub(r"(auth_token|ct0)=[^;\s]+", r"\1=***", str(e))[:300]
            log("  ! %s crashed: %s: %s" % (name, type(e).__name__, msg))
            report.append({"source": name, "ok": False, "error": "%s: %s" % (type(e).__name__, msg)})
            got = []
        by_source[name] = {c["id"] for c in got}
        return got

    def merge(got):
        for c in got:
            old = cands.get(c["id"])
            if old is None:
                cands[c["id"]] = dict(c)
            elif old.get("likes") is None and c.get("likes") is not None:
                old["likes"] = c["likes"]

    primary, fallback = plan_sources(args)
    manual = manual_posts(args)
    if not primary and not fallback and not manual:
        raise SourceError(SETUP_HELP)
    log("sources: %s%s" % (", ".join(primary) or "-",
                           (" (paid fallback: %s)" % ", ".join(fallback)) if fallback else ""))
    cands = {}
    for name in primary:
        merge(run(name))
    if not cands and fallback:
        if primary:
            log("free sources found nothing; trying paid fallback")
        for name in fallback:
            got = run(name)
            merge(got)
            if got:
                break
    if not cands and not manual and report and not any(r["ok"] for r in report):
        raise SourceError("Every X source failed:\n" + "\n".join(
            "  %s: %s" % (r["source"], r["error"]) for r in report))
    for c in manual:
        cands[c["id"]] = c
    if manual:
        by_source["posts"] = {c["id"] for c in manual}
        report.append({"source": "posts", "ok": True, "posts": len(manual)})

    # Sources that report likes let us skip obvious misses before calling fxtwitter.
    floor = int(args.min_likes * 0.7)
    cands = [c for c in cands.values() if c.get("likes") is None or c["likes"] >= floor]
    cands.sort(key=lambda c: -(c.get("likes") or 0))
    log("checking %d posts on fxtwitter..." % len(cands))

    # 2. verify on fxtwitter, walk up to the thread root, collect the author's own links
    mentions, checked_roots, kept = [], set(), set()
    for c in cands:
        st = fx_status(http, c["id"])
        if not st:
            continue
        rt = st.get("replying_to")
        root = thread_root(http, st) if (rt or st.get("replying_to_status")) else st
        rid = root.get("id")
        if rid in checked_roots:
            continue
        checked_roots.add(rid)
        rec = post_record(root)
        in_window = c.get("manual") or (rec["created_ts"] and since <= rec["created_ts"] <= now + 600)
        if not (in_window and rec["likes"] >= args.min_likes and rec["bookmarks"] >= args.min_bookmarks):
            continue
        if not MUSE_WORD.search(post_text(root) + post_text(st)):
            continue
        own = post_urls(root)
        urls = own + post_urls(st)
        conv = fx_conversation(http, rid)
        me = (root.get("author") or {}).get("screen_name")
        for r in (conv.get("thread") or []) + (conv.get("replies") or []):
            if (r.get("author") or {}).get("screen_name") == me:
                urls += post_urls(r)
        own_repos = {parse_repo(u) for u in own}
        for u in urls:
            pr = parse_repo(u)
            if pr:
                kept.add(c["id"])
                mentions.append({"repo": pr[0], "sub": pr[1], "post": rec,
                                 "how": "post" if pr in own_repos else "thread"})
    for r in report:
        if r["ok"]:
            r["kept"] = len(by_source.get(r["source"], set()) & kept)
    return mentions, report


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
         "Sources: " + " · ".join(
             "%s %d posts, %d kept" % (r["source"], r["posts"], r.get("kept", 0)) if r["ok"]
             else "%s ✗ (%s)" % (r["source"], r["error"].split("\n")[0][:80])
             for r in meta.get("sources") or []), "",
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
    ap.add_argument("--source", default="auto",
                    help="auto (default): every free source that is set up (cookie, xkit, grok-cli), merged; "
                         "paid x-api / xai only if those find nothing. all: every source that is set up. "
                         "Or a comma list, e.g. cookie,xkit")
    ap.add_argument("--xkit", help="xkit source: path to muse-xkit's scripts/xkit.py (or env MUSE_XKIT)")
    ap.add_argument("--cookies-file",
                    help="cookie source: file with auth_token and ct0 (default ~/.config/muse-skill-scout/x_cookies.txt)")
    ap.add_argument("--post", nargs="*", metavar="URL", help="post URLs or IDs to check as well")
    ap.add_argument("--posts-file", help="text file with post URLs or IDs to check as well")
    ap.add_argument("--max-posts", type=int, default=150,
                    help="x-api / cookie: most posts read per run, split across queries (x-api: ~$0.005 each)")
    ap.add_argument("--xai-model", default=os.environ.get("XAI_MODEL", "grok-4.7"),
                    help="xai: model for the x_search call (env XAI_MODEL)")
    ap.add_argument("--max-repos", type=int, default=None,
                    help="check at most this many repos on GitHub (default 40 with GITHUB_TOKEN, else 28)")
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
    try:
        mentions, sources = collect(args, http)
    except SourceError as e:
        log("error: %s" % e)
        print(json.dumps({"error": str(e)}))
        return 2
    state = load_state(args.state)
    items = build(args, http, state, mentions)
    if args.new_only:
        items = [i for i in items if i["new"]]
    meta = {
        "generated_jst": dt.datetime.now(JST).strftime("%Y-%m-%d %H:%M"),
        "hours": args.hours, "min_likes": args.min_likes, "min_bookmarks": args.min_bookmarks,
        "min_stars": args.min_stars, "version": VERSION, "sources": sources, "github_rate_remaining": http.gh_remaining,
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
