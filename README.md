# Italian Daily 🇮🇹

A daily Italian lesson in a Telegram channel, at 08:00 Italian time:

- **4 new words** (A1/A2, around a daily theme), each with its article and plural,
  the **English** and **Farsi** meaning, a usage note, synonyms, related words,
  and 2 example sentences translated into English and Farsi
- **Ripasso**: 2 earlier words coming back on a spaced-repetition schedule
- **Grammatica**: a short A1/A2 grammar tip (30 topics, then it loops)
- A **voice note** reading each Italian word and sentence, then its English
  translation, each in a native voice (one clip per line, joined with ffmpeg)

## How it works (no API use)

| Where | What | AI? |
|---|---|---|
| **Mac**: `generate_lessons.py` | Claude Code in headless mode (**Sonnet, medium effort**) writes lessons, keeping **3 ready in advance** in `lessons/pending/`, then commits and pushes | Yes, on your **Claude subscription** login. `ANTHROPIC_API_KEY` is stripped from its environment |
| **GitHub Actions**: `publish.py` | Posts the oldest pending lesson to Telegram, makes the voice note (free Edge TTS), moves it to `lessons/published/`, and collects words you DM the bot | **None** |

The Mac job runs at 08:30, 13:30 and 20:30 and at login; a run missed while
the Mac sleeps happens on wake. Because 3 lessons are buffered, the channel
keeps posting for 3 days with the Mac closed. If the buffer runs low or empty,
the bot DMs you.

## Add your own words

DM the bot words, separated by commas or new lines: Italian, or just the
English or Farsi meaning (`frigorifero`, `receipt`, `یخچال`). The Mac teaches
them first, in the next lessons it prepares (about 3 days later, since lessons
are made ahead). `/list` shows your waiting words. Only `ALLOWED_USER_ID` can
use the bot.

## Setup on the Mac (one time)

```bash
zsh mac/install.sh
```

This clones the repo to `~/language-daily` (outside Desktop so macOS privacy
prompts don't block the background job) and installs the LaunchAgent
`local.languagedaily.generate`. Log: `~/Library/Logs/language-daily-generator.log`.

```bash
cd ~/language-daily
python3 generate_lessons.py --dry-run     # write one sample lesson and print it; changes nothing
mac/run_generator.sh                      # top up the buffer now
launchctl kickstart gui/$(id -u)/local.languagedaily.generate   # same, via launchd
```

Needs: `claude` logged in (`~/.local/bin/claude`) and git push access to this repo.

## GitHub

Workflow `.github/workflows/language-daily.yml` runs at 06:00, 07:00, 12:00 and
17:00 UTC; `publish.py` posts only once a day, from 08:00 Italian time (so
summer/winter time are handled automatically). **Run workflow** posts today's
lesson if it hasn't gone out yet; tick *force* to post the next one anyway.
Secrets: `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` (optional
`TELEGRAM_ALLOWED_USER_ID`).

## Tuning

Everything is in `config.py`: words per lesson, reviews, examples, buffer
size, post hour, voices and pauses. Themes and grammar topics are in `generate_lessons.py`.

## State files

- `state/generator.json`: written **only by the Mac** (vocab and review schedule, grammar position, used DM words)
- `state/publisher.json`: written **only by GitHub** (DM inbox, Telegram offset, last post date)
- `archive/german_progress.json`: the earlier German run (191 words), kept for reference
