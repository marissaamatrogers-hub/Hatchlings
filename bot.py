"""
Xal-Xeetch Hatchling Nursery
A tamagotchi-style Discord bot for raising the tribe's four hatchlings.

Cozy rules: hatchlings never get sick or die. If they're ignored they get
hungry, cranky or lonely, and they'll chirp in the nursery channel for help.
"""

import json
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
PAIR_EVENT_CHANCE = 0.02       # per loop: two hatchlings get up to something together (~1-2 a day)
NO_REPEAT_WINDOW = 40          # a random moment can't come back until this many others have played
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
            "girl": dict(they="she", them="her", their="her"),
            "egg": dict(they="it", them="it", their="its")}

# ---------------------------------------------------------------- eggs
EGG_WARMTH_CAP = 8   # warming an egg builds bond up to just below the first milestone
WARMTH_HEAD_START_CAP = 40   # a much-warmed egg hatches with up to this much care already
# /warmegg messages change as the egg gets closer to hatching
WARM_LINES = {
    "early": [   # first third of the wait
        "🥚 {m} tucks {n} deeper into the warm moss and pats it gently.",
        "🥚 {m} hums an old Jel lullaby to {n}. It seems to settle.",
        "🥚 {m} curls up beside {n} for a while, keeping it cozy.",
        "🥚 {m} turns {n} carefully so every side stays warm.",
        "🥚 {m} tells {n} all about the tribe it's about to meet.",
    ],
    "middle": [
        "🥚 {m} holds {n} up to the firelight. A tiny shadow shifts inside!",
        "🥚 {m} warms {n}, and it gives the faintest little wobble.",
        "🥚 {m} sings to {n}. Somewhere inside, something is listening.",
        "🥚 {m} notices the speckles on {n} have grown a little darker. It's getting stronger.",
    ],
    "late": [
        "🥚 {n} rocks gently in {m}'s claws. Whoever's in there is getting big.",
        "🥚 {m} feels a tiny tap-tap-tap against the shell.",
        "🥚 {m} warms {n}, and it pushes back against {m}'s palm like it's saying hello.",
        "🥚 {m} lays a claw on {n}. It's warm all on its own now.",
    ],
    "final": [   # last 6 hours
        "🥚 {m} warms {n}... and something inside taps back! It won't be long now.",
        "🥚 {n} wobbles in {m}'s claws. A tiny crack has appeared!",
        "🥚 {m} presses an ear to {n} and hears a faint little chirp from inside.",
    ],
}

# Little clues about who's inside, shared in the nursery channel as the egg grows
EGG_HINTS = {
    "bold": ["It kicks the shell whenever anyone gets close. Feisty!",
             "Someone swears they heard it hiss at a passing mudcrab."],
    "wanderer": ["It never stays put, and keeps rolling itself halfway out of the nest.",
                 "Every morning it's turned to face the open swamp, no matter how it was left."],
    "greedy": ["It wiggles every time someone walks past with food.",
               "It rumbles now and then. Is that... a tummy?"],
    "dreamer": ["It's very still, except when someone sits by the Hist. Then it glows ever so faintly.",
                "It hums so softly you can only hear it in the quiet just before dawn."],
}
EGG_MOMENTS = [   # (fraction of the wait, message)
    (0.25, "🥚 A quarter of the way there! {n}'s shell has gone from pale to softly speckled, "
           "and the Tree-Minders say it's growing well."),
    (0.50, "🥚 **Halfway to hatching!** Held up to the firelight, {n} shows a tiny shape curled up inside. {hint}"),
    (0.75, "🥚 {n} is getting restless. {hint} Not long now!"),
]
EGG_TOMORROW = ("🥚 {n} **hatches tomorrow!** The Tree-Minders are gathering the softest moss, "
                "and the whole tribe is getting ready to welcome {them}.")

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
            "{n} challenged a frog to the Rite of Strength. The frog hopped away. {n} declared victory.",
            "{n} is sharpening {their} tiny claws on a log and glaring at anyone who walks by.",
            "{n} growled at the thunder. The thunder kept going. {n} is deeply offended.",
            "{n} has made {them}self guard of the nursery and is patrolling in a very small circle.",
            "{n} is dragging a stick three times {their} size back to camp and refuses all help.",
            "{n} gave a kotu gava a stern talking-to. Nobody knows what the kotu gava did.",
            "{n} jumped out from behind a basket to scare someone, then got scared by {their} own echo.",
            "{n} is wearing a snail shell on {their} head and insists it's battle armor.",
            "{n} tried to stare down a wamasu hatchling statue for an hour. {They} says {they} won.",
            "{n} found the biggest puddle in camp and is defending it from all challengers.",
            "{n} hissed at a butterfly, then got distracted and followed it, forgetting the hiss.",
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
            "{n} was spotted on top of the Xanmeer steps with no idea how {they} got up there.",
            "{n} came back covered head to tail in swamp mud and very, very happy about it.",
            "{n} has been following a line of ants for an hour to find out where they're going.",
            "{n} found a hollow log and has declared it {their} new house. Visitors welcome.",
            "{n} tried to follow a fish downstream and had to be fished out {them}self.",
            "{n} is drawing maps in the mud. They lead to places like 'the big rock' and 'over there'.",
            "{n} brought back a feather, two leaves and a snail. Nobody wants to ask about the snail.",
            "{n} climbed into a traveling merchant's cart and had to be gently returned.",
            "{n} discovered a secret tunnel under the roots. It's two feet long. {They} is thrilled.",
            "{n} wandered off at dawn and came back with {their} pockets full of... {their} pockets are full of frogs.",
            "{n} is trying to see what's on the other side of the river by standing on {their} tiptoes.",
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
            "{n} has been staring at the cookpot so hard it might start boiling on its own.",
            "{n} was caught licking the honey jar and is pretending it was someone else.",
            "{n} tried to trade one pebble for a whole fish. The deal was politely declined.",
            "{n} snapped a bug right out of the air and looks very pleased with {them}self.",
            "{n} is following the cook around at an exactly polite distance. Just in case.",
            "{n} fell asleep with half a grub still sticking out of {their} mouth.",
            "{n} found out that marsh-berries stain. {They} is now very purple.",
            "{n} sniffed out someone's hidden snack stash. Somebody is going to be very confused later.",
            "{n} is sitting in front of the fish basket, practicing {their} saddest, hungriest eyes.",
            "{n} tried to eat {their} own tail, decided it wasn't food, and seemed disappointed.",
            "{n} offered to 'help' with dinner. Half the dinner is now missing.",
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
            "{n} is lying on {their} back counting stars, and keeps losing count around five.",
            "{n} has given a name to every frog in the pond. None of them answer to it.",
            "{n} drew the whole tribe holding claws in the mud. It's a little smudgy, and it's perfect.",
            "{n} has been quietly watching a spider spin its web and won't let anyone disturb it.",
            "{n} tucked a leaf under the Hist roots, like {they} was leaving it a little gift.",
            "{n} whispered something to the river and seemed happy with its answer.",
            "{n} is wearing a flower crown someone made for {them} and won't take it off.",
            "{n} fell asleep in the middle of story time, smiling, with {their} tail curled around {their} nose.",
            "{n} hummed a little tune, and every frog in the pond went quiet to listen.",
            "{n} is sitting in the rain with {their} eyes closed, like the rain is telling {them} a story.",
            "{n} lined up a row of smooth pebbles very carefully, then gave each one a goodnight pat.",
        ],
    ),
}

# Random moments any hatchling can have, whatever their personality
GENERIC_IDLE = [
    "{n} discovered {their} own tail and chased it in circles until {they} fell over.",
    "{n} sneezed so hard {they} fell right off the log.",
    "{n} is splashing in a puddle like it's the best thing that has ever happened.",
    "{n} tried to croak like a frog. A frog croaked back. They've been chatting for ten minutes.",
    "{n} caught {their} very first dragonfly, then let it go because it looked sad.",
    "{n} is practicing {their} scariest hiss at a puddle. It is not very scary.",
    "{n} curled up in a warm patch of sunlight and refuses to move for anyone.",
    "{n} tried to eat a rock. It did not work. {They} will try again later.",
    "{n} got {their} head stuck in a basket and seems perfectly fine with it.",
    "{n} is wearing a lily pad like a hat and won't hear a word against it.",
    "{n} followed a tribemember around all morning, copying everything they did.",
    "{n} found an old mudcrab shell and is using it as a bowl. For nothing in particular.",
    "{n} is sitting very still, pretending to be a log so a frog will come closer.",
    "The rain started, and {n} ran straight out into it with {their} arms wide open, chirping.",
    "{n} tried to climb into the cookpot to see what was inside. Luckily, it was empty.",
    "{n} found a feather and has been tickling everyone's tails with it.",
    "{n} is wrestling a reed and growling at it like it's a mighty foe.",
    "{n} listened to the Elders telling stories by the fire until {their} eyes slowly closed.",
    "{n} found {their} reflection in the pond and has been making faces at it all afternoon.",
    "{n} hiccuped, got startled by {their} own hiccup, and hiccuped again.",
    "{n} is trying to whistle. So far it's mostly spit.",
    "{n} tucked {them}self into someone's bedroll and is pretending to be invisible.",
    "{n} found a swamp jelly floating by and is very carefully not touching it, as instructed.",
    "{n} stacked three pebbles into a tower and is guarding it like treasure.",
    "{n} chased {their} own shadow all the way across camp and is now very confused.",
    "{n} watched the fireflies come out at dusk, eyes wide, tail swishing slowly.",
    "{n} learned a new sound today. It's a squeak. {They} has been doing it nonstop.",
    "{n} rolled down the little hill by the nursery, climbed back up, and did it again. And again.",
]

# Two hatchlings getting up to something together. {a} and {b} are the two hatchlings.
PAIR_EVENTS = [
    "{a} and {b} are having a very serious staring contest. Neither has blinked in a worrying amount of time.",
    "{a} and {b} built a tiny mud Xanmeer together. Then {b} sat on it.",
    "{a} shared a grub with {b}. {b} shared half of it back. Peace reigns in the nursery.",
    "{a} and {b} got tangled up tail-to-tail and are rolling around trying to work out whose tail is whose.",
    "{a} is teaching {b} how to hiss. Results so far: mixed.",
    "{a} and {b} fell asleep in the same basket, all curled up together.",
    "{a} hid behind the Hist roots and jumped out at {b}. {b} jumped so high that everyone cheered.",
    "{a} and {b} raced to the pond. {b} won. {a} is demanding a rematch.",
    "{a} and {b} found the same shiny pebble at the same time. Negotiations are ongoing.",
    "{a} woke {b} up with a gentle poke on the nose. It worked. Somebody is not amused.",
    "{a} and {b} are chasing the same frog. The frog is winning.",
    "{a} gave {b} a flower. {b} ate it. {a} doesn't seem to mind one bit.",
    "{a} and {b} are taking turns sliding down a muddy bank into the shallows, squealing every time.",
    "{a} is telling {b} a story in squeaks and chirps. {b} is completely spellbound.",
    "{a} and {b} are pretending to be Raj-Kaal and Deelith, and are very bossy about it.",
    "{a} and {b} tried to carry one big fish together. They are now arguing about which end is theirs.",
    "{a} stole {b}'s favorite spot in the sun. {b} simply lay down on top of {a}.",
    "{a} and {b} are holding claws and spinning in circles until they both fall down giggling.",
    "{a} and {b} are hiding in the reeds, whispering. Something is being planned.",
    "{a} groomed a bit of moss off {b}'s head. {b} returned the favor by putting more moss on {a}'s head.",
]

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
    CREATE TABLE IF NOT EXISTS egg_warmth(
        user_id INTEGER, key TEXT, count INTEGER DEFAULT 0,
        PRIMARY KEY(user_id, key));
    """)
    # Newer columns (added for eggs). Safe to run on an existing nursery.
    have = {r["name"] for r in db.execute("PRAGMA table_info(hatchlings)")}
    for col, kind in [("sex", "TEXT"), ("parents", "TEXT"), ("unnamed", "TEXT"),
                      ("personality", "TEXT"), ("hatch_at", "REAL DEFAULT 0"),
                      ("laid_at", "REAL"), ("surprise", "INTEGER DEFAULT 0"),
                      ("warmth", "INTEGER DEFAULT 0"), ("egg_stage", "INTEGER DEFAULT 0")]:
        if col not in have:
            db.execute(f"ALTER TABLE hatchlings ADD COLUMN {col} {kind}")
    now = time.time()
    for h in CLUTCH:
        db.execute("INSERT OR IGNORE INTO hatchlings(key, name, fullness, energy, joy, last_tick, hatched) "
                   "VALUES (?, NULL, 70, 80, 75, ?, ?)", (h["key"], now, now))
        db.execute("UPDATE hatchlings SET sex=?, parents=?, unnamed=?, personality=? "
                   "WHERE key=? AND parents IS NULL",
                   (h["sex"], h["parents"], h["unnamed"], h["personality"], h["key"]))
    db.commit()


def clamp(v):
    return max(0.0, min(100.0, v))


def raw(key):
    return db.execute("SELECT * FROM hatchlings WHERE key=?", (key,)).fetchone()


def info(row):
    return dict(sex=row["sex"], parents=row["parents"], unnamed=row["unnamed"],
                personality=row["personality"])


def is_egg(row):
    return bool(row["hatch_at"]) and row["hatch_at"] > 0


def all_rows():
    return db.execute("SELECT * FROM hatchlings ORDER BY hatched").fetchall()


def countdown(ts):
    """Discord shows this as a live countdown, like 'in 2 days'."""
    return f"<t:{int(ts)}:R>"


def persona(row):
    return PERSONALITIES[info(row)["personality"]]


def name_of(row):
    return row["name"] or info(row)["unnamed"]


def fmt(text, row, member=None):
    p = PRONOUNS["egg" if is_egg(row) else info(row)["sex"]]
    caps = {k.capitalize(): v.capitalize() for k, v in p.items()}
    m = f"**{member}**" if member else "someone"
    return text.format(n=f"**{name_of(row)}**", m=m, **p, **caps)


def tick(key):
    """Bring a hatchling's stats up to date for the time that has passed."""
    row = raw(key)
    now = time.time()
    if is_egg(row):   # eggs don't get hungry
        return row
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
    if raw(value):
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
    await announce_hatches()
    row = tick(key)
    if is_egg(row):
        await inter.response.send_message(
            f"🥚 {name_of(row)} is still an egg! It hatches {countdown(row['hatch_at'])}. "
            f"Until then you can keep it cozy with `/warmegg`.", ephemeral=True)
        return None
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
    await announce_hatches()
    row = tick(key)
    if is_egg(row):
        return await inter.response.send_message(embed=egg_embed(row, inter.user.id))
    await inter.response.send_message(embed=status_embed(row, inter.user.id))


@tree.command(name="nursery", description="Check on all the hatchlings and eggs at once")
async def nursery(inter: discord.Interaction):
    await announce_hatches()
    e = discord.Embed(title="🌿 The Xal-Xeetch Nursery", color=0x3A7D44,
                      description="*For tree and tribe!* Use `/hatchling` for details on one.")
    rows = all_rows()
    for r in rows:
        if is_egg(r):
            continue
        r = tick(r["key"])
        e.add_field(name=f"{name_of(r)} ({stage_of(r['care'])})",
                    value=f"{mood(r)}\n🍽️ {round(r['fullness'])}  ⚡ {round(r['energy'])}  "
                          f"💚 {round(r['joy'])}", inline=False)
    for r in rows:
        if is_egg(r):
            e.add_field(name=f"🥚 {name_of(r)}",
                        value=f"Hatches {countdown(r['hatch_at'])}. Keep it warm with `/warmegg`!",
                        inline=False)
    await inter.response.send_message(embed=e)


@tree.command(name="mybonds", description="See how close you are to each hatchling")
async def mybonds(inter: discord.Interaction):
    lines = []
    for r in all_rows():
        b = bond_of(inter.user.id, r["key"])
        if is_egg(r):
            lines.append(f"🥚 **{name_of(r)}**: you've shared {b} warmth"
                         + (" (it knows you already!)" if b >= EGG_WARMTH_CAP else ""))
            continue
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
        "`/nursery` – check on all the hatchlings and eggs\n"
        "`/hatchling` – full details on one\n"
        "`/feed` · `/play` · `/nap` · `/teach` · `/cuddle` – care for them\n"
        "`/mybonds` – your bond level with each\n"
        "`/caretakers` – who's cared for one the most\n"
        "`/warmegg` – keep a new egg cozy until it hatches\n\n"
        "Their hunger, energy and joy drop over time, so check in often! Each one has favorite foods, "
        "games and skills. Find them for bonus bond. The more the tribe cares for them, the faster "
        "they grow, and what you teach them shapes who they become. As your bond with a hatchling grows "
        "(Familiar Face → Trusted Scale → Root-Friend → Heart-Kin), something special happens between you two.", ephemeral=True)


# ---------------------------------------------------------------- eggs
def possessive(name):
    return name + ("'" if name.endswith("s") else "'s")


def unique_label(base, skip_key=None):
    taken = {r["unnamed"] for r in all_rows() if r["key"] != skip_key}
    if base not in taken:
        return base
    n = 2
    while f"{base} #{n}" in taken:
        n += 1
    return f"{base} #{n}"


def egg_embed(row, viewer_id=None):
    e = discord.Embed(title=f"🥚 {name_of(row)}", color=0xC8B27A,
                      description="*A speckled egg resting in warm moss at the roots of the Hist.*")
    e.add_field(name="Parents", value=row["parents"], inline=False)
    e.add_field(name="Laid", value=f"<t:{int(row['laid_at'])}:f>", inline=True)
    e.add_field(name="Hatches", value=f"<t:{int(row['hatch_at'])}:f>\n({countdown(row['hatch_at'])})",
                inline=True)
    e.add_field(name="Boy or girl?",
                value="🤫 A surprise!" if row["surprise"] else f"The Tree-Minders say it's a {row['sex']}.",
                inline=False)
    e.add_field(name="Warmth from the tribe", value=f"🔥 Warmed {row['warmth']} time{'' if row['warmth'] == 1 else 's'}", inline=False)
    if viewer_id is not None:
        mine = db.execute("SELECT count FROM egg_warmth WHERE user_id=? AND key=?",
                          (viewer_id, row["key"])).fetchone()
        e.set_footer(text=f"You've warmed it {mine['count'] if mine else 0} times  •  Use /warmegg")
    return e


def egg_phase(row, now=None):
    now = now or time.time()
    left = row["hatch_at"] - now
    total = max(1, row["hatch_at"] - row["laid_at"])
    frac = (now - row["laid_at"]) / total
    if left < 6 * 3600:
        return "final"
    if frac < 1 / 3:
        return "early"
    if frac < 0.75:
        return "middle"
    return "late"


def egg_moments_due():
    """Progress updates for eggs (quarter, half, three-quarters, the day before)."""
    now = time.time()
    msgs = []
    for row in db.execute("SELECT * FROM hatchlings WHERE hatch_at > 0").fetchall():
        total = row["hatch_at"] - row["laid_at"]
        frac = (now - row["laid_at"]) / max(1, total)
        stage = row["egg_stage"] or 0
        new_stage, msg = stage, None
        for i, (threshold, text) in enumerate(EGG_MOMENTS, start=1):
            if frac >= threshold and stage < i:
                new_stage = i
                msg = text
        hint = random.choice(EGG_HINTS[row["personality"]])
        if msg:
            msg = fmt(msg.replace("{hint}", hint), row)
        elif (stage < 4 and total > 2 * 86400 and row["hatch_at"] - now <= 86400):
            new_stage, msg = 4, fmt(EGG_TOMORROW, row)
        if msg:
            db.execute("UPDATE hatchlings SET egg_stage=? WHERE key=?", (new_stage, row["key"]))
            db.commit()
            msgs.append(msg)
    return msgs


def hatch_due():
    """Hatch every egg whose time has come. Returns the announcements."""
    now = time.time()
    msgs = []
    for row in db.execute("SELECT * FROM hatchlings WHERE hatch_at > 0 AND hatch_at <= ?", (now,)).fetchall():
        key = row["key"]
        label = row["unnamed"]
        if label.endswith(" egg") or " egg #" in label:
            label = unique_label(f"{possessive(row['parents'])} {row['sex']}", skip_key=key)
        head_start = min(row["warmth"] or 0, WARMTH_HEAD_START_CAP)
        db.execute("UPDATE hatchlings SET hatch_at=0, hatched=?, last_tick=?, fullness=70, energy=80, "
                   "joy=?, unnamed=?, care=care+? WHERE key=?",
                   (now, now, 90 if head_start >= 20 else 75, label, head_start, key))
        db.commit()
        new = raw(key)
        p = persona(new)
        warmers = db.execute("SELECT user_id FROM egg_warmth WHERE key=? ORDER BY count DESC LIMIT 3",
                             (key,)).fetchall()
        msg = (f"🐣 **An egg has hatched!** The egg of {row['parents']} cracks open, and out tumbles "
               f"a tiny **{row['sex']}**!\n" +
               fmt("{They} looks around, blinks, and lets out a squeaky little chirp. "
                   "The Tree-Minders say {they} seems to be a little *" + p["label"] + "* sort.", new))
        if warmers:
            names = ", ".join(f"<@{w['user_id']}>" for w in warmers)
            msg += fmt("\n🤍 The first faces {they} sees are the ones who kept {them} warm: ", new) + names + "."
        if head_start >= 20:
            msg += fmt("\n🔥 The tribe warmed this egg so much that {they} came out extra happy and strong!", new)
        msg += f"\nSay hello to **{name_of(new)}** with `/cuddle`! (Elders can give them a name with `/namehatchling`.)"
        msgs.append(msg)
    return msgs


async def announce_hatches():
    msgs = egg_moments_due() + hatch_due()
    if not msgs:
        return
    channel_id = get_setting("channel_id")
    channel = client.get_channel(int(channel_id)) if channel_id else None
    if channel:
        for m in msgs:
            await channel.send(m)


async def egg_autocomplete(inter: discord.Interaction, current: str):
    return [app_commands.Choice(name=name_of(r)[:100], value=r["key"]) for r in all_rows()
            if is_egg(r) and current.lower() in name_of(r).lower()][:25]


@tree.command(name="layegg", description="(Elders) A new egg is laid in the nursery")
@app_commands.describe(parents="Who laid it, e.g. Vee-Sei & Kal-Shein",
                       days="Days until it hatches (default 30, about a month)", hours="Extra hours until it hatches",
                       sex="Boy, girl, or a surprise", personality="Pick one, or let it be a surprise")
@app_commands.choices(
    sex=[app_commands.Choice(name="Surprise!", value="surprise"),
         app_commands.Choice(name="Boy", value="boy"),
         app_commands.Choice(name="Girl", value="girl")],
    personality=[app_commands.Choice(name="Surprise!", value="surprise")] +
                [app_commands.Choice(name=v["label"], value=k) for k, v in PERSONALITIES.items()])
async def layegg(inter: discord.Interaction, parents: str,
                 days: app_commands.Range[int, 0, 60] = 30, hours: app_commands.Range[int, 0, 23] = 0,
                 sex: app_commands.Choice[str] = None, personality: app_commands.Choice[str] = None):
    if not is_elder(inter.user):
        return await inter.response.send_message(f"Only the {ELDER_ROLE}s can do that.", ephemeral=True)
    if days == 0 and hours == 0:
        return await inter.response.send_message("Give it at least an hour to hatch!", ephemeral=True)
    parents = parents.strip()[:80]
    surprise = sex is None or sex.value == "surprise"
    chosen_sex = random.choice(["boy", "girl"]) if surprise else sex.value
    pers = (random.choice(list(PERSONALITIES)) if personality is None or personality.value == "surprise"
            else personality.value)
    now = time.time()
    hatch_at = now + days * 86400 + hours * 3600
    key = f"egg_{int(now)}_{random.randint(100, 999)}"
    label = unique_label(f"{possessive(parents)} egg")
    db.execute("INSERT INTO hatchlings(key, name, fullness, energy, joy, last_tick, hatched, sex, parents, "
               "unnamed, personality, hatch_at, laid_at, surprise) "
               "VALUES (?, NULL, 70, 80, 75, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
               (key, now, hatch_at, chosen_sex, parents, label, pers, hatch_at, now, int(surprise)))
    db.commit()
    hint = "" if surprise else f" The Tree-Minders say it's a **{chosen_sex}**."
    await inter.response.send_message(
        f"🥚 **A new egg has been laid!** {parents} have a speckled little egg resting in the warm moss "
        f"by the Hist.{hint}\n⏳ It will hatch {countdown(hatch_at)} (<t:{int(hatch_at)}:f>).\n"
        f"Help keep it cozy with `/warmegg`. The ones who warm it most will be the first faces it sees!")


@tree.command(name="warmegg", description="Keep an egg warm until it hatches")
@app_commands.describe(egg="Which egg")
@app_commands.autocomplete(egg=egg_autocomplete)
async def warmegg(inter: discord.Interaction, egg: str):
    await announce_hatches()
    key = resolve(egg)
    row = raw(key) if key else None
    if not row:
        return await inter.response.send_message("I couldn't find that egg.", ephemeral=True)
    if not is_egg(row):
        return await inter.response.send_message(
            f"{name_of(row)} has already hatched! Try `/cuddle` instead.", ephemeral=True)
    left = cooldown_left(inter.user.id, key, "warm")
    if left:
        return await inter.response.send_message(
            f"You just warmed that egg. Try again in {left // 60 + 1} min.", ephemeral=True)
    set_cooldown(inter.user.id, key, "warm")
    db.execute("UPDATE hatchlings SET warmth = COALESCE(warmth, 0) + 1 WHERE key=?", (key,))
    db.execute("INSERT INTO egg_warmth(user_id, key, count) VALUES (?, ?, 1) "
               "ON CONFLICT(user_id, key) DO UPDATE SET count = count + 1", (inter.user.id, key))
    db.commit()
    row = raw(key)
    current = bond_of(inter.user.id, key)
    gain = max(0, min(2, EGG_WARMTH_CAP - current))
    if gain:
        db.execute("INSERT INTO bonds(user_id, key, points) VALUES (?, ?, ?) "
                   "ON CONFLICT(user_id, key) DO UPDATE SET points = points + ?", (inter.user.id, key, gain, gain))
        db.commit()
    line = fmt(random.choice(WARM_LINES[egg_phase(row)]), row, inter.user.display_name)
    await inter.response.send_message(
        f"{line}\n⏳ Hatches {countdown(row['hatch_at'])}  •  🔥 The tribe has warmed it "
        f"{row['warmth']} time{'' if row['warmth'] == 1 else 's'}.")


@tree.command(name="cancelegg", description="(Elders) Remove an egg that was laid by mistake")
@app_commands.describe(egg="Which egg")
@app_commands.autocomplete(egg=egg_autocomplete)
async def cancelegg(inter: discord.Interaction, egg: str):
    if not is_elder(inter.user):
        return await inter.response.send_message(f"Only the {ELDER_ROLE}s can do that.", ephemeral=True)
    key = resolve(egg)
    row = raw(key) if key else None
    if not row or not is_egg(row):
        return await inter.response.send_message("I couldn't find that egg (hatched ones can't be removed).",
                                                 ephemeral=True)
    for table in ("hatchlings", "bonds", "cooldowns", "egg_warmth"):
        db.execute(f"DELETE FROM {table} WHERE key=?", (key,))
    db.commit()
    await inter.response.send_message(f"Removed {name_of(row)}.", ephemeral=True)


@tasks.loop(minutes=1)
async def hatch_watch():
    await announce_hatches()


@hatch_watch.before_loop
async def before_hatch_watch():
    await client.wait_until_ready()


# ---------------------------------------------------------------- the living nursery
@tasks.loop(minutes=LOOP_MINUTES)
async def nursery_life():
    channel_id = get_setting("channel_id")
    channel = client.get_channel(int(channel_id)) if channel_id else None
    now = time.time()
    for h in all_rows():
        if is_egg(h):
            continue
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
        hist_chance = HIST_EVENT_CHANCE * (3 if row["personality"] == "dreamer" else 1)
        if random.random() < hist_chance:
            adjust(h["key"], hist=1, joy=20)
            grew = add_care(h["key"], 10)
            await channel.send(fmt(random.choice(HIST_LINES), row) + grew)
        elif random.random() < IDLE_EVENT_CHANCE:
            line = pick_fresh(persona(row)["idle"] + GENERIC_IDLE)
            await channel.send(fmt(line, row))
    # sometimes two hatchlings get up to something together
    if channel is not None and random.random() < PAIR_EVENT_CHANCE:
        awake = [r for r in all_rows() if not is_egg(r) and not is_asleep(r)]
        if len(awake) >= 2:
            a, b = random.sample(awake, 2)
            line = pick_fresh(PAIR_EVENTS)
            await channel.send("🦎 " + line.format(a=f"**{name_of(a)}**", b=f"**{name_of(b)}**"))


def pick_fresh(pool):
    """Pick a random moment that hasn't been used recently."""
    try:
        recent = json.loads(get_setting("recent_moments") or "[]")
    except ValueError:
        recent = []
    fresh = [line for line in pool if line not in recent] or pool
    line = random.choice(fresh)
    recent = (recent + [line])[-NO_REPEAT_WINDOW:]
    set_setting("recent_moments", json.dumps(recent))
    return line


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
    if not hatch_watch.is_running():
        hatch_watch.start()
    print(f"Nursery is open as {client.user}")


init_db()

if __name__ == "__main__":
    if not TOKEN:
        raise SystemExit("Set the DISCORD_TOKEN environment variable first (see SETUP.md).")
    client.run(TOKEN)
