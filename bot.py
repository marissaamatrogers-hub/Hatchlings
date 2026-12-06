"""
Xal-Xeetch Hatchling Nursery
A tamagotchi-style Discord bot for raising the tribe's four hatchlings.

Cozy rules: hatchlings never get sick or die. If they're ignored they get
hungry, cranky or lonely, and they'll chirp in the nursery channel for help.
"""

import os
import random
import sqlite3
import time

import discord
from discord import app_commands
from discord.ext import tasks

# ---------------------------------------------------------------- settings
TOKEN = os.environ.get("DISCORD_TOKEN", "")
GUILD_ID = os.environ.get("GUILD_ID")          # your server ID (makes commands appear instantly)
DB_PATH = os.environ.get("DB_PATH", "hatchlings.db")
ELDER_ROLE = os.environ.get("ELDER_ROLE", "Elder")  # role allowed to name hatchlings

ACTION_COOLDOWN = 10 * 60      # each person can do each action to each hatchling every 10 min
NOTICE_COOLDOWN = 6 * 3600     # a hatchling chirps for help at most every 6 hours
LOOP_MINUTES = 20              # how often the nursery "lives" on its own
IDLE_EVENT_CHANCE = 0.03       # per hatchling per loop (~2 little moments per hatchling per day)
HIST_EVENT_CHANCE = 0.0015     # rare Hist moments
NAP_SECONDS = 60 * 60
SLEEP_RECOVERY = 30.0          # energy gained per hour of sleep
DECAY = {"fullness": 3.0, "energy": 2.0, "joy": 2.5}  # points lost per hour
STAGES = [(0, "Hatchling"), (120, "Nestling"), (360, "Juvenile")]
PASSIVE_FLOOR = 10.0          # village aunties never let stats fall below this on their own

# ---------------------------------------------------------------- the clutch
CLUTCH = [
    dict(key="sh_son", sex="boy", parents="Serene-Waters & Hunts-for-Trophies",
         unnamed="Serene & Hunts' boy", personality="bold"),
    dict(key="sh_daughter", sex="girl", parents="Serene-Waters & Hunts-for-Trophies",
         unnamed="Serene & Hunts' girl", personality="wanderer"),
    dict(key="rl_son", sex="boy", parents="Revels-In-Night & Lore-Scryer",
         unnamed="Revels & Lore-Scryer's boy", personality="greedy"),
    dict(key="rl_daughter", sex="girl", parents="Revels-In-Night & Lore-Scryer",
         unnamed="Revels & Lore-Scryer's girl", personality="dreamer"),
]
CLUTCH_BY_KEY = {h["key"]: h for h in CLUTCH}

PRONOUNS = {"boy": dict(they="he", them="him", their="his"),
            "girl": dict(they="she", them="her", their="her")}

FOODS = {
    "grubs": "Swamp grubs",
    "fish": "Fresh river fish",
    "beetles": "Crunchy beetles",
    "berries": "Marsh-berries",
}
GAMES = {
    "tag": ("Tail-tag", 12, 20),                 # (label, energy cost, joy gain)
    "hide": ("Hide-and-seek in the reeds", 10, 20),
    "splash": ("Splashing in the shallows", 14, 22),
    "story": ("A story by the fire", 4, 15),
}
SKILLS = {
    "swimming": "Swimming",
    "climbing": "Climbing",
    "hunting": "Hunting",
    "jel": "Jel words",
}
SKILL_TITLES = {
    "swimming": "a born swimmer",
    "climbing": "a fearless climber",
    "hunting": "a little hunter",
    "jel": "a clever speaker of Jel",
}

PERSONALITIES = {
    "bold": dict(
        label="Bold & bitey",
        desc="Fearless, loud, and sure {they} can win any fight. Gets bored fast.",
        hunger=1.0, boredom=1.3, tiredness=1.0,
        food="fish", game="tag", skill="hunting",
        food_line="{n} snatches the fish and shakes it like {they} just won a duel. Victory!",
        game_line="{n} plays like it's the Rite of Strength and bites someone's tail to win.",
        skill_line="{n} crouches, wiggles, and pounces on the practice grub. Raj-Kaal in the making.",
        idle=[
            "{n} bit a passing tribemember's tail and looks extremely proud of {them}self.",
            "{n} tried to wrestle a mudcrab. The mudcrab won. {n} disagrees.",
            "{n} is hissing at {their} own reflection in a puddle. The reflection is losing.",
            "{n} climbed onto a basket and is announcing {them}self to the whole village.",
        ],
    ),
    "wanderer": dict(
        label="Curious wanderer",
        desc="Always somewhere {they} shouldn't be. Wants to see everything.",
        hunger=1.0, boredom=1.0, tiredness=1.2,
        food="beetles", game="hide", skill="climbing",
        food_line="{n} crunches the beetles happily, then goes looking for more under the nearest rock.",
        game_line="{n} hides so well that half the tribe has to help find {them}.",
        skill_line="{n} scrambles up the roots higher than anyone expected. Someone get {them} down.",
        idle=[
            "{n} wandered off again and was found asleep in a basket by the Xanmeer steps.",
            "{n} followed a dragonfly halfway to the river before anyone noticed.",
            "{n} came back from somewhere with a shiny pebble and won't say where {they} got it.",
            "{n} is stuck halfway up a tree and seems fine with it.",
        ],
    ),
    "greedy": dict(
        label="Hungry little glutton",
        desc="Eats everything, eats it fast, and then asks for more.",
        hunger=1.5, boredom=0.8, tiredness=1.0,
        food="grubs", game="splash", skill="swimming",
        food_line="{n} inhales the grubs in one gulp and stares at you for seconds.",
        game_line="{n} splashes so hard that everyone nearby is now soaked. {They} is delighted.",
        skill_line="{n} paddles through the water like {they} were born in it. (Hoping for a fish, probably.)",
        idle=[
            "{n} was caught with both cheeks stuffed with someone else's dinner.",
            "{n} is sitting next to the cookfire looking as innocent as possible.",
            "{n} tried to eat a feather. It did not go well.",
            "{n} followed the smell of fish all the way to the drying racks.",
        ],
    ),
    "dreamer": dict(
        label="Shy, Hist-touched dreamer",
        desc="Quiet and watchful. Warms up slowly, but loves stories and the Hist.",
        hunger=0.9, boredom=0.9, tiredness=0.8,
        food="berries", game="story", skill="jel",
        food_line="{n} nibbles the marsh-berries one at a time and makes a tiny happy trill.",
        game_line="{n} listens to every word of the story without blinking and asks for it again.",
        skill_line="{n} repeats the Jel word back perfectly, then whispers one nobody taught {them}.",
        idle=[
            "{n} sat by the Hist roots for an hour, humming something nobody taught {them}.",
            "{n} is watching the rain very seriously, as if it's telling {them} something.",
            "{n} left a little pile of flowers by the tree-minder's sleeping mat.",
            "{n} peeked out from behind a basket, saw someone looking, and hid again.",
        ],
    ),
}

GENERIC_FOOD_LINES = [
    "{n} eats it all up with a happy little chirp.",
    "{n} chews thoughtfully, decides it's acceptable, and finishes it.",
    "{n} gets most of it in {their} mouth and some of it on {their} face.",
]
NEED_LINES = {
    "fullness": "🍽️ {n} is chirping loudly near the cookfire. Someone might want to `/feed` {them}.",
    "energy": "🥱 {n} keeps yawning and tripping over {their} own tail. Time for a `/nap`.",
    "joy": "😕 {n} is sitting alone, poking at the mud. {They} could use someone to `/play` or `/cuddle`.",
}
DOZE_LINES = [
    "💤 {n} fell asleep right in the middle of a game, face-first in the moss. Someone covered {them} with a blanket.",
    "💤 {n} curled up in an empty basket and dozed off. Nobody is allowed to move the basket now.",
    "💤 {n} tried very hard to stay awake for story time and lost. {They} is snoring a tiny snore.",
]
HIST_LINES = [
    "🌳 The nursery goes quiet. {n} has wandered to the Hist and is resting {their} claws on the bark, "
    "eyes half-closed. The sap glows faintly. When {they} turns around, {they} seems... older somehow.",
    "🌳 {n} suddenly stops playing and stares at the Hist. For a moment the leaves rustle with no wind. "
    "{They} giggles as if someone just told {them} a secret.",
]

# ---------------------------------------------------------------- bond milestones
# When a member's bond with a hatchling crosses one of these, a cute moment happens.
# {m} = the member, {n} = the hatchling.
BOND_LEVELS = [
    (10, "Familiar Face", "👀"),
    (25, "Trusted Scale", "🤝"),
    (50, "Root-Friend", "🌿"),
    (100, "Heart-Kin", "💚"),
]

MILESTONE_MOMENTS = {
    "Familiar Face": {
        "any": [
            "{n} recognizes {m}'s footsteps now and chirps a little hello whenever {m} walks by.",
            "{n} left a slightly squished grub at {m}'s feet. It's a gift. {m} must accept it.",
            "{n} toddled across the whole camp just to sit next to {m}. Then {they} sat there, very pleased.",
        ],
        "bold": ["{n} bit {m}'s finger. Very gently. Coming from {them}, that's practically a hug."],
        "wanderer": ["{n} wandered off again and was found curled up asleep in {m}'s bedroll."],
        "greedy": ["{n} shared one (1) grub with {m}. The tribe is calling it a historic event."],
        "dreamer": ["{n} stopped hiding from {m}. {They} peeks out from behind the basket and holds out one tiny claw."],
    },
    "Trusted Scale": {
        "any": [
            "{n} fell asleep on {m}'s tail during story time, and nobody had the heart to move {them}.",
            "{n} has started copying the way {m} walks. It's adorable and only a little concerning.",
            "{n} wove a very lopsided reed bracelet and pushed it onto {m}'s wrist. Do not take it off.",
        ],
        "bold": ["{n} puffed up and hissed at a mudcrab to protect {m}. {They} would like to be praised now."],
        "wanderer": ["{n} came back from one of {their} secret adventures and gave {m} a shiny pebble. Nobody else gets one."],
        "greedy": ["{n} saved half of {their} dinner and dragged it over to {m}. Nobody has ever seen {them} do this."],
        "dreamer": ["{n} hummed a little song to {m}. It sounded a lot like the wind moving through the Hist's leaves."],
    },
    "Root-Friend": {
        "any": [
            "{n} tried to say {m}'s name. It came out as a happy squeak, but everyone knew exactly who {they} meant.",
            "{n} now waits by the edge of camp whenever {m} is away, and does a wiggle dance when {m} comes back.",
            "{n} dragged {their} favorite sleeping blanket over to {m}'s spot. {m}'s spot is {n}'s spot now.",
        ],
        "bold": ["{n} announced to the whole village that {m} is {their} Raj-Kaal. {They} will fight anyone who disagrees."],
        "wanderer": ["{n} led {m} by the claw to a secret spot by the water that {they} has never shown anyone. It's beautiful."],
        "greedy": ["{n} caught {their} very first fish all alone and gave the whole thing to {m}. Tears were shed. Some of them were {n}'s."],
        "dreamer": ["{n} said {their} very first word out loud. It was {m}'s name."],
    },
    "Heart-Kin": {
        "any": [
            "{n} pressed {their} forehead to {m}'s, the way Saxhleel do with family. The tribe saw. It's official.",
            "{n} scratched a tiny, wobbly mark into a piece of bark and gave it to {m}. It's {m}'s name. Mostly.",
        ],
        "bold": ["{n} gave {m} {their} very first shed claw, the one {they} has guarded fiercely for weeks. It's a warrior's gift."],
        "wanderer": ["For the first time ever, {n} didn't wander off. {They} just stayed by {m}'s side all day, holding {m}'s tail."],
        "greedy": ["{n} cooked something for {m} at the fire. It's burnt and full of grubs, and it is the best meal {m} has ever had."],
        "dreamer": ["When {m} sits with {n} by the roots, the Hist's sap glows a little warmer. Even the tree seems to know."],
    },
}

# ---------------------------------------------------------------- database
db = sqlite3.connect(DB_PATH)
db.row_factory = sqlite3.Row
STAT_FIELDS = ("fullness", "energy", "joy")


def init_db():
    db.executescript("""
    CREATE TABLE IF NOT EXISTS hatchlings(
        key TEXT PRIMARY KEY, name TEXT,
        fullness REAL, energy REAL, joy REAL,
        care INTEGER DEFAULT 0,
        swimming INTEGER DEFAULT 0, climbing INTEGER DEFAULT 0,
        hunting INTEGER DEFAULT 0, jel INTEGER DEFAULT 0,
        hist INTEGER DEFAULT 0, asleep_until REAL DEFAULT 0,
        last_tick REAL, last_notice REAL DEFAULT 0, hatched REAL);
    CREATE TABLE IF NOT EXISTS bonds(
        user_id INTEGER, key TEXT, points INTEGER DEFAULT 0,
        PRIMARY KEY(user_id, key));
    CREATE TABLE IF NOT EXISTS cooldowns(
        user_id INTEGER, key TEXT, action TEXT, ts REAL,
        PRIMARY KEY(user_id, key, action));
    CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT);
    """)
    now = time.time()
    for h in CLUTCH:
        db.execute("INSERT OR IGNORE INTO hatchlings(key, name, fullness, energy, joy, last_tick, hatched) "
                   "VALUES (?, NULL, 70, 80, 75, ?, ?)", (h["key"], now, now))
    db.commit()


def clamp(v):
    return max(0.0, min(100.0, v))


def raw(key):
    return db.execute("SELECT * FROM hatchlings WHERE key=?", (key,)).fetchone()


def info(row):
    return CLUTCH_BY_KEY[row["key"]]


def persona(row):
    return PERSONALITIES[info(row)["personality"]]


def name_of(row):
    return row["name"] or info(row)["unnamed"]


def fmt(text, row, member=None):
    p = PRONOUNS[info(row)["sex"]]
    caps = {k.capitalize(): v.capitalize() for k, v in p.items()}
    m = f"**{member}**" if member else "someone"
    return text.format(n=f"**{name_of(row)}**", m=m, **p, **caps)


def tick(key):
    """Bring a hatchling's stats up to date for the time that has passed."""
    row = raw(key)
    now = time.time()
    hrs = max(0.0, (now - row["last_tick"]) / 3600)
    p = persona(row)
    fullness = row["fullness"] - DECAY["fullness"] * p["hunger"] * hrs
    joy = row["joy"] - DECAY["joy"] * p["boredom"] * hrs
    if row["asleep_until"] > row["last_tick"]:
        slept = max(0.0, (min(now, row["asleep_until"]) - row["last_tick"]) / 3600)
        awake = hrs - slept
        energy = row["energy"] + SLEEP_RECOVERY * slept - DECAY["energy"] * p["tiredness"] * awake
    else:
        energy = row["energy"] - DECAY["energy"] * p["tiredness"] * hrs
    # Time alone never pushes a stat below the floor (it can still start below it).
    fullness = max(fullness, min(row["fullness"], PASSIVE_FLOOR))
    joy = max(joy, min(row["joy"], PASSIVE_FLOOR))
    energy = max(energy, min(row["energy"], PASSIVE_FLOOR))
    db.execute("UPDATE hatchlings SET fullness=?, energy=?, joy=?, last_tick=? WHERE key=?",
               (clamp(fullness), clamp(energy), clamp(joy), now, key))
    db.commit()
    return raw(key)


def adjust(key, **changes):
    row = raw(key)
    sets, vals = [], []
    for field, delta in changes.items():
        new = clamp(row[field] + delta) if field in STAT_FIELDS else row[field] + delta
        sets.append(f"{field}=?")
        vals.append(new)
    vals.append(key)
    db.execute(f"UPDATE hatchlings SET {', '.join(sets)} WHERE key=?", vals)
    db.commit()


def stage_of(care):
    name = STAGES[0][1]
    for threshold, label in STAGES:
        if care >= threshold:
            name = label
    return name


def add_care(key, amount, member=None):
    """Adds care points; returns a growth announcement if the hatchling grew."""
    before = stage_of(raw(key)["care"])
    adjust(key, care=amount)
    row = raw(key)
    after = stage_of(row["care"])
    if after != before:
        msg = f"\n\n🌱 **{name_of(row)} has grown into a {after}!** The whole tribe should come see."
        if member:
            msg += fmt(" {m} was right there when it happened, and {they} won't stop showing off for {m}.",
                       row, member)
        return msg
    return ""


def bond_level(points):
    level = None
    for threshold, title, emoji in BOND_LEVELS:
        if points >= threshold:
            level = (threshold, title, emoji)
    return level


def add_bond(user, key, amount):
    """Adds bond points for a Discord user. Returns a milestone moment if they reached a new level."""
    before = bond_of(user.id, key)
    db.execute("INSERT INTO bonds(user_id, key, points) VALUES (?, ?, ?) "
               "ON CONFLICT(user_id, key) DO UPDATE SET points = points + ?",
               (user.id, key, amount, amount))
    db.commit()
    old, new = bond_level(before), bond_level(before + amount)
    if new is None or new == old:
        return ""
    _, title, emoji = new
    row = raw(key)
    pool = MILESTONE_MOMENTS[title]
    moments = pool["any"] + pool.get(info(row)["personality"], []) * 2  # personality moments are more likely
    moment = fmt(random.choice(moments), row, user.display_name)
    return (f"\n\n{emoji} **Milestone! {user.display_name} and {name_of(row)} are now {title}!**\n"
            f"✨ {moment}")


def bond_of(user_id, key):
    r = db.execute("SELECT points FROM bonds WHERE user_id=? AND key=?", (user_id, key)).fetchone()
    return r["points"] if r else 0


def cooldown_left(user_id, key, action):
    r = db.execute("SELECT ts FROM cooldowns WHERE user_id=? AND key=? AND action=?",
                   (user_id, key, action)).fetchone()
    if not r:
        return 0
    return max(0, int(r["ts"] + ACTION_COOLDOWN - time.time()))


def set_cooldown(user_id, key, action):
    db.execute("INSERT OR REPLACE INTO cooldowns(user_id, key, action, ts) VALUES (?, ?, ?, ?)",
               (user_id, key, action, time.time()))
    db.commit()


def get_setting(k):
    r = db.execute("SELECT v FROM settings WHERE k=?", (k,)).fetchone()
    return r["v"] if r else None


def set_setting(k, v):
    db.execute("INSERT OR REPLACE INTO settings(k, v) VALUES (?, ?)", (k, str(v)))
    db.commit()


def is_asleep(row):
    return row["asleep_until"] > time.time()


def mood(row):
    if is_asleep(row):
        return "💤 Fast asleep"
    low_field, low = min(((f, row[f]) for f in STAT_FIELDS), key=lambda x: x[1])
    if low >= 70:
        return "😊 Happy and content"
    if low >= 40:
        return "🙂 Doing alright"
    return {"fullness": "🍽️ Hungry and chirping for food",
            "energy": "🥱 Cranky and sleepy",
            "joy": "😕 Bored and a little lonely"}[low_field]


def bar(v):
    filled = round(v / 10)
    return "▰" * filled + "▱" * (10 - filled) + f" {round(v)}"


def becoming(row):
    skills = {s: row[s] for s in SKILLS}
    best = max(skills, key=skills.get)
    if skills[best] < 5:
        return "Too young to tell yet"
    return f"Growing into {SKILL_TITLES[best]}"


def status_embed(row, viewer_id=None):
    p = persona(row)
    i = info(row)
    e = discord.Embed(title=f"🥚 {name_of(row)}", description=f"*{fmt(p['desc'], row)}*",
                      color=0x3A7D44)
    e.add_field(name="Parents", value=i["parents"], inline=False)
    e.add_field(name="Stage", value=stage_of(row["care"]), inline=True)
    e.add_field(name="Personality", value=p["label"], inline=True)
    e.add_field(name="Mood", value=mood(row), inline=False)
    e.add_field(name="Fullness", value=bar(row["fullness"]), inline=False)
    e.add_field(name="Energy", value=bar(row["energy"]), inline=False)
    e.add_field(name="Joy", value=bar(row["joy"]), inline=False)
    skills = "  ".join(f"{SKILLS[s]}: {row[s]}" for s in SKILLS)
    e.add_field(name="Skills", value=skills, inline=False)
    e.add_field(name="Future", value=becoming(row), inline=True)
    if row["hist"]:
        e.add_field(name="Hist", value="🌳 " + ("Touched by the Hist" if row["hist"] == 1
                                              else f"Touched by the Hist {row['hist']} times"), inline=True)
    footer = f"Care from the tribe: {row['care']}"
    if viewer_id is not None:
        b = bond_of(viewer_id, row["key"])
        lvl = bond_level(b)
        footer += f"  •  Your bond: {b}" + (f" ({lvl[1]})" if lvl else "")
    e.set_footer(text=footer)
    return e


# ---------------------------------------------------------------- discord setup
intents = discord.Intents.default()
client = discord.Client(intents=intents)
tree = app_commands.CommandTree(client)


def resolve(value):
    """Accept either an internal key (from autocomplete) or a typed name."""
    if value in CLUTCH_BY_KEY:
        return value
    v = value.strip().lower()
    for r in db.execute("SELECT * FROM hatchlings").fetchall():
        if name_of(r).lower() == v:
            return r["key"]
    return None


async def hatchling_autocomplete(inter: discord.Interaction, current: str):
    choices = []
    for r in db.execute("SELECT * FROM hatchlings").fetchall():
        n = name_of(r)
        if current.lower() in n.lower():
            choices.append(app_commands.Choice(name=n[:100], value=r["key"]))
    return choices[:25]


async def precheck(inter, value, action, need_awake=True):
    key = resolve(value)
    if not key:
        await inter.response.send_message("I couldn't find that hatchling. Pick one from the list.",
                                          ephemeral=True)
        return None
    row = tick(key)
    left = cooldown_left(inter.user.id, key, action)
    if left:
        await inter.response.send_message(
            f"You just did that with {name_of(row)}. Try again in {left // 60 + 1} min "
            f"(or go check on one of the others!).", ephemeral=True)
        return None
    if need_awake and is_asleep(row):
        mins = int((row["asleep_until"] - time.time()) // 60) + 1
        await inter.response.send_message(
            fmt("{n} is curled up asleep. Let {them} rest. (Wakes in about " + str(mins) + " min.)", row),
            ephemeral=True)
        return None
    return row


# ---------------------------------------------------------------- care commands
@tree.command(name="feed", description="Feed one of the hatchlings")
@app_commands.describe(hatchling="Which hatchling", food="What to feed them")
@app_commands.autocomplete(hatchling=hatchling_autocomplete)
@app_commands.choices(food=[app_commands.Choice(name=v, value=k) for k, v in FOODS.items()])
async def feed(inter: discord.Interaction, hatchling: str, food: app_commands.Choice[str]):
    row = await precheck(inter, hatchling, "feed")
    if not row:
        return
    p, key = persona(row), row["key"]
    if row["fullness"] >= 95:
        return await inter.response.send_message(
            fmt("{n} turns {their} snout away. Too full! Maybe try playing instead.", row))
    liked = food.value == p["food"]
    adjust(key, fullness=35 if liked else 25, joy=12 if liked else 4)
    bonded = add_bond(inter.user, key, 3 if liked else 2)
    set_cooldown(inter.user.id, key, "feed")
    grew = add_care(key, 2, inter.user.display_name)
    line = p["food_line"] if liked else random.choice(GENERIC_FOOD_LINES)
    msg = f"🍖 {inter.user.display_name} offers {food.name.lower()}.\n{fmt(line, row)}"
    if liked:
        msg += "\n*(That's a favorite!)*"
    await inter.response.send_message(msg + grew + bonded)


@tree.command(name="play", description="Play a game with a hatchling")
@app_commands.describe(hatchling="Which hatchling", game="What to play")
@app_commands.autocomplete(hatchling=hatchling_autocomplete)
@app_commands.choices(game=[app_commands.Choice(name=v[0], value=k) for k, v in GAMES.items()])
async def play(inter: discord.Interaction, hatchling: str, game: app_commands.Choice[str]):
    row = await precheck(inter, hatchling, "play")
    if not row:
        return
    p, key = persona(row), row["key"]
    label, cost, gain = GAMES[game.value]
    if row["energy"] < cost + 5:
        return await inter.response.send_message(
            fmt("{n} flops over in the mud, too tired to play. A `/nap` would help.", row))
    liked = game.value == p["game"]
    adjust(key, energy=-cost, joy=gain + (10 if liked else 0),
           fullness=-5 if row["fullness"] > PASSIVE_FLOOR + 5 else 0)
    bonded = add_bond(inter.user, key, 3 if liked else 2)
    set_cooldown(inter.user.id, key, "play")
    grew = add_care(key, 2, inter.user.display_name)
    line = p["game_line"] if liked else "{n} chirps and plays along happily."
    msg = f"🎲 {inter.user.display_name} starts a game: {label.lower()}.\n{fmt(line, row)}"
    if liked:
        msg += "\n*(That's a favorite!)*"
    await inter.response.send_message(msg + grew + bonded)


@tree.command(name="nap", description="Tuck a hatchling in for a nap")
@app_commands.describe(hatchling="Which hatchling")
@app_commands.autocomplete(hatchling=hatchling_autocomplete)
async def nap(inter: discord.Interaction, hatchling: str):
    row = await precheck(inter, hatchling, "nap")
    if not row:
        return
    key = row["key"]
    if row["energy"] >= 85:
        return await inter.response.send_message(
            fmt("{n} wriggles out of the blanket immediately. Not sleepy at all!", row))
    db.execute("UPDATE hatchlings SET asleep_until=? WHERE key=?", (time.time() + NAP_SECONDS, key))
    db.commit()
    bonded = add_bond(inter.user, key, 1)
    set_cooldown(inter.user.id, key, "nap")
    grew = add_care(key, 1, inter.user.display_name)
    await inter.response.send_message(
        fmt("💤 {m} tucks {n} into a warm nest of reeds. {They} is asleep before the lullaby ends.",
            row, inter.user.display_name) + grew + bonded)


@tree.command(name="teach", description="Teach a hatchling a skill")
@app_commands.describe(hatchling="Which hatchling", skill="What to teach")
@app_commands.autocomplete(hatchling=hatchling_autocomplete)
@app_commands.choices(skill=[app_commands.Choice(name=v, value=k) for k, v in SKILLS.items()])
async def teach(inter: discord.Interaction, hatchling: str, skill: app_commands.Choice[str]):
    row = await precheck(inter, hatchling, "teach")
    if not row:
        return
    p, key = persona(row), row["key"]
    if row["energy"] < 12:
        return await inter.response.send_message(
            fmt("{n} yawns in the middle of the lesson. Too sleepy to learn right now.", row))
    favorite = skill.value == p["skill"]
    gained = random.randint(1, 3) + (1 if favorite else 0)
    adjust(key, energy=-8, joy=5 if favorite else -2, **{skill.value: gained})
    bonded = add_bond(inter.user, key, 2)
    set_cooldown(inter.user.id, key, "teach")
    grew = add_care(key, 3, inter.user.display_name)
    line = p["skill_line"] if favorite else "{n} tries very hard and gets a little better."
    await inter.response.send_message(
        f"📜 {inter.user.display_name} teaches {skill.name.lower()}.\n{fmt(line, row)} "
        f"(+{gained} {skill.name})" + grew + bonded)


@tree.command(name="cuddle", description="Cuddle a hatchling")
@app_commands.describe(hatchling="Which hatchling")
@app_commands.autocomplete(hatchling=hatchling_autocomplete)
async def cuddle(inter: discord.Interaction, hatchling: str):
    row = await precheck(inter, hatchling, "cuddle", need_awake=False)
    if not row:
        return
    key, me = row["key"], inter.user.display_name
    set_cooldown(inter.user.id, key, "cuddle")
    if is_asleep(row):
        adjust(key, joy=5)
        bonded = add_bond(inter.user, key, 2)
        return await inter.response.send_message(
            fmt("🤍 {m} curls up next to sleeping {n}. {They} snuggles closer without waking.", row, me)
            + bonded)
    shy = info(row)["personality"] == "dreamer"
    if shy and bond_of(inter.user.id, key) < 6 and random.random() < 0.5:
        bonded = add_bond(inter.user, key, 1)
        return await inter.response.send_message(
            fmt("🫣 {n} hides behind a reed basket and peeks out at {m}. Keep being gentle, "
                "{they}'ll come around.", row, me) + bonded)
    adjust(key, joy=12)
    bonded = add_bond(inter.user, key, 3)
    grew = add_care(key, 1, me)
    await inter.response.send_message(
        fmt("🤍 {m} scoops up {n}, who wraps {their} tail around {m}'s wrist and chirps.", row, me)
        + grew + bonded)


# ---------------------------------------------------------------- info commands
@tree.command(name="hatchling", description="See how one hatchling is doing")
@app_commands.describe(hatchling="Which hatchling")
@app_commands.autocomplete(hatchling=hatchling_autocomplete)
async def hatchling_status(inter: discord.Interaction, hatchling: str):
    key = resolve(hatchling)
    if not key:
        return await inter.response.send_message("I couldn't find that hatchling.", ephemeral=True)
    await inter.response.send_message(embed=status_embed(tick(key), inter.user.id))


@tree.command(name="nursery", description="Check on all four hatchlings at once")
async def nursery(inter: discord.Interaction):
    e = discord.Embed(title="🌿 The Xal-Xeetch Nursery", color=0x3A7D44,
                      description="*For tree and tribe!* Use `/hatchling` for details on one.")
    for h in CLUTCH:
        r = tick(h["key"])
        e.add_field(name=f"{name_of(r)} ({stage_of(r['care'])})",
                    value=f"{mood(r)}\n🍽️ {round(r['fullness'])}  ⚡ {round(r['energy'])}  "
                          f"💚 {round(r['joy'])}", inline=False)
    await inter.response.send_message(embed=e)


@tree.command(name="mybonds", description="See how close you are to each hatchling")
async def mybonds(inter: discord.Interaction):
    lines = []
    for h in CLUTCH:
        r = raw(h["key"])
        b = bond_of(inter.user.id, h["key"])
        lvl = bond_level(b)
        nxt = next((t for t, _, _ in BOND_LEVELS if t > b), None)
        title = f"{lvl[2]} {lvl[1]}" if lvl else "Still getting to know you"
        to_next = f" ({nxt - b} to next level)" if nxt else " (highest level!)"
        lines.append(f"**{name_of(r)}**: {title}, {b} bond{to_next}")
    await inter.response.send_message("Your bonds with the hatchlings:\n" + "\n".join(lines),
                                      ephemeral=True)


@tree.command(name="caretakers", description="See who has cared for a hatchling the most")
@app_commands.describe(hatchling="Which hatchling")
@app_commands.autocomplete(hatchling=hatchling_autocomplete)
async def caretakers(inter: discord.Interaction, hatchling: str):
    key = resolve(hatchling)
    if not key:
        return await inter.response.send_message("I couldn't find that hatchling.", ephemeral=True)
    rows = db.execute("SELECT user_id, points FROM bonds WHERE key=? ORDER BY points DESC LIMIT 10",
                      (key,)).fetchall()
    r = raw(key)
    if not rows:
        return await inter.response.send_message(f"Nobody has cared for {name_of(r)} yet!")
    lines = [f"{i + 1}. <@{x['user_id']}>: {x['points']}" for i, x in enumerate(rows)]
    await inter.response.send_message(
        f"🤍 **{name_of(r)}'s favorite people**\n" + "\n".join(lines),
        allowed_mentions=discord.AllowedMentions.none())


# ---------------------------------------------------------------- elder commands
def is_elder(member):
    if not isinstance(member, discord.Member):
        return False
    return member.guild_permissions.manage_guild or any(r.name == ELDER_ROLE for r in member.roles)


@tree.command(name="namehatchling", description="(Elders) Give a hatchling its name")
@app_commands.describe(hatchling="Which hatchling", name="Their new name")
@app_commands.autocomplete(hatchling=hatchling_autocomplete)
async def namehatchling(inter: discord.Interaction, hatchling: str, name: str):
    if not is_elder(inter.user):
        return await inter.response.send_message(f"Only the {ELDER_ROLE}s can name a hatchling.",
                                                 ephemeral=True)
    key = resolve(hatchling)
    if not key:
        return await inter.response.send_message("I couldn't find that hatchling.", ephemeral=True)
    name = name.strip()[:60]
    old = name_of(raw(key))
    db.execute("UPDATE hatchlings SET name=? WHERE key=?", (name, key))
    db.commit()
    await inter.response.send_message(
        f"🌳 Before the Hist, the tribe gives {old} a name: **{name}**. May the roots hold {name} close.")


@tree.command(name="nurserychannel", description="(Elders) Set this channel for nursery updates")
async def nurserychannel(inter: discord.Interaction):
    if not is_elder(inter.user):
        return await inter.response.send_message(f"Only the {ELDER_ROLE}s can do that.", ephemeral=True)
    set_setting("channel_id", inter.channel_id)
    await inter.response.send_message("🌿 The hatchlings will chirp here from now on.")


@tree.command(name="nurseryhelp", description="How to care for the hatchlings")
async def nurseryhelp(inter: discord.Interaction):
    await inter.response.send_message(
        "**Caring for the hatchlings** 🥚\n"
        "`/nursery` – check on all four\n"
        "`/hatchling` – full details on one\n"
        "`/feed` · `/play` · `/nap` · `/teach` · `/cuddle` – care for them\n"
        "`/mybonds` – your bond level with each\n"
        "`/caretakers` – who's cared for one the most\n\n"
        "Their hunger, energy and joy drop over time, so check in often! Each one has favorite foods, "
        "games and skills. Find them for bonus bond. The more the tribe cares for them, the faster "
        "they grow, and what you teach them shapes who they become. As your bond with a hatchling grows "
        "(Familiar Face → Trusted Scale → Root-Friend → Heart-Kin), something special happens between you two.", ephemeral=True)


# ---------------------------------------------------------------- the living nursery
@tasks.loop(minutes=LOOP_MINUTES)
async def nursery_life():
    channel_id = get_setting("channel_id")
    channel = client.get_channel(int(channel_id)) if channel_id else None
    now = time.time()
    for h in CLUTCH:
        row = tick(h["key"])
        if channel is None:
            continue
        low_field, low = min(((f, row[f]) for f in STAT_FIELDS), key=lambda x: x[1])
        if low < 20 and low_field != "energy" and not is_asleep(row) and now - row["last_notice"] > NOTICE_COOLDOWN:
            db.execute("UPDATE hatchlings SET last_notice=? WHERE key=?", (now, h["key"]))
            db.commit()
            await channel.send(fmt(NEED_LINES[low_field], row))
            continue
        if is_asleep(row):
            continue
        if row["energy"] < 10:
            db.execute("UPDATE hatchlings SET asleep_until=? WHERE key=?", (now + NAP_SECONDS, h["key"]))
            db.commit()
            await channel.send(fmt(random.choice(DOZE_LINES), row))
            continue
        hist_chance = HIST_EVENT_CHANCE * (3 if h["personality"] == "dreamer" else 1)
        if random.random() < hist_chance:
            adjust(h["key"], hist=1, joy=20)
            grew = add_care(h["key"], 10)
            await channel.send(fmt(random.choice(HIST_LINES), row) + grew)
        elif random.random() < IDLE_EVENT_CHANCE:
            await channel.send(fmt(random.choice(persona(row)["idle"]), row))


@nursery_life.before_loop
async def before_life():
    await client.wait_until_ready()


@client.event
async def on_ready():
    if GUILD_ID:
        guild = discord.Object(id=int(GUILD_ID))
        tree.copy_global_to(guild=guild)
        await tree.sync(guild=guild)
    else:
        await tree.sync()
    if not nursery_life.is_running():
        nursery_life.start()
    print(f"Nursery is open as {client.user}")


init_db()

if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit("Set the DISCORD_TOKEN environment variable first (see SETUP.md).")
    client.run(TOKEN)
