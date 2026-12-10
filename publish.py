#!/usr/bin/env python3
"""
publish.py - runs on GitHub Actions. No AI and no Anthropic API.

Each run:
  1. Reads the words you DM'd the bot (only from ALLOWED_USER_ID) into the
     inbox in state/publisher.json, where the Mac generator picks them up.
  2. From 08:00 Italian time, if today's lesson isn't out yet, posts the
     oldest lesson in lessons/pending/ to the channel, plus an Italian voice
     note, and moves the file to lessons/published/.
The workflow then commits lessons/ and state/ back to the repo.

    python publish.py              # normal scheduled run
    python publish.py --force      # post the next lesson now, even if one went out today
    python publish.py --preview    # print the next lesson's messages, send nothing
"""

import argparse
import asyncio
import html
import os
import re
import subprocess
import tempfile
import time

import config as C

try:
    from dotenv import load_dotenv   # local runs only; Actions uses Secrets
    load_dotenv()
except ImportError:
    pass

TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")
# The only Telegram account the bot accepts words/commands from. An unset
# GitHub secret arrives as "", hence `or`.
ALLOWED_USER_ID = int(os.environ.get("TELEGRAM_ALLOWED_USER_ID") or "142201469")

TELEGRAM_API = "https://api.telegram.org/bot{token}/{method}"
SAFE_CHUNK = 3800            # Telegram's hard limit is 4096 characters
MAX_WORD_LEN = 60            # longer DM lines are ignored, not queued

WEEKDAYS = ["lunedì", "martedì", "mercoledì", "giovedì", "venerdì", "sabato", "domenica"]
MONTHS = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio",
          "agosto", "settembre", "ottobre", "novembre", "dicembre"]


# --------------------------------------------------------------------------- #
#  FORMATTING  (Telegram HTML)
# --------------------------------------------------------------------------- #
def esc(text):
    return html.escape(str(text or ""), quote=False)


def headword(w):
    word = (w.get("word") or "").strip()
    art = (w.get("article") or "").strip()
    if not art:
        return word
    return f"{art}{word}" if art.endswith(("'", "’")) else f"{art} {word}"


def example_lines(ex):
    return [f"▪️ {esc(ex.get('it'))}",
            f"   🇬🇧 {esc(ex.get('en'))}",
            f"   🇮🇷 {esc(ex.get('fa'))}"]


def word_block(i, w):
    head = f"<b>{i}. {esc(headword(w))}</b>"
    if w.get("plural"):
        head += f"  <i>(pl. {esc(w['plural'])})</i>"
    if w.get("level"):
        head += f"  [{esc(w['level'])}]"
    lines = [head, f"🇬🇧 {esc(w.get('english'))}", f"🇮🇷 {esc(w.get('farsi'))}"]
    if w.get("usage"):
        lines.append(f"💡 <i>{esc(w['usage'])}</i>")
    synonyms = [s.strip() for s in w.get("synonyms") or [] if s and s.strip()]
    if synonyms:
        lines.append(f"🔗 <i>{esc(', '.join(synonyms))}</i>")
    family = [f"{esc(f['word'])} ({esc(f['english'])})" if f.get("english") else esc(f["word"])
              for f in w.get("family") or [] if (f.get("word") or "").strip()]
    if family:
        lines.append(f"🌳 <i>{', '.join(family)}</i>")
    lines.append("")
    for ex in w.get("examples") or []:
        lines += example_lines(ex)
    return "\n".join(lines)


def review_block(i, r):
    lines = [f"<b>{i}. {esc(headword(r))}</b>",
             f"🇬🇧 {esc(r.get('english'))}",
             f"🇮🇷 {esc(r.get('farsi'))}"]
    if r.get("example"):
        lines += example_lines(r["example"])
    return "\n".join(lines)


def grammar_block(tip):
    lines = ["📐 <b>Grammatica</b>"]
    if tip.get("topic"):
        lines.append(f"<i>{esc(tip['topic'])}</i>")
    lines += ["", esc(tip.get("explanation")), ""]
    for ex in tip.get("examples") or []:
        lines += example_lines(ex)
    return "\n".join(lines)


def italian_date(d):
    return f"{WEEKDAYS[d.weekday()].capitalize()} {d.day} {MONTHS[d.month - 1]}"


def build_messages(lesson, day=None):
    day = day or C.now_local().date()
    header = (f"📚 <b>Parole del giorno</b> 🇮🇹\n"
              f"<i>{italian_date(day)} · Lezione {lesson.get('lesson', '')}</i>")
    theme = (lesson.get("theme") or {}).get("it")
    if theme:
        header += f"\n🎯 Tema: <b>{esc(theme)}</b>"

    sections = [header, "🆕 <b>Parole nuove</b>"]
    sections += [word_block(i, w) for i, w in enumerate(lesson.get("new_words") or [], 1)]
    reviews = lesson.get("review_words") or []
    if reviews:
        sections.append("🔁 <b>Ripasso</b>")
        sections += [review_block(i, r) for i, r in enumerate(reviews, 1)]
    if lesson.get("grammar_tip"):
        sections.append(grammar_block(lesson["grammar_tip"]))

    messages, current = [], ""
    for section in sections:
        candidate = f"{current}\n\n{section}" if current else section
        if len(candidate) > SAFE_CHUNK and current:
            messages.append(current)
            current = section
        else:
            current = candidate
    if current:
        messages.append(current)
    return messages


def voice_script(lesson):
    """Italian only: headwords + example sentences. English/Farsi never spoken."""
    lines = []
    for w in lesson.get("new_words") or []:
        lines.append(f"{headword(w)}.")
        lines += [ex["it"] for ex in w.get("examples") or [] if ex.get("it")]
    reviews = lesson.get("review_words") or []
    if reviews:
        lines.append("Ripasso.")
        for r in reviews:
            lines.append(f"{headword(r)}.")
            if (r.get("example") or {}).get("it"):
                lines.append(r["example"]["it"])
    lines += [ex["it"] for ex in (lesson.get("grammar_tip") or {}).get("examples") or [] if ex.get("it")]
    return "\n".join(lines)


# --------------------------------------------------------------------------- #
#  VOICE  (Microsoft Edge TTS -> ogg/opus voice note)
# --------------------------------------------------------------------------- #
def synthesize_voice(text):
    import edge_tts
    with tempfile.TemporaryDirectory() as tmp:
        mp3, ogg = os.path.join(tmp, "v.mp3"), os.path.join(tmp, "v.ogg")
        asyncio.run(edge_tts.Communicate(text, voice=C.VOICE).save(mp3))
        subprocess.run(["ffmpeg", "-y", "-i", mp3, "-c:a", "libopus", "-b:a", "48k",
                        "-ar", "48000", "-ac", "1", ogg], check=True, capture_output=True)
        with open(ogg, "rb") as f:
            return f.read()


# --------------------------------------------------------------------------- #
#  TELEGRAM
# --------------------------------------------------------------------------- #
def tg(method, **kwargs):
    import requests
    resp = requests.post(TELEGRAM_API.format(token=TELEGRAM_BOT_TOKEN, method=method),
                         timeout=60, **kwargs)
    resp.raise_for_status()
    return resp.json()


def send_text(text, chat_id=None):
    return tg("sendMessage", json={"chat_id": chat_id or TELEGRAM_CHAT_ID, "text": text,
                                   "parse_mode": "HTML", "disable_web_page_preview": True})


def dm_owner(text):
    try:
        send_text(text, chat_id=ALLOWED_USER_ID)
    except Exception as e:   # a DM must never break the daily post
        print(f"Could not DM owner: {e}")


# --------------------------------------------------------------------------- #
#  DM INBOX  (your words -> state/publisher.json -> Mac generator)
# --------------------------------------------------------------------------- #
HELP_TEXT = (
    "🗣️ <b>Add words to learn</b>\n"
    "Send them here, separated by commas or new lines. Italian, or just the "
    "English or Farsi meaning:\n"
    "<code>frigorifero, lavatrice</code>\n"
    "<code>receipt</code>\n"
    "<code>یخچال</code>\n\n"
    f"They're taught first in the next lessons the Mac prepares (lessons are "
    f"ready about {C.LESSONS_AHEAD} days ahead).\n\n"
    "/list - your waiting words · /help - this message"
)


def parse_words(text):
    words, skipped = [], []
    for line in text.splitlines():
        line = re.sub(r"^\s*(add|it|ita|italian)\s*[:\-]\s*", "", line.strip(), flags=re.I)
        for chunk in re.split(r"[,;،]", line):
            w = chunk.strip().strip("•-–—*").strip()
            if not w:
                continue
            (words if len(w) <= MAX_WORD_LEN else skipped).append(w)
    return words, skipped


def waiting_words(state):
    consumed = C.load_json(C.GENERATOR_STATE, {}).get("inbox_consumed", 0)
    return [i for i in state["inbox"] if i["id"] > consumed]


def ingest(state):
    import requests
    try:
        params = {"timeout": 0, "allowed_updates": '["message"]'}
        if state["telegram_offset"]:
            params["offset"] = state["telegram_offset"] + 1
        resp = requests.get(TELEGRAM_API.format(token=TELEGRAM_BOT_TOKEN, method="getUpdates"),
                            params=params, timeout=30)
        resp.raise_for_status()
        updates = resp.json().get("result", [])
    except Exception as e:
        print(f"DM check skipped: {e}")
        return

    # drop inbox entries the Mac has already taught
    consumed = C.load_json(C.GENERATOR_STATE, {}).get("inbox_consumed", 0)
    state["inbox"] = [i for i in state["inbox"] if i["id"] > consumed]

    queued, dupes, too_long = [], [], []
    for u in updates:
        state["telegram_offset"] = max(state["telegram_offset"], u.get("update_id", 0))
        msg = u.get("message") or {}
        if (msg.get("from") or {}).get("id") != ALLOWED_USER_ID:
            continue   # nobody else can talk to the bot
        text = (msg.get("text") or "").strip()
        if not text:
            continue
        if text.startswith("/"):
            cmd = text.split()[0].lstrip("/").split("@")[0].lower()
            if cmd in ("list", "queue"):
                waiting = waiting_words(state)
                dm_owner("📋 <b>Waiting to be taught:</b>\n" + "\n".join(
                    f"{n}. {esc(i['text'])}" for n, i in enumerate(waiting, 1))
                    if waiting else "Your list is empty. Send me words to learn!")
            else:
                dm_owner(HELP_TEXT)
            continue
        words, skipped = parse_words(text)
        too_long += skipped
        existing = {i["text"].lower() for i in state["inbox"]}
        for w in words:
            if w.lower() in existing:
                dupes.append(w)
                continue
            existing.add(w.lower())
            state["inbox"].append({"id": state["next_inbox_id"], "text": w,
                                   "added": C.now_local().date().isoformat()})
            state["next_inbox_id"] += 1
            queued.append(w)

    if queued or dupes or too_long:
        lines = []
        if queued:
            lines.append("✅ <b>Added to your list:</b>\n" + "\n".join(f"• {esc(w)}" for w in queued))
            lines.append(f"<i>They'll be in the next lessons the Mac prepares "
                         f"(about {C.LESSONS_AHEAD} days from now).</i>")
        if dupes:
            lines.append(f"<i>Already waiting: {esc(', '.join(dupes))}</i>")
        if too_long:
            lines.append(f"<i>Skipped (longer than {MAX_WORD_LEN} characters): "
                         f"{len(too_long)} item(s)</i>")
        dm_owner("\n\n".join(lines))
        print(f"Inbox: +{len(queued)} word(s).")


# --------------------------------------------------------------------------- #
#  MAIN
# --------------------------------------------------------------------------- #
def load_state():
    state = C.load_json(C.PUBLISHER_STATE, {})
    state.setdefault("telegram_offset", 0)
    state.setdefault("next_inbox_id", 1)
    state.setdefault("inbox", [])
    state.setdefault("last_published", None)   # {"date": ..., "lesson": ...}
    state.setdefault("last_warning", None)
    return state


def warn_once_today(state, text):
    today = C.now_local().date().isoformat()
    if state.get("last_warning") != today:
        dm_owner(text)
        state["last_warning"] = today


def post_lesson(state, name):
    path = os.path.join(C.PENDING_DIR, name)
    lesson = C.load_json(path, None)
    messages = build_messages(lesson)
    for i, m in enumerate(messages):
        send_text(m)
        if i < len(messages) - 1:
            time.sleep(1)
    try:
        tg("sendVoice", data={"chat_id": TELEGRAM_CHAT_ID, "caption": "🇮🇹 Ascolta: parole ed esempi"},
           files={"voice": ("lezione.ogg", synthesize_voice(voice_script(lesson)), "audio/ogg")})
    except Exception as e:   # the text lesson already went out; don't fail the run
        print(f"Voice note failed: {e}")

    os.makedirs(C.PUBLISHED_DIR, exist_ok=True)
    os.replace(path, os.path.join(C.PUBLISHED_DIR, name))
    state["last_published"] = {"date": C.now_local().date().isoformat(),
                               "lesson": lesson.get("lesson")}
    print(f"Posted lesson {lesson.get('lesson')} ({len(messages)} message(s)).")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--force", action="store_true", help="post now even if a lesson went out today")
    ap.add_argument("--preview", action="store_true", help="print the next lesson, send nothing")
    args = ap.parse_args()

    pending = C.lesson_files(C.PENDING_DIR)

    if args.preview:
        if not pending:
            raise SystemExit("No pending lessons.")
        lesson = C.load_json(os.path.join(C.PENDING_DIR, pending[0]), None)
        for m in build_messages(lesson):
            print(m, "\n----- (message break) -----")
        print("\n[voice]\n" + voice_script(lesson))
        return

    if not (TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID):
        raise SystemExit("Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID.")

    state = load_state()
    ingest(state)

    now = C.now_local()
    already = (state["last_published"] or {}).get("date") == now.date().isoformat()
    if not args.force and already:
        print("Today's lesson is already out.")
    elif not args.force and now.hour < C.POST_HOUR:
        print(f"Before {C.POST_HOUR}:00 in Italy; not posting yet.")
    elif not pending:
        warn_once_today(state, "⚠️ <b>No lesson ready for today.</b>\nThe Mac hasn't pushed any "
                               "new lessons. Wake the Mac (or run the generator) and the next "
                               "scheduled run will post it.")
        print("No pending lesson.")
    else:
        post_lesson(state, pending[0])
        left = len(pending) - 1
        if left <= 1:
            warn_once_today(state, f"⚠️ Only {left} lesson(s) left in the buffer. "
                                   "The Mac generator needs to run soon.")

    C.save_json(C.PUBLISHER_STATE, state)


if __name__ == "__main__":
    main()
