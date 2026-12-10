# Space prompt: "Skill intake" (スキル採用窓口)

Paste one of these into Muse **after** installing the skill. Muse builds a Space that collects well-received skill repos from X every day as cards you can triage with one tap. Nothing is installed automatically.

Idea credit: the "Muse 採用窓口" prompt by [@__A__Taro](https://x.com/__A__Taro/status/2130637799481278723), which collects Muse tips from X. This version narrows it to GitHub skill repos and adds the GitHub and safety checks. It needs one X search source set up; see the README.

---

## 日本語

```text
スキル「muse_skill_scout」を使って、Xで評判の良いMuse向けスキルリポジトリを毎日集め、スペース「スキル採用窓口」にカードで貯める仕組みを作ってください。インストールは自動でせず、報告だけにしてください。

■ 毎日のチェック
・毎日、設定した開始時刻（初期値07:00）に scout.py を --hours 24 --new-only で実行する。Xの検索手段（X API／xAI／Grok CLI）が未設定なら、最初に選択肢と費用を見せて私に選ばせる。
・閾値は設定欄の値（いいね初期値20、ブックマーク初期値5、GitHubスター初期値0）を使う。
・レポートの各リポジトリについて、Meta のパーソナルAIエージェント「Muse」と関係ないもの（バンドのMUSE、別製品、Museと無関係のツール）は除く。
・既にカードがあるリポジトリは追加しない（カードのリポジトリ名で照合）。新しい推薦ポストが来たら、既存カードの「Xでの評価」に追記する。

■ カード（1リポジトリ1枚）
・項目：タイトル（何ができるかを1行で）／リポジトリ名とリンク／種類（Muse専用 skill.yaml あり／汎用 SKILL.md／スキルファイルなし）／GitHubスター・最終更新・ライセンス／Xでの評価（推薦ポストの著者・日時・いいね・ブックマーク・リンク）／内容（日本語以外は日本語訳）／メリット／デメリット／要注意点（🚩の内容を平易に）／報告日／カード番号（通し番号、番号でも検索可）。
・デメリットには導入した場合の具体的な欠点（有料プランやAPIキーが必要、トークン消費が大きい、既存スキルと重複する、アカウント連携が必要など）を書く。なければ「なし」。
・各カードに「未読／読了／検討」のラジオと、状態での絞り込み（全て／未読／読了／検討／採用）を付ける。絞り込み中に状態を変えてもカードは消さず、絞り込みを押し直した時だけ反映する。
・カードには編集ボタンを付け、番号と状態以外をその場で直せるようにする。

■ 採用相談
・各カードに「採用相談」ボタンを付ける。押すと、そのリポジトリの SKILL.md と skill.yaml と実行されるスクリプトを実際に読んだうえで、要約・できること・触るアカウントや権限・コスト・🚩の評価・既存の自分のスキルとの重複・決めてほしい点をまとめた相談文を作り、相談用のサイドチャットを開いて最初のメッセージとして送る。そのメッセージには「スキル採用窓口のカード○番から作成」とリポジトリのリンクを必ず含める。
・相談チャットを作ったカードには「相談チャットを開く」リンクを表示し、再相談したら新しいチャットに差し替える。
・相談で私が「入れて」と言ったときだけインストールし、カードの状態を「採用」にする。

■ 設定欄
・いいね閾値・ブックマーク閾値・スター閾値・開始時刻・「ツール系（スキルファイルなし）も含める」スイッチ（初期値オフ、オンなら --include-tools）を変更できるようにし、定期ジョブの時刻も開始時刻に合わせる。
・「いますぐ検索」ボタンで同じ条件で直近24時間をその場で検索する（該当なしでも「該当なし」と知らせる）。

■ 通知
・カードを追加した日だけ、専用のサイドチャットに「本日のスキル候補○件をスペースに追加しました」の1行とスペースへの導線だけを送る。該当がない日は何も送らない。
```

---

## English

```text
Using the muse_skill_scout skill, build me a Space called "Skill intake" that collects well-received Muse skill repos from X every day as cards. Report only; never install anything on your own.

Daily check
- Every day at the start time (default 07:00), run scout.py with --hours 24 --new-only (if no X search source is set up yet, show me the options and costs first and let me choose), using the thresholds from the settings panel (likes 20, bookmarks 5, GitHub stars 0 by default).
- Drop anything not about Meta's personal AI agent Muse (the band, other products named Muse, tools merely mentioned near the word).
- Do not add a repo that already has a card (match on repo name). If a new post recommends an existing card's repo, append it to that card's "On X" list.

Cards (one per repo)
- Fields: one-line title saying what it does / repo name and link / kind (Muse-native skill.yaml, generic SKILL.md, or no skill files) / stars, last push, license / On X (each recommending post's author, date, likes, bookmarks, link) / summary (translated into English) / pros / cons / red flags explained in plain words / date reported / card number (sequential, searchable).
- Cons are concrete costs of adopting it: paid plan or API key needed, heavy token use, overlaps a skill I already have, needs an account connection. Write "none" if there are none.
- Each card gets Unread / Read / Considering radio buttons, and the Space gets a filter (All / Unread / Read / Considering / Adopted). Changing a card's state while filtered keeps it on screen until I press the filter again.
- Each card has an edit button for everything except number and state.

Adoption chat
- Each card has an "Ask about adopting" button. It reads the repo's SKILL.md, skill.yaml and any script it runs, then drafts a message with a summary, what it can do, which accounts and permissions it touches, cost, the red flags, overlap with my current skills, and the decision I need to make. It opens a side chat and sends the draft as the first message, which always includes "Created from Skill intake card #N" and the repo link.
- Cards with a chat show an "Open chat" link, replaced by the newest chat if I ask again.
- Install only when I say so in that chat, then set the card to Adopted.

Settings
- Editable likes / bookmarks / stars thresholds, start time and an "include tools without skill files" switch (off by default; on adds --include-tools); the daily job follows the start time.
- A "Search now" button runs the same check over the last 24 hours and says "nothing found" when empty.

Notifications
- Only on days when cards were added, send one line to a dedicated side chat: "Added N skill candidates to the Space today" with a link to the Space. Send nothing on other days.
```
