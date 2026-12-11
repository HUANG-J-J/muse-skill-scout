# muse-skill-scout

A skill for Meta's **Muse** that goes onto X, finds the GitHub skill repos people are actually praising, checks them on GitHub, and hands you a ranked shortlist. It never installs anything; you decide.

**[日本語](#日本語) · [中文](#中文)**

```
search X (pick one)          verify (free)          GitHub (free)
  burner account cookies ──► fxtwitter API    ──►  repo API + raw files  ──►  report.md / report.json
  X API recent search        likes, bookmarks,     stars, last push,          ranked, deduped,
  xAI x_search               t.co links, quotes,   SKILL.md / skill.yaml,     new repos marked
  Grok CLI x_search          self-reply threads    red-flag scan
  post URLs you paste
```

## Why

Muse skill recommendations scroll past on X all day ("save this: 8 GitHub repos that make Muse a monster"). Most are noise, some are great, and a few ask you to paste session cookies into a stranger's script. This skill keeps the ones with real engagement, shows you why people liked them, and flags anything that needs a careful read before you install it.

## What it checks

| Step | Source | Kept only if |
|---|---|---|
| Find posts | every search source you set up, merged | mentions Muse and links to github.com, or is a popular list post whose links are in the author's replies |
| Verify posts | `api.fxtwitter.com` (no login) | posted inside the window, likes ≥ 20 and bookmarks ≥ 5 (both configurable) |
| Check repos | GitHub API + raw.githubusercontent.com | repo exists, has a `SKILL.md` or `skill.yaml` (turn off with `--include-tools`), stars ≥ `--min-stars` |
| Red flags | up to 3 `SKILL.md` files per repo | flagged, not dropped: `curl \| sh`, cookies / `auth_token`, passwords, private keys, `rm -rf`, base64 payloads, prompt-injection phrasing |

Ranking: `2·log10(1 + E) + 0.5·log10(1 + stars) + 0.7·(extra recommenders) + 1.5 if skill files (+1 more if Muse-native skill.yaml) − 1 if archived − 0.5 per red flag`, where `E = (likes + 3·bookmarks) / √(repos linked by that post)`. Bookmarks weigh 3× because "save this" is the strongest signal on these posts; the square root stops one viral "18 repos" post from lifting all 18 equally.

## How it searches X

X has no official anonymous search anymore, so set up one or more of these. **Every source you set up runs, and their results are merged and deduped**; a source that fails (expired cookies, a dead channel, a timeout) is skipped and named in the report, and the others carry on. Only the search step needs them; verifying posts and checking GitHub stay free.

| Source | Set up | Cost per daily run | Notes |
|---|---|---|---|
| `cookie` | a **throwaway** X account's `auth_token` + `ct0` cookies, and `pip install twscrape` | free | X's own search, all languages, `min_faves:` filtering. Against X's automation rules; the account can get locked. See below. |
| `xkit` | [muse-xkit](https://github.com/Jonnyhlkw/muse-xkit) installed (auto-found at `~/workspace/custom-skills/muse-xkit`, or `--xkit` / `MUSE_XKIT`) | free | No account. Searches search-engine indexes of x.com and public Nitter, so it is not real-time and ignores date / link / like filters; the fxtwitter step applies those afterwards. Several of its channels need Tor. |
| `x-api` | `X_BEARER_TOKEN` from [console.x.com](https://console.x.com) | ≤ $0.75 (≤ 150 posts × $0.005, `--max-posts`) | Official, exact counts, most complete. Prepaid pay-per-use credits. |
| `xai` | `XAI_API_KEY` from [console.x.ai](https://console.x.ai) | roughly $0.5–1.5 ($5 / 1k posts fetched + tokens) | Grok picks the posts, so recall varies run to run. Model via `--xai-model` / `XAI_MODEL`. |
| `grok-cli` | Grok Build **1.x** CLI signed in with SuperGrok / X Premium (see [muse-grok-x-search](https://github.com/kgmkm/muse-grok-x-search)) | $0 extra, uses your plan's allowance | Sessions expire; re-run `grok login --device-code`. 2.x "unified" builds can't use x_search. |
| `posts` | nothing: `--post URL ...` or `--posts-file` | free | You (or Muse's web search) find the posts; the script scores them. |

`--source auto` (default) runs every **free** source that is set up (`cookie`, `xkit`, `grok-cli`) and merges them. Paid sources (`x-api`, `xai`) are a fallback: they run only when the free ones find nothing, and stop at the first that returns posts. `--source all` runs everything that is set up, paid included; `--source cookie,xkit` runs exactly those. `--post` URLs are checked on top of any of these.

The report's header lists each source with how many posts it returned and how many of those led to a reported repo, or why it failed, for example:

```
Sources: cookie 41 posts, 9 kept · xkit 23 posts, 3 kept · grok-cli ✗ (Grok CLI is signed out. Run `grok login --device-code`…)
```

### Burner account setup (`cookie`)

1. Register a new X account just for this. **Never use your main account**: the cookies are full access to the account, and automated use can get it locked.
2. Log into x.com with it in a browser, open DevTools (F12) → Application → Cookies → `https://x.com`, and copy `auth_token` and `ct0`.
3. Give them to the script, either as env vars `X_AUTH_TOKEN` / `X_CT0`, or in `~/.config/muse-skill-scout/x_cookies.txt` (`chmod 600`):
   ```
   auth_token=...; ct0=...
   ```
4. Install [twscrape](https://github.com/vladkens/twscrape) (Python 3.10+): `python3 -m pip install --user "twscrape>=0.21"`.

Notes: a run makes two searches (a few requests), far below X's limits, but a brand-new account used from a cloud IP is still the kind X flags. If X asks the account to verify, do it in the browser and refresh the cookies. twscrape keeps the session in `x_session.db` next to the state file; treat that file like the cookies. If X changes its web API and twscrape breaks, update twscrape or switch source.

## Install in Muse

Easiest: send Muse this repo's URL and ask it to install the skill.

Manually, in a Muse environment with shell access:

```bash
mkdir -p ~/workspace/custom-skills/muse_skill_scout
cd ~/workspace/custom-skills/muse_skill_scout
for f in SKILL.md skill.yaml scout.py PROMPT.md; do
  curl -fsSLO "https://raw.githubusercontent.com/HUANG-J-J/muse-skill-scout/main/$f"
done
```

Then ask Muse: *"What Muse skills are people praising on X this week?"*

For a daily card board with read / consider / adopt buttons, paste [`PROMPT.md`](PROMPT.md) into Muse (Japanese and English versions inside).

## Run it anywhere

It's one Python file, standard library only (3.8+). It works from a laptop, a cron job or another agent too.

```bash
export X_AUTH_TOKEN=... X_CT0=...                   # burner account; any mix of sources works
python3 scout.py --hours 168                       # last 7 days
python3 scout.py --hours 24 --new-only             # daily: only repos not seen before
python3 scout.py --hours 72 --include-tools --min-stars 50   # also libraries and apps
python3 scout.py --post https://x.com/user/status/123... https://x.com/...   # free: score posts you found
```

| Flag | Default | |
|---|---|---|
| `--hours` | 24 | look-back window |
| `--min-likes` / `--min-bookmarks` | 20 / 5 | engagement thresholds on the X post (the list post, for thread links) |
| `--min-stars` | 0 | GitHub star floor |
| `--include-tools` | off | also report repos with no `SKILL.md` / `skill.yaml` (three.js, FFmpeg and so on) |
| `--new-only` | off | hide repos reported in earlier runs |
| `--source` | auto | `auto` (free sources merged, paid as fallback), `all`, or a comma list of `cookie`, `xkit`, `grok-cli`, `x-api`, `xai` |
| `--xkit` | `~/workspace/custom-skills/muse-xkit/scripts/xkit.py` | xkit source: path to `xkit.py` (or env `MUSE_XKIT`) |
| `--cookies-file` | `~/.config/muse-skill-scout/x_cookies.txt` | cookie source: burner account's `auth_token` and `ct0` |
| `--post` / `--posts-file` | | extra post URLs or IDs to check (ignore `--hours`, still need the thresholds) |
| `--max-posts` | 150 | most posts read per run (x-api spending cap; cookie volume cap) |
| `--xai-model` | `grok-4.7` | xai model (or env `XAI_MODEL`) |
| `--max-repos` | 28 (40 with token) | GitHub checks per run, strongest X signal first |
| `--out` / `--state` | `scout-out/report`, `scout-out/state.json` | outputs; state holds dedupe and a 24h GitHub cache |

`GITHUB_TOKEN` (optional) raises the GitHub limit from 60 to 5,000 calls an hour and lets the script list each repo's full file tree. Without it, once the anonymous budget runs low the script only probes the repo root and the linked folders for skill files. GitHub results are cached for 24 hours in the state file, so daily runs stay well inside the limit.

## Sample output

See [`examples/sample-report.md`](examples/sample-report.md), a real run on posts passed with `--post`.

## Limits

- Links that appear only inside images are missed, and so are links deeper than the first page of replies.
- fxtwitter is an unofficial, unauthenticated route. If it changes format, the script logs it and returns fewer results instead of guessing.
- The cookie source depends on twscrape keeping up with X's web app, and on the burner account staying unlocked. Running `xkit` alongside it keeps a free fallback when the account is locked.
- The X API and cookie sources run two keyword queries (`muse url:github.com`, and Muse + github / skill / スキル for list posts). Posts that never say "Muse" in text are out of reach.
- The `xai` and `grok-cli` sources let Grok choose which posts to return, so two runs can differ. Verification afterwards is the same.
- "Mentions Muse" is a keyword match. The skill tells Muse to drop posts about the band or other products; when run standalone, skim the report.
- A red flag means "read this part", not "malicious". A cookie-based X connector will always mention cookies.

## Credits

- Idea: [@__A__Taro](https://x.com/__A__Taro/status/2130637799481278723)'s "Muse 採用窓口" prompt, which collects Muse tips from X and verifies them with fxtwitter. This repo narrows it to skill repos, swaps the search for official / Grok routes, and adds the GitHub and safety checks.
- Muse skill layout (`SKILL.md` + `skill.yaml` under `~/workspace/custom-skills/`) follows [kgmkm/muse-grok-x-search](https://github.com/kgmkm/muse-grok-x-search).
- [FxEmbed / fxtwitter](https://github.com/FxEmbed/FxEmbed) for the public post API.

Not affiliated with Meta, X, xAI or GitHub.

## License

MIT

---

## 日本語

**Xで評判のMuse向けスキルリポジトリを自動で探すスキル**です。

- X の検索は次のどれかを使います：X API（`X_BEARER_TOKEN`、1回あたり最大約$0.75）／xAI の x_search（`XAI_API_KEY`）／Grok Build CLI（SuperGrok・X Premium なら追加費用なし）／ポストのURLを直接渡す（無料）。
- 検索手段は複数を同時に使え、結果は統合・重複排除されます。どれかが失敗しても他の手段で続行します（無料の手段を優先し、有料APIは無料の手段で何も見つからなかった時だけ使います）。
- いちばん手軽なのは**捨てアカ**の Cookie（`auth_token` と `ct0`）を使う方法で、無料です。メインアカウントは絶対に使わないでください（自動操作はXの規約違反で、凍結されることがあります）。
- 「Museに触れていて github.com のリンクがあるポスト」と「○選↓」形式のまとめポスト（リンクは本人のリプ欄）を集めます。
- fxtwitter でいいね・ブックマーク・投稿日時を実測し、閾値（初期値：いいね20／ブックマーク5）を超えたものだけ残します。
- GitHub でスター数・最終更新・ライセンス・`SKILL.md` / `skill.yaml` の有無を確認し、`SKILL.md` に危ない記述（`curl | sh`、Cookie や `auth_token`、パスワード、秘密鍵など）がないかざっと見ます。
- 結果はランキング付きのレポートで届きます。**インストールは自動でしません。**

**導入**：このリポジトリのURLをMuseに渡して「スキルとして入れて」と頼むだけ。毎朝カードで届くスペースが欲しい場合は [`PROMPT.md`](PROMPT.md) の日本語版をMuseに貼ってください。

アイデアの元は [@__A__Taro さんの「Muse採用窓口」プロンプト](https://x.com/__A__Taro/status/2130637799481278723)です。

## 中文

**让 Muse 上 X 去找大家都在夸的 Muse 技能仓库。**

- 搜 X 四选一：X 官方 API（`X_BEARER_TOKEN`，每次最多约 $0.75）、xAI 的 x_search（`XAI_API_KEY`）、Grok Build CLI（有 SuperGrok / X Premium 就不额外花钱）、直接贴帖子链接（免费）。
- 多种搜索方式可以同时开，结果合并去重；哪个挂了就跳过，其他照跑。免费的优先，付费 API 只在免费的都没搜到时才兜底。也兼容 [muse-xkit](https://github.com/Jonnyhlkw/muse-xkit)（免登录，靠搜索引擎收录）。
- 最省事的是用**小号**的 Cookie（`auth_token` 和 `ct0`）登录 X 自己的搜索，免费。千万别用大号：自动化操作违反 X 规则，号可能被锁。
- 找提到 Muse 且带 github.com 链接的帖子，以及「N 选↓」这类链接放在作者自己回复里的合集帖。
- 用 fxtwitter 实测赞数、收藏数和发帖时间，只留过阈值的帖子（默认赞 ≥20、收藏 ≥5）。
- 去 GitHub 查 star、最近更新、许可证，看有没有 `SKILL.md` / `skill.yaml`，再扫一遍 `SKILL.md` 里的危险写法（`curl | sh`、Cookie / `auth_token`、密码、私钥等）。
- 输出排好序的报告，**不会自动安装**，装不装你说了算。

**安装**：把仓库链接发给 Muse，让它装成 skill。想每天早上收到卡片墙，就把 [`PROMPT.md`](PROMPT.md) 发给 Muse。
