# =====================================================================
#  part4_ui/progress.py  —  XP, LEVELS, PAINT JOBS, DAILY CHALLENGE
# =====================================================================
# Gives players a reason to play one more match and to come back tomorrow:
#   * every match earns XP (playing, kills, crates, winning)  -> levels
#   * levels unlock paint jobs for your tank (part4_ui/art.paint_style)
#   * one daily challenge (same for everybody that day) + a day streak
#
# Everything is saved in the player's prefs dict under "progress"
# (a file on desktop, the browser's localStorage on the web).
# This file only does the maths; the HUD / menu / Garage draw it.
# =====================================================================
import datetime
import zlib

# (id, name, level needed)
PAINTS = [
    ("factory", "FACTORY", 1),
    ("stripe", "RACING STRIPES", 2),
    ("camo", "FIELD CAMO", 3),
    ("tiger", "TIGER", 5),
    ("checker", "CHEQUERED", 7),
    ("gold", "GOLD TRIM", 9),
    ("neon", "NEON", 12),
    ("royal", "ROYAL", 15),
]
PAINT_IDS = [p[0] for p in PAINTS]

# XP for one match
XP_PLAYED = 40
XP_KILL = 25
XP_CRATE = 5
XP_WIN = 100
XP_FIRST_OF_DAY = 50          # x streak days (up to 5)
XP_CHALLENGE = 150

# (id, text, stat counted over the day or in one match, target)
CHALLENGES = [
    ("kills5", "Get 5 kills today", "kills", 5),
    ("win1", "Win a match", "wins", 1),
    ("crates10", "Pick up 10 crates today", "crates", 10),
    ("matches3", "Play 3 matches", "matches", 3),
    ("multikill3", "Get 3 kills in ONE match", "best_kills", 3),
    ("kills8", "Get 8 kills today", "kills", 8),
    ("crates6win", "Pick up 6 crates in ONE match", "best_crates", 6),
]


def xp_for_level(level):
    """XP needed to go from `level` to `level + 1` (gets a bit longer every level)."""
    return 150 + 60 * (level - 1)


def level_of(xp):
    """-> (level, xp into this level, xp this level needs)"""
    level = 1
    while xp >= xp_for_level(level):
        xp -= xp_for_level(level)
        level += 1
    return level, xp, xp_for_level(level)


def paints_unlocked(level):
    return [pid for pid, _, need in PAINTS if level >= need]


def paint_name(pid):
    return next((name for p, name, _ in PAINTS if p == pid), "FACTORY")


def today():
    return datetime.date.today().isoformat()


def challenge_for(day):
    """Same challenge for everybody on the same day."""
    return CHALLENGES[zlib.crc32(day.encode()) % len(CHALLENGES)]


def get(prefs):
    """The saved progress, with defaults filled in and a fresh daily challenge if the day changed."""
    p = prefs.setdefault("progress", {})
    for key, value in (("xp", 0), ("matches", 0), ("wins", 0), ("kills", 0), ("paint", "factory"),
                       ("streak", 0), ("last_day", ""), ("daily", {})):
        p.setdefault(key, value)
    day = today()
    if p["daily"].get("day") != day:
        cid = challenge_for(day)[0]
        p["daily"] = {"day": day, "id": cid, "kills": 0, "wins": 0, "crates": 0, "matches": 0,
                      "best_kills": 0, "best_crates": 0, "done": False}
    if p["paint"] not in paints_unlocked(level_of(p["xp"])[0]):
        p["paint"] = "factory"
    return p


def challenge_status(prefs):
    """-> (text, progress, target, done) for today's challenge."""
    p = get(prefs)
    cid, text, stat, target = next(c for c in CHALLENGES if c[0] == p["daily"]["id"])
    return text, min(target, p["daily"].get(stat, 0)), target, p["daily"]["done"]


def award(prefs, kills, crates, won):
    """Add one finished match. Returns what to show on the game-over screen."""
    p = get(prefs)
    before = level_of(p["xp"])[0]
    lines = [("MATCH PLAYED", XP_PLAYED)]
    if kills:
        lines.append(("%d KILL%s" % (kills, "" if kills == 1 else "S"), kills * XP_KILL))
    if crates:
        lines.append(("%d CRATE%s" % (crates, "" if crates == 1 else "S"), crates * XP_CRATE))
    if won:
        lines.append(("VICTORY", XP_WIN))
    # day streak: first match of the day
    day = today()
    if p["last_day"] != day:
        yesterday = (datetime.date.today() - datetime.timedelta(days=1)).isoformat()
        p["streak"] = p["streak"] + 1 if p["last_day"] == yesterday else 1
        p["last_day"] = day
        lines.append(("DAY %d STREAK" % p["streak"], XP_FIRST_OF_DAY * min(5, p["streak"])))
    # daily challenge
    d = p["daily"]
    d["kills"] += kills
    d["crates"] += crates
    d["matches"] += 1
    d["wins"] += 1 if won else 0
    d["best_kills"] = max(d["best_kills"], kills)
    d["best_crates"] = max(d["best_crates"], crates)
    text, have, target, done = challenge_status(prefs)
    challenge_done = not done and have >= target
    if challenge_done:
        d["done"] = True
        lines.append(("DAILY CHALLENGE", XP_CHALLENGE))
    gained = sum(xp for _, xp in lines)
    p["xp"] += gained
    p["matches"] += 1
    p["kills"] += kills
    p["wins"] += 1 if won else 0
    after = level_of(p["xp"])[0]
    new_paints = [paint_name(pid) for pid, _, need in PAINTS if before < need <= after]
    return {"lines": lines, "gained": gained, "level_before": before, "level": after,
            "new_paints": new_paints, "challenge_done": challenge_done}
