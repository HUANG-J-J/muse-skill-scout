# muse-skill-scout

A skill for Meta's **Muse** that goes onto X, finds the GitHub skill repos people are actually praising, checks them on GitHub, and hands you a ranked shortlist. It never installs anything; you decide.

**[日本語](#日本語) · [中文](#中文)**

```
X (public posts, no login)        GitHub
  Yahoo! Realtime Search  ──►  fxtwitter API  ──►  repo API + raw files  ──►  report.md / report.json
  "url:github.com muse"        likes, bookmarks,    stars, last push,           ranked, deduped,
  + "N picks ↓" list posts     t.co links, quotes,  SKILL.md / skill.yaml,      new repos marked
                               self-reply threads   red-flag scan
```

## Why

Muse skill recommendations scroll past on X all day ("save this: 8 GitHub repos that make Muse a monster"). Most are noise, some are great, and a few ask you to paste session cookies into a stranger's script. This skill keeps the ones with real engagement, shows you why people liked them, and flags anything that needs a careful read before you install it.

## What it checks

| Step | Source | Kept only if |
|---|---|---|
| Find posts | Yahoo! Realtime Search (public, no login) | mentions Muse and links to github.com, or is a popular list post whose links are in the author's replies |
| Verify posts | `api.fxtwitter.com` (no login) | posted inside the window, likes ≥ 20 and bookmarks ≥ 5 (both configurable) |
| Check repos | GitHub API + raw.githubusercontent.com | repo exists, has a `SKILL.md` or `skill.yaml` (turn off with `--include-tools`), stars ≥ `--min-stars` |
| Red flags | up to 3 `SKILL.md` files per repo | flagged, not dropped: `curl \| sh`, cookies / `auth_token`, passwords, private keys, `rm -rf`, base64 payloads, prompt-injection phrasing |

Ranking: `2·log10(1 + E) + 0.5·log10(1 + stars) + 0.7·(extra recommenders) + 1.5 if skill files (+1 more if Muse-native skill.yaml) − 1 if archived − 0.5 per red flag`, where `E = (likes + 3·bookmarks) / √(repos linked by that post)`. Bookmarks weigh 3× because "save this" is the strongest signal on these posts; the square root stops one viral "18 repos" post from lifting all 18 equally.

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
python3 scout.py --hours 168                       # last 7 days
python3 scout.py --hours 24 --new-only             # daily: only repos not seen before
python3 scout.py --hours 72 --include-tools --min-stars 50   # also libraries and apps
```

| Flag | Default | |
|---|---|---|
| `--hours` | 24 | look-back window |
| `--min-likes` / `--min-bookmarks` | 20 / 5 | engagement thresholds on the X post (the list post, for thread links) |
| `--min-stars` | 0 | GitHub star floor |
| `--include-tools` | off | also report repos with no `SKILL.md` / `skill.yaml` (three.js, FFmpeg and so on) |
| `--new-only` | off | hide repos reported in earlier runs |
| `--pages` | 3 | Yahoo result pages per query (40 posts each) |
| `--max-repos` | 28 (40 with token) | GitHub checks per run, strongest X signal first |
| `--out` / `--state` | `scout-out/report`, `scout-out/state.json` | outputs; state holds dedupe and a 24h GitHub cache |

`GITHUB_TOKEN` (optional) raises the GitHub limit from 60 to 5,000 calls an hour and lets the script list each repo's full file tree. Without it, once the anonymous budget runs low the script only probes the repo root and the linked folders for skill files. GitHub results are cached for 24 hours in the state file, so daily runs stay well inside the limit.

## Sample output

See [`examples/sample-report.md`](examples/sample-report.md), a real 72-hour run.

## Limits

- Yahoo! Realtime Search covers Japanese-language X best; English and Chinese posts show up but more thinly. That fits where Muse skill sharing is loudest right now, but you will miss some posts.
- Links that appear only inside images are missed, and so are links deeper than the first page of replies.
- Yahoo and fxtwitter are unofficial, unauthenticated routes. If either changes format, the script logs it and returns fewer results instead of guessing.
- "Mentions Muse" is a keyword match. The skill tells Muse to drop posts about the band or other products; when run standalone, skim the report.
- A red flag means "read this part", not "malicious". A cookie-based X connector will always mention cookies.

## Credits

- Idea: [@__A__Taro](https://x.com/__A__Taro/status/2130637799481278723)'s "Muse 採用窓口" prompt, which collects Muse tips from X through Yahoo! Realtime Search and fxtwitter. This repo narrows it to skill repos and adds the GitHub and safety checks.
- Muse skill layout (`SKILL.md` + `skill.yaml` under `~/workspace/custom-skills/`) follows [kgmkm/muse-grok-x-search](https://github.com/kgmkm/muse-grok-x-search).
- [FxEmbed / fxtwitter](https://github.com/FxEmbed/FxEmbed) for the public post API.

Not affiliated with Meta, X, Yahoo! JAPAN or GitHub.

## License

MIT

---

## 日本語

**Xで評判のMuse向けスキルリポジトリを自動で探すスキル**です。ログイン不要・APIキー不要。

- Yahoo!リアルタイム検索で「Museに触れていて github.com のリンクがあるポスト」と「○選↓」形式のまとめポスト（リンクは本人のリプ欄）を集めます。
- fxtwitter でいいね・ブックマーク・投稿日時を実測し、閾値（初期値：いいね20／ブックマーク5）を超えたものだけ残します。
- GitHub でスター数・最終更新・ライセンス・`SKILL.md` / `skill.yaml` の有無を確認し、`SKILL.md` に危ない記述（`curl | sh`、Cookie や `auth_token`、パスワード、秘密鍵など）がないかざっと見ます。
- 結果はランキング付きのレポートで届きます。**インストールは自動でしません。**

**導入**：このリポジトリのURLをMuseに渡して「スキルとして入れて」と頼むだけ。毎朝カードで届くスペースが欲しい場合は [`PROMPT.md`](PROMPT.md) の日本語版をMuseに貼ってください。

アイデアの元は [@__A__Taro さんの「Muse採用窓口」プロンプト](https://x.com/__A__Taro/status/2130637799481278723)です。

## 中文

**让 Muse 上 X 去找大家都在夸的 Muse 技能仓库。** 不用登录 X，不用 API key。

- 用 Yahoo!リアルタイム検索 找提到 Muse 且带 github.com 链接的帖子，以及「N 选↓」这类链接放在作者自己回复里的合集帖。
- 用 fxtwitter 实测赞数、收藏数和发帖时间，只留过阈值的帖子（默认赞 ≥20、收藏 ≥5）。
- 去 GitHub 查 star、最近更新、许可证，看有没有 `SKILL.md` / `skill.yaml`，再扫一遍 `SKILL.md` 里的危险写法（`curl | sh`、Cookie / `auth_token`、密码、私钥等）。
- 输出排好序的报告，**不会自动安装**，装不装你说了算。

**安装**：把仓库链接发给 Muse，让它装成 skill。想每天早上收到卡片墙，就把 [`PROMPT.md`](PROMPT.md) 发给 Muse。
