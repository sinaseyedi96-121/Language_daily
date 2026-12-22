"""
Shared settings for the Italian daily channel.

Two halves, connected only through this git repo:
  - generate_lessons.py  runs on the Mac. Claude Code (Sonnet, medium effort,
    your Claude subscription - no API key) writes lessons into lessons/pending/.
  - publish.py           runs on GitHub Actions. No AI at all: it posts the
    oldest pending lesson to Telegram (+ an Italian/English voice note) and collects
    the words you DM the bot.

Each half owns its own state file, so they never edit the same file:
  state/generator.json  (Mac)     vocab + review schedule, grammar position,
                                  how much of the DM inbox has been used
  state/publisher.json  (GitHub)  DM inbox, Telegram offset, last post date
"""

import json
import os
from datetime import datetime
from zoneinfo import ZoneInfo

ROOT = os.path.dirname(os.path.abspath(__file__))
PENDING_DIR = os.path.join(ROOT, "lessons", "pending")
PUBLISHED_DIR = os.path.join(ROOT, "lessons", "published")
GENERATOR_STATE = os.path.join(ROOT, "state", "generator.json")
PUBLISHER_STATE = os.path.join(ROOT, "state", "publisher.json")

# ---- schedule ---------------------------------------------------------------
TZ = ZoneInfo("Europe/Rome")
POST_HOUR = 8            # lessons go out at 08:00 Italian time (DST handled)

# ---- lesson shape -----------------------------------------------------------
LEVEL = "A1/A2"
NEW_WORDS_PER_LESSON = 4
REVIEWS_PER_LESSON = 2
EXAMPLES_PER_WORD = 2
LESSONS_AHEAD = 3        # how many lessons the Mac keeps ready in advance

# Review schedule, counted in lessons (= days when the channel runs daily).
# With 4 new words and 2 review slots a day not every word can get every
# review: a due word that isn't picked within REVIEW_WINDOW lessons moves on
# to its next stage, so the backlog never snowballs.
REVIEW_INTERVALS = [2, 7, 21, 60]
REVIEW_WINDOW = 5

# ---- voice (Microsoft Edge TTS, free, no key) -------------------------------
# Every line is spoken separately by a native voice for its language, then the
# clips are joined, so neither language is read with a foreign accent.
VOICE = "it-IT-ElsaNeural"
VOICE_EN = "en-US-JennyNeural"
PAUSE_BEFORE_ENGLISH = 0.5   # seconds between an Italian line and its translation
PAUSE_BETWEEN_LINES = 0.9    # seconds before the next Italian line


def now_local():
    return datetime.now(TZ)


def load_json(path, default):
    if not os.path.exists(path):
        return default
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def lesson_files(directory):
    """Lesson file names (0001.json, 0002.json, ...) in posting order."""
    if not os.path.isdir(directory):
        return []
    return sorted(f for f in os.listdir(directory) if f.endswith(".json"))
