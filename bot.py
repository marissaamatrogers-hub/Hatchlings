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
from datetime import datetime
from zoneinfo import ZoneInfo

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
EGG_VISIT_CHANCE = 0.03        # per loop, while there are eggs: a hatchling visits one (~2 a day)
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

# ---------------------------------------------------------------- exploring
EXPLORE_HOURS = 2              # how long an adventure lasts
MAX_EXPLORING = 2              # how many hatchlings can be out exploring at the same time
EXPLORE_MIN_ENERGY = 30        # hatchlings need this much energy (and food) to go
EXPLORE_MIN_FULLNESS = 25
RARE_FIND_CHANCE = 0.10
MISHAP_CHANCE = 0.20

EXPLORE_PLACES = {
    "river": dict(
        label="the river shallows", emoji="🌊", skill="swimming",
        finds=["a smooth river stone with a hole right through it", "a bright blue kingfisher feather",
               "a snail shell that whistles when you blow into it", "a piece of driftwood shaped like a fish",
               "a perfectly round white pebble", "a curly freshwater shell"],
        rares=["a shimmering pearl from a river clam", "a very old Imperial coin, green with age"],
        mishap="fell in the river. Twice. Came back soaked from snout to tail and absolutely thrilled about it.",
        flavor={
            "bold": "{n} tried to fight a fish. Then a bigger fish. Then, briefly, the river itself.",
            "wanderer": "{n} followed the river around three bends before {m} finally caught up.",
            "greedy": "{n} tried to eat every fish in the shallows. {m} counted at least four successes.",
            "dreamer": "{n} sat at the water's edge watching the light dance, and named every single ripple.",
        }),
    "ruins": dict(
        label="the old Xanmeer ruins", emoji="🏛️", skill="climbing",
        finds=["a chipped little carving of an Argonian face", "a bead of old blue glass",
               "a flat stone carved with a spiral", "a moss-covered clay tile",
               "a tiny stone frog that fits in one claw", "a stub of an ancient candle"],
        rares=["a small jade figurine of a tree", "a carved stone covered in old Jel glyphs nobody can read"],
        mishap="got stuck in a crack between two old stones and had to be pulled out by the tail. No harm done, just a lot of dignity lost.",
        flavor={
            "bold": "{n} roared into every dark doorway to scare out any monsters. None came out. {They} takes full credit.",
            "wanderer": "{n} squeezed into every crack and scaled every crumbling wall in the whole ruin.",
            "greedy": "{n} spent most of the trip checking under the old stones for snacks, and found a few.",
            "dreamer": "{n} traced the old carvings with one tiny claw, whispering to them as if they could hear.",
        }),
    "reeds": dict(
        label="the tall reeds", emoji="🌾", skill="hunting",
        finds=["a dragonfly wing that shines like glass", "an empty bird's egg (already hatched!)",
               "a reed whistle that only plays one note", "a long grey heron feather",
               "a woven bird's nest bigger than {their} own head", "a fuzzy cattail"],
        rares=["a wamasu scale that crackles faintly when touched", "a hunter's lost arrow with beautiful fletching"],
        mishap="got completely lost in the reeds for a while and popped out somewhere totally unexpected, very pleased with {them}self.",
        flavor={
            "bold": "{n} stalked through the reeds on tiny silent claws, pouncing on anything that moved.",
            "wanderer": "{n} vanished into the reeds for an hour and came back from a completely different direction.",
            "greedy": "{n} munched on reed shoots the whole way there and back, and burped proudly at the end.",
            "dreamer": "{n} listened to the wind moving through the reeds for a long, long time, swaying along with it.",
        }),
    "grove": dict(
        label="the Hist grove", emoji="🌳", skill="jel",
        finds=["a drop of hardened Hist sap, still warm to the touch", "a perfect fallen Hist leaf",
               "a seed pod that rattles when shaken", "a pebble that seems to hum",
               "a curl of soft bark", "a glowing bit of moss"],
        rares=["a tiny Hist sapling in a clump of earth", "a piece of amber with a firefly sealed inside"],
        mishap="curled up among the roots and fell asleep, and dreamed the whole time. {They} woke up smiling and won't say what about.",
        flavor={
            "bold": "{n} stood guard at the Hist's roots the whole time, glaring at every passing beetle.",
            "wanderer": "{n} climbed higher into the Hist's branches than anyone has ever seen a hatchling climb.",
            "greedy": "{n} licked a bit of Hist sap, made a very surprised face, then licked it again.",
            "dreamer": "{n} pressed {their} cheek against the Hist's bark and hummed back at it.",
        }),
}
GROVE_HIST_CHANCE = 0.20

# Festival-only adventure spot. Everything found here is a limited edition, stamped with the year.
EXPLORE_PLACES["feast"] = dict(
    label="the Fish Boon feast grounds", emoji="🏮", skill=None,   # None = a random skill each trip
    festival_only=True, rare_chance=0.15,
    finds=["a tiny paper lantern painted with fish", "a festival ribbon in bright New Life colors",
           "a candied marsh-berry on a stick (only slightly licked)", "a little carved fish ornament from the feast tree",
           "a snow-white shell from the festival altar", "a bell made from a hollow reed that rings like rain",
           "a festival mask shaped like a smiling mudcrab", "a pinch of glittering lantern dust wrapped in a leaf"],
    rares=["a golden Fish Boon scale charm, blessed by the Tree-Minders",
           "a glass lantern that still glows, all on its own",
           "the lucky wishbone from the great feast fish"],
    mishap="ate so many festival treats that {they} had to be carried home, sticky, sleepy and completely blissful.",
    flavor={
        "bold": "{n} challenged the biggest fish on the feast table to a staring contest, and won.",
        "wanderer": "{n} explored every single lantern stall and somehow ended up on the musicians' stage.",
        "greedy": "{n} visited every food stall on the feast grounds. Twice. {They} has no regrets.",
        "dreamer": "{n} watched the floating lanterns drift over the water, eyes shining, for a very long time.",
    })


# ---------------------------------------------------------------- greetings
# /greet builds a hello from: your bond level + their personality, one memory from your
# history together, and how they're feeling right now. {m} = you, {n} = the hatchling.
GREET_OPENERS = {
    "new": {
        "any": ["{n} peers at {m} from a safe distance, head tilted to one side.",
                "{n} sniffs the air in {m}'s direction, curious but careful."],
        "bold": ["{n} puffs up and hisses at {m}, very bravely. Then peeks to see if it worked."],
        "wanderer": ["{n} circles {m} twice, inspecting {m} from every possible angle."],
        "greedy": ["{n} checks {m}'s claws for food. Finding none, {they} looks politely disappointed."],
        "dreamer": ["{n} hides behind a basket and peeks out at {m} with one big eye."],
    },
    "Familiar Face": {
        "any": ["{n} chirps a little hello at {m}.",
                "{n} recognizes {m} and gives a small, happy tail-wag."],
        "bold": ["{n} headbutts {m}'s shin. That's a greeting, apparently."],
        "wanderer": ["{n} pops out from somewhere completely unexpected to say hi to {m}."],
        "greedy": ["{n} chirps hello to {m}, then hopefully sniffs {m}'s pockets."],
        "dreamer": ["{n} gives {m} a tiny, shy wave from behind the reeds."],
    },
    "Trusted Scale": {
        "any": ["{n} scampers over and bumps {their} head against {m}'s leg.",
                "{n} squeaks happily and climbs right into {m}'s lap."],
        "bold": ["{n} drags {m} over to show off the stick {they} has been 'fighting' all morning."],
        "wanderer": ["{n} tugs on {m}'s claw, clearly wanting to show {m} something just over there."],
        "greedy": ["{n} offers {m} a slightly chewed grub as a welcome gift."],
        "dreamer": ["{n} quietly sits down right next to {m}, leaning in just a little."],
    },
    "Root-Friend": {
        "any": ["{n} spots {m} from across camp and comes running, tail going a mile a minute.",
                "{n} launches {them}self at {m} with a delighted squeal."],
        "bold": ["{n} declares {m} {their} official battle partner and demands a wrestling match."],
        "wanderer": ["{n} has saved {m} a spot in {their} secret hollow log, and wants to show {m} right now."],
        "greedy": ["{n} saved {m} the best bite of {their} breakfast. Mostly. There's a nibble missing."],
        "dreamer": ["{n} hums the little tune {they} made up, the one that's just for {m}."],
    },
    "Heart-Kin": {
        "any": ["{n} lights up the moment {m} arrives and presses {their} forehead to {m}'s.",
                "{n} wraps {their} whole tiny self around {m}'s arm and refuses to let go."],
        "bold": ["{n} plants {them}self in front of {m} and glares at the whole world, standing guard."],
        "wanderer": ["{n} toddles off, looks back to make sure {m} is following, and only then keeps going."],
        "greedy": ["{n} shares {their} whole snack with {m} without even being asked. This is true love."],
        "dreamer": ["{n} takes {m}'s claw and leads {m} to the Hist, to sit together in the quiet."],
    },
}
GREET_FAVORITES = {   # used when you've done one thing with them a lot
    "feed": "{They} checks {m}'s claws for {food}, since {m} is the one who always brings some.",
    "play": "{They} is already bouncing, waiting for {m} to start {game} like always.",
    "teach": "{They} proudly shows {m} {their} {skill}, all the things {m} has been teaching {them}.",
    "cuddle": "{They} holds up {their} tiny arms. {m} knows exactly what that means.",
    "nap": "{They} gives a big pointed yawn. {m} is, after all, the official tucker-inner.",
    "explore": "{They} keeps tugging toward the edge of camp, ready for another adventure with {m}.",
}
GREET_ABSENT = {      # when you haven't visited in a while
    "low": "{They} blinks at {m}, like {they} isn't quite sure {they} remembers {m}.",
    "mid": "{They} gasps and runs to {m}, like it's been forever. (It has been {days} days.)",
    "high": "{They} chitters at {m} for being gone {days} whole days, then forgives {m} completely.",
    "heart": "Word around camp is that {they} waited by the edge of the village for {m} every evening.",
}
GREET_SOON = "{They} gives {m} a look that says 'oh, you're back already? Good.'"
GREET_TREASURE = "{They} digs out {item} and shows it to {m}, the treasure {they} and {m} found together at {place}."
GREET_TOP = "Out of everyone in the tribe, nobody makes {them} light up quite like {m} does."
GREET_EGG = "{They} sniffs {m} carefully, and seems to remember {m}'s warmth from before {they} even hatched."
GREET_MOOD = {
    "fullness": "Then {their} tummy growls loudly. Very loudly. Directly at {m}.",
    "energy": "Halfway through, {they} yawns so big {they} nearly falls over.",
    "joy": "{They} seems a little lonely today, and stays close to {m} for a long while.",
}


# ---------------------------------------------------------------- parents
# When a hatchling's Mama or Papa (linked with /setparent) uses a command, they react differently.
# {p} = "Mama" or "Papa", {m} = the parent's Discord name, {n} = the hatchling.
PARENT_LINES = {
    "feed": [
        "🍖 {n} spots {m} coming with food and squeals \"{p}!\" before the bowl even touches the ground.",
        "🍖 {m} feeds {n} one bite at a time. {They} eats every last bit, because {p} brought it.",
        "🍖 {n} climbs right into {m}'s lap to eat, the way only {p}'s little one gets to.",
    ],
    "play": [
        "🎲 {n} plays with {p} and laughs so hard {they} gets the hiccups. Nobody plays like {p}.",
        "🎲 \"{p}, watch!\" {n} shows {m} {their} very best move, then checks {m}'s face to make sure {p} saw.",
        "🎲 {m} lets {n} win. {n} knows. {n} doesn't care. {They} beat {p}!",
    ],
    "nap": [
        "💤 {m} tucks {n} in and hums the old family lullaby. {They} mumbles \"{p}...\" and is asleep before the second verse.",
        "💤 {n} refuses to sleep unless {p} stays. {m} stays. {They} is asleep in seconds, holding {m}'s claw.",
        "💤 {n} curls up on {m}'s chest, rising and falling with {p}'s breathing, and drifts right off.",
    ],
    "teach": [
        "📜 {n} watches {p} very, very carefully and copies everything {m} does. Like {p}, like hatchling.",
        "📜 {n} gets it wrong, looks up at {m}, tries again, and gets it right. \"{p}! {p}! I did it!\"",
        "📜 {m} shows {n} the same way {m} was once shown. {n} soaks up every word {p} says.",
    ],
    "cuddle": [
        "🤍 {n} runs to {m} with {their} arms up: \"{p}!\" {m} scoops {them} up and {they} melts right in.",
        "🤍 {n} tucks {their} head under {m}'s chin, right where {they} fits best. Home.",
        "🤍 {n} wraps {their} tail all the way around {p}'s arm and refuses to be put down. Ever.",
    ],
    "cuddle_asleep": [
        "🤍 {m} curls up beside sleeping {n}. Even asleep, {they} reaches out and finds {p}'s claw.",
    ],
    "warm": [
        "🥚 {m} holds {n} close. Inside, something settles, as if it already knows {p}'s heartbeat.",
        "🥚 {m} whispers to {n} that {p} is right here. The egg gives the tiniest wobble.",
        "🥚 {m} curls up around {n} for the whole evening, the way only {p} can.",
    ],
    "explore": [
        "{n} holds {p}'s claw tight and marches off with {m} to {place}, chattering the whole way.",
        "{n} rides on {p}'s shoulders all the way to {place}, pointing at absolutely everything.",
    ],
    "explore_back": [
        "💞 {They} held {p}'s claw the whole way home.",
        "💞 {They} fell asleep on {p}'s back on the walk home, still clutching the treasure.",
    ],
}
PARENT_GREET = {
    "any": ["👋 {n} spots {m} and comes running as fast as {their} little legs will go: \"{p}! {p}! {p}!\""],
    "bold": ["👋 {n} charges at {m} with a battle squeal, crashes into {p}'s legs and declares {p} defeated. Then hugs {p}'s leg."],
    "wanderer": ["👋 {n} pops out of nowhere and grabs {m}'s claw: \"{p}, come see! Come see!\""],
    "greedy": ["👋 {n} runs to {p} and, for once, doesn't even check for snacks first. (Then {they} checks.)"],
    "dreamer": ["👋 {n}, who hides from almost everyone, runs straight out from behind the basket and into {p}'s arms."],
}


# ---------------------------------------------------------------- festival
# The Fish Boon & New Life Festival comes back every year between these dates (Central time).
FESTIVAL_NAME = "Fish Boon & New Life Festival"
FESTIVAL_START = (12, 11)      # (month, day)
FESTIVAL_END = (1, 6)          # last day of the festival
FESTIVAL_TZ = "America/Chicago"
FESTIVAL_GIFT_BOND = 3

# Gifts by bond level and personality. {m} = the member, {n} = the hatchling.
GIFTS = {
    "new": {
        "any": ["{n} shyly drops **a smooth festival pebble** at {m}'s feet, then scurries off.",
                "{n} hands {m} **a single reed, only slightly chewed**. It's the thought that counts."],
        "bold": ["{n} marches up and presents {m} with **a mudcrab claw {they} 'won in battle'**."],
        "wanderer": ["{n} gives {m} **a leaf from the far side of camp**, which {they} insists is very rare."],
        "greedy": ["{n} gives {m} **half a marsh-berry**. The other half has already been eaten."],
        "dreamer": ["{n} leaves **a tiny flower** on a rock near {m}, then watches from behind a basket to see if {m} likes it."],
    },
    "Familiar Face": {
        "any": ["{n} proudly gives {m} **a lopsided reed bracelet** in festival colors.",
                "{n} gives {m} **a snail shell polished to a shine** (with spit, mostly)."],
        "bold": ["{n} presents {m} with **{their} very first lost tooth**, with great ceremony."],
        "wanderer": ["{n} gives {m} **a scrap of bark with a map scratched on it**, leading to {their} favorite hiding spot."],
        "greedy": ["{n} gives {m} **a fish cake from the festival feast**, with only one bite missing."],
        "dreamer": ["{n} slips **a pressed flower** into {m}'s pocket when {m} isn't looking."],
    },
    "Trusted Scale": {
        "any": ["{n} gives {m} **a little wreath of swamp moss and berries** for {m}'s door.",
                "{n} gives {m} **a wooden fish** {they} 'carved' (mostly chewed) into shape for Fish Boon."],
        "bold": ["{n} gives {m} **a stick sword**, so {m} can protect the tribe too."],
        "wanderer": ["{n} gives {m} **the shiniest pebble in {their} whole secret collection**."],
        "greedy": ["{n} gives {m} **a whole festival fish**, all for {m}. {They} only stares at it a little."],
        "dreamer": ["{n}'s gift for {m} is **a little song**, hummed very quietly beside {m} at the festival fire."],
    },
    "Root-Friend": {
        "any": ["{n} gives {m} **a woven reed basket**, a little crooked and absolutely perfect.",
                "{n} gives {m} **a painted shell** with a smudgy picture of the two of them together."],
        "bold": ["{n} gives {m} **{their} lucky battle stone**, the one {they} never lets anyone else touch."],
        "wanderer": ["{n}'s gift is **a secret**: {they} leads {m} to a hidden spot by the water and says it's {m}'s now too."],
        "greedy": ["{n} gives {m} **the last festival sweetroll**. {They} had it the whole time. {They} saved it for {m}."],
        "dreamer": ["{n} gives {m} **a drop of Hist sap in a tiny shell**, glowing faintly, gathered at dawn just for {m}."],
    },
    "Heart-Kin": {
        "any": ["{n} gives {m} **a necklace of river pebbles** {they} worked on for days, one wobbly knot at a time.",
                "{n} gives {m} **a bark charm** with {m}'s name scratched into it. Mostly spelled right."],
        "bold": ["{n} gives {m} **{their} first shed scale**, the most precious thing a little warrior owns."],
        "wanderer": ["{n} gives {m} **a map of every place {they} has ever explored**, with {m}'s name beside the best one."],
        "greedy": ["{n} gives {m} **a whole feast**: grubs, berries and a fish {they} gathered all week. {They} didn't eat a single bite of it."],
        "dreamer": ["{n} gives {m} **a Hist leaf that's still green**, pressed flat. {They} says the tree gave it to {them} for {m}."],
    },
}
# Gifts that come from your history together (used instead of the usual gift about half the time)
GIFT_FAVORITES = {
    "feed": "{n} gives {m} **a basket of {food}**, since {m} is always the one bringing {them} some.",
    "play": "{n} gives {m} **a ball of woven reeds**, for playing {game} together.",
    "teach": "{n} gives {m} **a bark note in very wobbly Jel** that says 'thank you for teaching me.'",
    "cuddle": "{n} gives {m} **a cozy moss blanket**, for all the cuddles.",
    "nap": "{n} gives {m} **a little reed pillow**, so {m} can have a nap too.",
    "explore": "{n} gives {m} **a walking stick** for the next adventure. It's exactly {m}'s size. (It is not.)",
}
GIFT_TREASURE = "{n} wraps **{item}** in a lily pad and gives it to {m}, the treasure {they} and {m} found together. For remembering."
GIFT_EGG = "{n} gives {m} **a piece of {their} own eggshell**, from the egg {m} kept warm."
GIFT_PARENT = [
    "{n} has been hiding something behind {their} back all day. It's **a clay handprint**, with a wobbly 'for {p}' scratched beside it.",
    "{n} gives {p} **a drawing of the whole family**: {p}, {them}, and one very large fish.",
    "{n} gives {p} **a garland of festival lilies** {they} wove all by {them}self, for {p} to wear to the feast.",
]

# Festival moments in the nursery channel while the festival is on
FESTIVAL_IDLE = [
    "{n} is helping hang lanterns for the New Life Festival, mostly by getting tangled in the string.",
    "{n} somehow carried a fish twice {their} size to the Fish Boon feast table. Nobody knows how.",
    "{n} is wearing a tiny festival wreath and absolutely will not take it off.",
    "{n} snuck a taste of the festival stew and is now very warm and very happy.",
    "{n} has been practicing the Fish Boon blessing, but keeps saying 'fish' too many times.",
    "{n} is tying festive ribbons on everyone's tails. Everyone's. Whether they want one or not.",
    "{n} found the pile of festival gifts and has been 'guarding' it all morning.",
    "{n} tried to stay up for the New Life celebration and fell asleep in a pile of festival moss.",
    "{n} is wrapping a present in a lily pad. It is a rock. {They} is very excited about it.",
    "{n} hung a tiny dried fish on the Hist as a decoration. The Tree-Minders have decided to allow it.",
]
FESTIVAL_PAIRS = [
    "{a} and {b} are decorating the Hist's lowest roots with glowing moss for the New Life Festival.",
    "{a} and {b} tried to carry the big Fish Boon fish together and ended up mostly wearing it.",
    "{a} and {b} are giving each other their festival presents. Both of them made the other a pebble. Both are thrilled.",
    "{a} and {b} are singing a festival song together. They know different words. They are singing both.",
]
FESTIVAL_KICKOFF = (
    "🎁🐟 **The {name} has begun!** 🐟🎁\n"
    "Lanterns are up, the feast fish is on the fire, and the hatchlings have been *very* busy and *very* secretive. "
    "Each of them has made a little present for everyone in the tribe.\n"
    "Use `/festivalgift` to see what each hatchling made for you, and `/mygifts` to see your collection. "
    "*For tree and tribe, and a full belly for all!*"
)


# A hatchling visits an egg. {n} = the hatchling, {e} = the egg. Each visit adds 1 warmth to the egg.
EGG_VISITS = {
    "any": [
        "{n} tapped on {e}'s shell. Tap. Tap. Then waited very patiently for an answer.",
        "{n} fell asleep curled all the way around {e}, keeping it nice and warm.",
        "{n} is drawing pictures in the mud next to {e}, so it'll have something to look at when it hatches.",
        "{n} introduced {e} to every single frog in the pond, one at a time.",
        "{n} tucked an extra bit of moss around {e} and patted it down very carefully.",
        "{n} is sitting next to {e}, explaining the rules of tail-tag. Very slowly. Twice.",
    ],
    "bold": [
        "{n} has made {them}self the official guard of {e}, and hisses at anyone who walks too close. Including the Tree-Minders.",
        "{n} is telling {e} all about the mudcrab {they} 'defeated' today. The egg is a very good listener.",
    ],
    "wanderer": [
        "{n} brought {e} a shiny pebble, a feather and a snail, and lined them all up around it 'so it has things to look at.'",
        "{n} rolled {e} one tiny inch to the left to 'show it the view.' A Tree-Minder quietly rolled it back.",
    ],
    "greedy": [
        "{n} left half a grub next to {e}, just in case whoever's inside gets hungry.",
        "{n} sniffed {e} very thoroughly and decided it is not food. {They} seems relieved, and maybe a tiny bit disappointed.",
    ],
    "dreamer": [
        "{n} curled up beside {e} and is humming to it, very softly.",
        "{n} pressed {their} ear to {e} for a long time, then whispered, \"they're dreaming.\"",
    ],
    "close": [   # the egg is in its last stretch before hatching
        "{n} felt {e} wobble and squeaked so loud that half the camp came running.",
        "{n} heard tapping from inside {e} and is tapping back. They're having a whole conversation.",
        "{n} has refused to leave {e}'s side all day. Something is about to happen, and {they} doesn't want to miss it.",
    ],
    "foundling": [
        "{n} doesn't know where {e} came from, so {they} is telling it all about the tribe so it won't feel lost.",
        "{n} gave {e} one of {their} very own treasures, so it'll have something from its new family.",
    ],
    "sibling": [   # the egg has the same parents as the hatchling. {sib} = "little brother", etc.
        "{n} keeps telling everyone who walks by that {e} is {their} {sib}.",
        "{n} is showing {e} how to be a big sibling. Lesson one: always share. (Mostly.)",
        "{n} has picked out the perfect spot in the family nest for {e}. Right next to {them}, obviously.",
    ],
    "half_sibling": [   # the egg shares one parent with the hatchling. {shared} = that parent
        "{n} keeps telling everyone that {e} is {their} {sib}. \"Same {shared}!\"",
        "{n} is very seriously explaining to {e} which of {their} toys {they} will share. It's a short list, but it's a start.",
        "{n} told {e} all about {shared}, so it'll know who {shared} is the moment it hatches.",
    ],
}

# Two related hatchlings together. {a} and {b} are the hatchlings, {shared} = a parent they share.
SIBLING_PAIRS = [
    "{a} and {b} are squabbling over a shiny pebble the way only siblings can. Five minutes later, they're sharing it.",
    "Someone teased {b}, and {a} puffed right up and chased them off. Nobody messes with {a}'s family.",
    "{a} and {b} fell asleep back to back in the family nest, tails all tangled together.",
    "{a} is copying everything {b} does. {b} is pretending to be annoyed, but is secretly delighted.",
    "{a} and {b} are whispering secrets that nobody else in the whole tribe is allowed to hear.",
    "{a} shared the last berry with {b} without even being asked. That's family.",
]
FULL_SIBLING_PAIRS = [
    "{a} and {b} make the exact same scrunched-up face when they're grumpy. The whole camp has noticed.",
    "{a} and {b} are both trying to sit in the same lap at the same time. Neither will give up.",
]
HALF_SIBLING_PAIRS = [
    "{a} and {b} figured out they have the same {shared}, and have been comparing tails to see if they match. (They kind of do.)",
    "{a} is teaching {b} the family's secret handshake, which {a} made up this morning.",
]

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

# ---------------------------------------------------------------- more personalities
# Each new personality: core info + random moments, egg clues, exploring stories and greetings.
NEW_PERSONALITIES = {
    "clumsy": dict(
        label="Clumsy sweetheart",
        desc="Trips over everything, including {their} own tail, and is always cheerful about it.",
        hunger=1.0, boredom=1.0, tiredness=1.1,
        food="berries", game="splash", skill="climbing",
        food_line="{n} gets marsh-berry juice on {their} snout, {their} claws, {their} tail and somehow the ceiling. Delighted.",
        game_line="{n} slips, slides, flops into the shallows face-first, and pops up giggling. Best game ever.",
        skill_line="{n} falls off the roots four times, climbs back up five times, and makes it. Everyone cheers.",
        idle=[
            "{n} tripped over a perfectly flat patch of ground and is very confused about it.",
            "{n} walked into a reed, apologized to the reed, then walked into it again.",
            "{n} tried to sit on a log and missed the log entirely.",
            "{n} got {their} own tail stuck under {their} own foot and is now going in circles.",
            "{n} knocked over the berry basket, tripped on a berry, and landed in the rest of the berries. {They} is purple and happy.",
            "{n} tumbled down the little hill on purpose this time, and still somehow fell wrong.",
            "{n} sneezed, tipped over, and decided to just nap where {they} landed.",
            "{n} carried a cup of water all the way across camp without spilling a drop. Then tripped at the finish line.",
        ],
        hints=["It rolls out of the nest so often the Tree-Minders built a little moss wall around it.",
               "It wobbled, bonked into the egg next to it, and seemed very sorry about it."],
        explore={
            "river": "{n} slipped on every single rock in the river shallows and came home soaked and beaming.",
            "ruins": "{n} tripped on an ancient step, rolled down three more, and found {their} favorite spot of the day at the bottom.",
            "reeds": "{n} got tangled in the reeds no fewer than six times and was cheerful about every single one.",
            "grove": "{n} tripped over a Hist root and landed in the softest moss in the whole grove. {They} calls that luck.",
            "feast": "{n} bumped into a lantern stall, knocked over a fish display, and charmed the stall-keeper so much {they} got a free treat.",
        },
        greet=["{n} runs to say hi to {m}, trips on the way, and greets {m}'s feet from the ground instead.",
               "{n} waves at {m} so hard {they} falls over. {They} waves again from the ground.",
               "{n} comes stumbling over and crashes into {m}'s legs. On purpose this time. Mostly.",
               "{n} runs straight to {m} without tripping once. {They} is incredibly proud of this.",
               "{n} grabs {m}'s claw to steady {them}self, and doesn't let go, even after {they} is steady."],
    ),
    "bossy": dict(
        label="Little bossy-claws",
        desc="Tells everyone what to do, including the Elders. A future leader, and {they} knows it.",
        hunger=1.0, boredom=1.2, tiredness=1.0,
        food="fish", game="tag", skill="jel",
        food_line="{n} inspects the fish, nods approvingly, and informs everyone that dinner may now begin.",
        game_line="{n} explains the rules of tail-tag, changes the rules, and wins under the new rules.",
        skill_line="{n} learns the Jel word immediately and spends the rest of the day correcting everyone's pronunciation.",
        idle=[
            "{n} has lined up the other hatchlings and is giving them orders. Nobody is following them.",
            "{n} told a Tree-Minder they were watering the Hist wrong. The Tree-Minder is reconsidering their whole life.",
            "{n} is supervising the cookfire with {their} claws behind {their} back, like a tiny Elder.",
            "{n} announced a mandatory nap time for the whole nursery, then was the first to fall asleep.",
            "{n} reorganized the whole basket shelf and won't tell anyone where anything is now.",
            "{n} called a tribe meeting. It was just {n} and a frog. The frog was outvoted.",
            "{n} is practicing {their} 'serious leader voice' on a mudcrab. The mudcrab is not impressed.",
            "{n} gave everyone in camp a job today. Most of the jobs were 'bring {n} snacks'.",
        ],
        hints=["It's always in the exact middle of the nest, and it pushes the other eggs into a neat little line.",
               "When anyone talks near it, it taps the shell, as if it has opinions about what they said."],
        explore={
            "river": "{n} spent the whole trip telling the fish which way to swim. Some of them listened.",
            "ruins": "{n} declared the old ruins {their} new headquarters and began giving a tour to nobody.",
            "reeds": "{n} led an expedition through the reeds. The expedition was {m}. {n} made {m} walk at the back.",
            "grove": "{n} sat at the Hist's roots and solemnly informed the tree about everything going on in camp.",
            "feast": "{n} helped run the festival by telling every stall-keeper how to do their job better.",
        },
        greet=["{n} looks {m} up and down and says {m} may approach.",
               "{n} gives {m} a short nod. Like a small, scaly Elder. Very official.",
               "{n} puts {m} in charge of carrying {their} things today. It's a great honor.",
               "{n} announces to the whole camp that {m} is {their} second-in-command.",
               "{n} drops all of {their} orders and runs to hug {m}. Leaders need hugs too."],
    ),
    "sleepy": dict(
        label="Sleepy snuggler",
        desc="Can fall asleep anywhere, any time, in any position. Warm, slow and very soft.",
        hunger=0.9, boredom=0.7, tiredness=1.5,
        food="grubs", game="story", skill="swimming",
        food_line="{n} eats the grubs very, very slowly, and falls asleep on the last one.",
        game_line="{n} listens to the whole story with heavy eyes, and is snoring softly by 'happily ever after'.",
        skill_line="{n} floats on {their} back in the water so peacefully that {they} accidentally takes a nap. That counts as swimming.",
        idle=[
            "{n} fell asleep standing up. Again.",
            "{n} yawned so wide that a passing fly nearly went in.",
            "{n} found a warm rock in the sun and has become one with the rock.",
            "{n} fell asleep in the middle of a sentence. The sentence will be finished after the nap.",
            "{n} curled up in a basket of clean laundry and is now part of the laundry.",
            "{n} is pretending to be awake. {Their} eyes are closed. {They} is fooling no one.",
            "{n} dozed off on top of another hatchling, who has decided not to move.",
            "{n} woke up from a nap, stretched, looked around, and went right back to sleep.",
        ],
        hints=["It's always the warmest egg in the nest, and it never, ever wiggles.",
               "Sometimes, if you listen very closely, it sounds like it's snoring."],
        explore={
            "river": "{n} found a sunny rock by the river shallows and napped on it for most of the trip. A lovely day.",
            "ruins": "{n} explored the old ruins very slowly, then curled up in a sunny archway and called it a day.",
            "reeds": "{n} made a little bed in the tall reeds and refused to leave it until it was time to go home.",
            "grove": "{n} fell asleep among the Hist's roots, and the tree seemed to hum a lullaby.",
            "feast": "{n} ate one festival treat, sat by the warm lanterns, and slept through the rest of the feast. Perfectly happy.",
        },
        greet=["{n} opens one eye at {m}, gives a tiny wave, and closes it again.",
               "{n} gives {m} a slow, sleepy smile and a very slow wave.",
               "{n} crawls into {m}'s lap and settles in for a nap. That's {their} way of saying hello.",
               "{n} actually wakes all the way up for {m}. This is extremely rare.",
               "{n} falls asleep holding {m}'s claw, and smiles in {their} sleep the whole time."],
    ),
    "showoff": dict(
        label="Little show-off",
        desc="Always performing, always watching to make sure someone's watching. Loves applause.",
        hunger=1.0, boredom=1.3, tiredness=1.0,
        food="beetles", game="splash", skill="hunting",
        food_line="{n} tosses a beetle in the air and catches it in {their} mouth. Then looks around to make sure everyone saw.",
        game_line="{n} does a spinning cannonball into the shallows and waits, dripping, for {their} applause.",
        skill_line="{n} pounces on the practice grub with a dramatic flip. Completely unnecessary. Absolutely perfect.",
        idle=[
            "{n} is doing tricks for anyone who walks by. And for some who don't.",
            "{n} balanced a pebble on {their} snout for three whole seconds and demands a celebration.",
            "{n} has been practicing a bow all morning. {They} has bowed to everyone. Twice.",
            "{n} climbed onto the highest basket and announced {their} next trick. Then forgot what it was.",
            "{n} 'accidentally' did a cartwheel right in front of the Elders.",
            "{n} is putting on a show for the frogs. The frogs are a tough crowd.",
            "{n} found {their} reflection in the pond and is very pleased with what {they} sees.",
            "{n} juggled two berries, then ate the berries, and took a bow for that too.",
        ],
        hints=["It always wiggles when someone is watching, and stops the moment they look away.",
               "It rocks itself onto the very top of the moss pile, like it wants to be seen."],
        explore={
            "river": "{n} showed off {their} best splashes to every fish in the river shallows. The fish were very impressed. Probably.",
            "ruins": "{n} climbed the tallest crumbling wall in the ruins just to wave at {m} from the top.",
            "reeds": "{n} leapt out of the reeds with a mighty roar every few minutes, just to make sure {m} was still watching.",
            "grove": "{n} performed a little dance for the Hist. The leaves rustled. {They} is counting that as applause.",
            "feast": "{n} joined the festival musicians on stage uninvited and was, honestly, a hit.",
        },
        greet=["{n} spots {m} and immediately does a little trick, just in case {m} is watching.",
               "{n} does a twirl for {m} and then waits for {m} to clap.",
               "{n} has prepared a whole show for {m}. It's three tricks and a bow. Bravo.",
               "{n} tells everyone that {m} is {their} number one fan.",
               "{n} stops showing off for once, and just quietly holds {m}'s claw. That's how you know it's real."],
    ),
    "scaredy": dict(
        label="Nervous little worrier",
        desc="Scared of frogs, thunder, loud noises and {their} own shadow. Braver than {they} thinks.",
        hunger=0.9, boredom=1.0, tiredness=1.1,
        food="berries", game="story", skill="swimming",
        food_line="{n} checks each marsh-berry very carefully for spiders before eating it. All clear. Phew.",
        game_line="{n} hides under a blanket for the scary part of the story, then peeks out to hear the happy ending.",
        skill_line="{n} dips one toe in the water, then two, then the whole tail, and then swims! All by {them}self! Huge.",
        idle=[
            "{n} was startled by a frog. The frog was also startled. They're both hiding now.",
            "{n} heard thunder and is hiding behind the biggest person in camp.",
            "{n} peeked out from under a basket, decided the coast was clear, and then didn't come out anyway.",
            "{n} saw {their} own shadow and squeaked. Then saw it again and squeaked again.",
            "{n} was very brave today and touched a beetle. Then ran away. But {they} touched it!",
            "{n} is following another hatchling very closely, for safety.",
            "{n} stood up to a mudcrab today! It was a very small mudcrab. It still counts.",
            "{n} is holding the edge of someone's tail so {they} won't get lost.",
        ],
        hints=["It jumped when thunder rolled across the swamp, and hasn't wobbled since.",
               "It's tucked itself as deep into the moss as it can possibly go."],
        explore={
            "river": "{n} held {m}'s claw the whole way to the river shallows, then bravely put {their} feet in. Both of them!",
            "ruins": "{n} was scared of every shadow in the old ruins, but {they} went in anyway. That's what bravery is.",
            "reeds": "{n} jumped at every rustle in the reeds, but didn't run away once. {m} is very proud.",
            "grove": "{n} found the Hist grove so peaceful that {they} forgot to be scared of anything at all.",
            "feast": "{n} was nervous about the crowds at the feast, so {m} carried {them} on their shoulders. Best view in the house.",
        },
        greet=["{n} hides behind the nearest basket and watches {m} very nervously.",
               "{n} peeks out at {m}, recognizes {them}, and only hides a little bit.",
               "{n} runs over and ducks behind {m}. That's {their} official safe spot now.",
               "{n} isn't scared at all when {m} is around. {They} even says hello to a frog.",
               "{n} says {m} makes {them} feel brave, then gives {m} the tightest little hug."],
    ),
    "chatterbox": dict(
        label="Little chatterbox",
        desc="Never stops chirping, squeaking or telling stories. Has a lot to say about everything.",
        hunger=1.0, boredom=1.2, tiredness=1.0,
        food="grubs", game="hide", skill="jel",
        food_line="{n} tells everyone what the grubs taste like, between every single bite, with {their} mouth full.",
        game_line="{n} is terrible at hide-and-seek because {they} keeps chatting from {their} hiding spot.",
        skill_line="{n} learns ten new Jel words in one lesson and uses all of them in the same sentence.",
        idle=[
            "{n} has been telling the same story for an hour. It's about a beetle. It's getting longer.",
            "{n} chirped at a bird. The bird chirped back. They've been arguing ever since.",
            "{n} narrated everything {they} did today, out loud, to nobody in particular.",
            "{n} talked in {their} sleep. It was a whole speech. There was a twist at the end.",
            "{n} asked 'why?' forty times in a row. The Elder answering has run out of reasons.",
            "{n} is teaching a mudcrab to talk. Progress is slow.",
            "{n} said something so loudly that the whole pond went quiet. Then kept going.",
            "{n} tried to be quiet for one minute. {They} made it to seven seconds.",
        ],
        hints=["It makes tiny chirping sounds all day long, as if it's already chatting.",
               "If you talk to it, it chirps back. Every single time."],
        explore={
            "river": "{n} told the river shallows every story {they} knows. The river listened very patiently.",
            "ruins": "{n} made up a whole history for the old ruins on the walk, with heroes, a dragon and a very fancy frog.",
            "reeds": "{n} talked so much in the reeds that every bird for a mile knows everything about the tribe now.",
            "grove": "{n} chattered at the Hist the whole time, and every so often the leaves rustled back.",
            "feast": "{n} made friends with every single person at the feast. All of them. Personally.",
        },
        greet=["{n} says hi to {m}, and then keeps talking, and talking, and talking.",
               "{n} tells {m} everything that happened today, in great detail, without taking a breath.",
               "{n} has been saving up a whole list of things to tell {m}. It's a long list.",
               "{n} gets so excited to see {m} that {their} words come out all jumbled together.",
               "{n} goes quiet for once, rests {their} head on {m}, and just says 'missed you.'"],
    ),
    "tidy": dict(
        label="Neat little tidy-scales",
        desc="Organizes everything: pebbles by size, berries by color, hatchlings by height.",
        hunger=1.0, boredom=0.9, tiredness=1.0,
        food="fish", game="story", skill="climbing",
        food_line="{n} eats the fish neatly, from left to right, and leaves a perfectly clean plate.",
        game_line="{n} insists the story be told in the right order, then corrects one detail. Politely.",
        skill_line="{n} climbs the roots in a careful, sensible, perfectly planned route. Ten out of ten.",
        idle=[
            "{n} lined up all {their} pebbles from smallest to biggest. Then from biggest to smallest. Just to check.",
            "{n} swept the whole nursery with a reed broom. Nobody asked. It looks great.",
            "{n} is sorting the berry basket by color and won't let anyone eat any until {they} is done.",
            "{n} folded a blanket very, very neatly and is admiring it.",
            "{n} straightened every reed basket in camp. Some were already straight. Now they're straighter.",
            "{n} got mud on {their} claw, made a face, and washed it four times.",
            "{n} built a perfect little pebble wall around {their} sleeping spot. Do not touch the wall.",
            "{n} is tidying up after the other hatchlings with a long-suffering sigh.",
        ],
        hints=["The moss around it is always perfectly smooth, as if it tidied it itself.",
               "It never rolls out of place, not even an inch, no matter what."],
        explore={
            "river": "{n} arranged the river pebbles into a perfect spiral. It took the whole trip. It was worth it.",
            "ruins": "{n} swept the dust off an ancient carving just so {they} could see it properly.",
            "reeds": "{n} bent the reeds into neat little bundles along the path so nobody would get lost.",
            "grove": "{n} cleared the fallen leaves away from the Hist's roots, very gently, one by one.",
            "feast": "{n} helped tidy up the feast tables, and was honestly better at it than the grown-ups.",
        },
        greet=["{n} looks {m} over, and politely brushes a bit of mud off {m}'s arm.",
               "{n} says hello to {m}, then straightens {m}'s collar.",
               "{n} has saved {m} the tidiest spot in the nursery. It's been dusted.",
               "{n} gives {m} a perfectly folded leaf. It's {their} highest honor.",
               "{n} lets {m} mess up {their} neat little pebble line, and doesn't even mind. That's love."],
    ),
    "prankster": dict(
        label="Little prankster",
        desc="Mischief in scaly form. Hides things, jumps out at people, and giggles about it for hours.",
        hunger=1.1, boredom=1.3, tiredness=1.0,
        food="beetles", game="hide", skill="hunting",
        food_line="{n} eats a beetle, then hides one in someone's bedroll for later. For a prank. Obviously.",
        game_line="{n} is the best at hide-and-seek. {They} hides so well that the seekers give up, then jumps out at them.",
        skill_line="{n} sneaks up on the practice grub silently and pounces. Then sneaks up on the teacher, too.",
        idle=[
            "{n} hid a frog in the Elder's cup. The Elder found out. The frog was fine.",
            "{n} swapped everyone's sleeping mats around, then pretended to be asleep.",
            "{n} jumped out from behind a basket and yelled 'boo!' at a Tree-Minder. Twice.",
            "{n} tied two tribemembers' tails together while they were napping. Gently. It was very funny.",
            "{n} hid the cook's favorite spoon. The cook is looking for it. {n} is helping 'look'.",
            "{n} put a beetle in someone's boot and is now watching from a safe distance.",
            "{n} is giggling at something {they} did earlier. Nobody knows what yet.",
            "{n} 'borrowed' a feather from every single tribemember's hair. Nobody has noticed. Yet.",
        ],
        hints=["Some mornings it's somehow in a different spot than where it was left the night before.",
               "Someone swears it giggled."],
        explore={
            "river": "{n} hid behind a rock in the river shallows and splashed {m} every time {m} walked past.",
            "ruins": "{n} found the perfect echo in the old ruins and spent the whole trip making spooky noises.",
            "reeds": "{n} disappeared in the reeds and kept jumping out at {m}. {m} pretended to be scared every time.",
            "grove": "{n} tried to prank the Hist. The Hist dropped a leaf on {their} head. {They} respects the Hist now.",
            "feast": "{n} snuck a fish into the festival musicians' drum. It was the best song of the night.",
        },
        greet=["{n} pretends not to see {m}, then pounces on {m}'s tail.",
               "{n} jumps out at {m} with a big 'boo!' and then falls over laughing.",
               "{n} has a 'present' for {m}. It's a beetle. In {m}'s pocket. Surprise!",
               "{n} lets {m} in on {their} next prank. That's a big deal. {m} is a partner in crime now.",
               "{n} sneaks up behind {m}... and just gives {m} a big hug. Gotcha."],
    ),
    "cuddlebug": dict(
        label="Clingy little cuddlebug",
        desc="Wants hugs. Needs hugs. Will climb into any lap available. Will climb into some that aren't.",
        hunger=1.0, boredom=1.4, tiredness=0.9,
        food="berries", game="tag", skill="swimming",
        food_line="{n} eats the marsh-berries sitting in {m}'s lap, of course, where food tastes best.",
        game_line="{n} plays tail-tag, but whenever {they} tags someone, {they} turns it into a hug.",
        skill_line="{n} only agrees to swim if someone holds {their} claws. Then {they} swims beautifully. Still holding claws.",
        idle=[
            "{n} hugged a tree. Then a basket. Then a very surprised Tree-Minder.",
            "{n} is following people around with {their} arms up, waiting.",
            "{n} fell asleep wrapped around someone's arm, and they've been stuck there for an hour.",
            "{n} found an empty lap and climbed in. The lap's owner has accepted this.",
            "{n} gave every hatchling in the nursery a hug, then started over from the beginning.",
            "{n} is hugging a pillow and pretending it's a person.",
            "{n} gave a frog a very gentle hug. The frog seemed... fine with it?",
            "{n} wrapped {their} tail around someone's leg and simply refuses to let go.",
        ],
        hints=["It always rolls itself right up against the egg beside it, so they're touching.",
               "It wobbles happily whenever someone picks it up, and goes still when they put it down."],
        explore={
            "river": "{n} rode on {m}'s back the whole way to the river shallows, then hugged a smooth rock for a while.",
            "ruins": "{n} held onto {m}'s tail through the whole old ruins, and gave every statue a hug on the way.",
            "reeds": "{n} insisted on holding {m}'s claw through the tall reeds the entire time. The entire time.",
            "grove": "{n} hugged the Hist. The Hist, somehow, seemed to hug back.",
            "feast": "{n} hugged every single person at the feast. Some of them twice.",
        },
        greet=["{n} wants to hug {m}, but isn't quite sure yet. {They} hugs {m}'s shadow instead.",
               "{n} gives {m} a quick little hug and runs away giggling.",
               "{n} launches into {m}'s arms for a big hug and doesn't let go for a long time.",
               "{n} wraps {them}self around {m}'s arm like a scaly little bracelet.",
               "{n} climbs into {m}'s arms, hugs {m} tight, and says this is {their} favorite place in the whole world."],
    ),
    "collector": dict(
        label="Tiny treasure-hoarder",
        desc="Collects anything shiny, smooth, round or interesting. Has a secret stash somewhere.",
        hunger=1.0, boredom=1.0, tiredness=1.0,
        food="beetles", game="hide", skill="hunting",
        food_line="{n} eats the beetles and keeps the shiniest shell for {their} collection.",
        game_line="{n} hides in the same place every time: right next to {their} secret treasure stash.",
        skill_line="{n} 'hunts' a practice grub, but gets distracted by a shiny pebble halfway there. Still counts.",
        idle=[
            "{n} found a shiny button somewhere and won't tell anyone where.",
            "{n} is counting {their} treasures. {They} has counted them nine times today.",
            "{n} traded a pebble for a slightly shinier pebble and is thrilled with the deal.",
            "{n} has a new secret stash. It's under a basket. Everyone knows. Nobody says anything.",
            "{n} is polishing a snail shell with {their} tail until it gleams.",
            "{n} found a coin, a bead and a key, and has no idea what the key opens. Yet.",
            "{n} is showing off {their} favorite treasure today. It's a very ordinary rock. {They} loves it.",
            "{n} tried to add the moon to {their} collection. It didn't fit in the basket.",
        ],
        hints=["Shiny things keep turning up next to it. Nobody knows how.",
               "When someone wears anything shiny near it, it rocks toward them."],
        explore={
            "river": "{n} came home from the river shallows with {their} cheeks full of pretty pebbles, just in case.",
            "ruins": "{n} thought the old ruins were the best treasure hunt ever, and checked every single crack.",
            "reeds": "{n} found three feathers, a shell and a bead in the reeds, and is now planning {their} next trip.",
            "grove": "{n} collected the prettiest fallen Hist leaves and pressed them flat, very carefully.",
            "feast": "{n} came home from the feast with {their} arms full of shiny festival bits. Every pocket. Every claw.",
        },
        greet=["{n} looks at {m} carefully, mostly to see if {m} is wearing anything shiny.",
               "{n} shows {m} {their} newest shiny pebble. Only for a second, though.",
               "{n} lets {m} hold one of {their} treasures. Carefully. And only for a little while.",
               "{n} shows {m} the way to {their} secret treasure stash. Hardly anyone gets to see it.",
               "{n} tells {m} that {m} is the best treasure {they} has ever found."],
    ),
}

_TIERS = ["new", "Familiar Face", "Trusted Scale", "Root-Friend", "Heart-Kin"]
for _key, _p in NEW_PERSONALITIES.items():
    PERSONALITIES[_key] = {k: _p[k] for k in ("label", "desc", "hunger", "boredom", "tiredness", "food", "game",
                                              "skill", "food_line", "game_line", "skill_line", "idle")}
    EGG_HINTS[_key] = _p["hints"]
    for _place, _line in _p["explore"].items():
        EXPLORE_PLACES[_place]["flavor"][_key] = _line
    for _tier, _line in zip(_TIERS, _p["greet"]):
        GREET_OPENERS[_tier][_key] = [_line]
SHY_PERSONALITIES = ("dreamer", "scaredy")   # may hide from people they don't know well yet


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
    CREATE TABLE IF NOT EXISTS parents(
        key TEXT, user_id INTEGER, role TEXT, PRIMARY KEY(key, user_id));
    CREATE TABLE IF NOT EXISTS gifts(
        user_id INTEGER, key TEXT, festival INTEGER, gift TEXT, given_at REAL,
        PRIMARY KEY(user_id, key, festival));
    CREATE TABLE IF NOT EXISTS interactions(
        user_id INTEGER, key TEXT, action TEXT, count INTEGER DEFAULT 0, last_at REAL,
        PRIMARY KEY(user_id, key, action));
    CREATE TABLE IF NOT EXISTS treasures(
        key TEXT, item TEXT, finder TEXT, place TEXT, rare INTEGER DEFAULT 0, found_at REAL);
    CREATE TABLE IF NOT EXISTS egg_warmth(
        user_id INTEGER, key TEXT, count INTEGER DEFAULT 0,
        PRIMARY KEY(user_id, key));
    """)
    # Newer columns (added for eggs). Safe to run on an existing nursery.
    if "edition" not in {r["name"] for r in db.execute("PRAGMA table_info(treasures)")}:
        db.execute("ALTER TABLE treasures ADD COLUMN edition TEXT")
    have = {r["name"] for r in db.execute("PRAGMA table_info(hatchlings)")}
    for col, kind in [("sex", "TEXT"), ("parents", "TEXT"), ("unnamed", "TEXT"),
                      ("personality", "TEXT"), ("hatch_at", "REAL DEFAULT 0"),
                      ("laid_at", "REAL"), ("surprise", "INTEGER DEFAULT 0"),
                      ("warmth", "INTEGER DEFAULT 0"), ("egg_stage", "INTEGER DEFAULT 0"),
                      ("explorer_id", "INTEGER DEFAULT 0"), ("explorer_name", "TEXT"),
                      ("explore_place", "TEXT"), ("explore_until", "REAL DEFAULT 0"),
                      ("foundling", "INTEGER DEFAULT 0")]:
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


FOUNDLING_PARENTS = "Unknown. A foundling, brought to the tribe with no parents or home. The whole tribe is family now. 🌿"


def parents_text(row):
    return FOUNDLING_PARENTS if row["foundling"] else row["parents"]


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


def fmt(text, row, member=None, parent=None):
    p = PRONOUNS["egg" if is_egg(row) else info(row)["sex"]]
    caps = {k.capitalize(): v.capitalize() for k, v in p.items()}
    m = f"**{member}**" if member else "someone"
    return text.format(n=f"**{name_of(row)}**", m=m, p=parent or "", **p, **caps)


def parent_role(user_id, key):
    """Returns 'Mama' or 'Papa' if this member is linked as the hatchling's parent."""
    r = db.execute("SELECT role FROM parents WHERE key=? AND user_id=?", (key, user_id)).fetchone()
    return r["role"] if r else None


def _norm(name):
    return " ".join(name.lower().split())


def parent_names(row):
    """The parent names typed for a hatchling, e.g. 'Serene-Waters & Hunts-for-Trophies' -> two people."""
    if row["foundling"] or not row["parents"] or row["parents"] == "Unknown":
        return {}
    text = row["parents"].replace(" and ", "&").replace(",", "&")
    return {_norm(p): p.strip() for p in text.split("&") if p.strip()}


def linked_parents(row):
    return {r["user_id"]: r["role"] for r in
            db.execute("SELECT user_id, role FROM parents WHERE key=?", (row["key"],)).fetchall()}


def relation(a, b):
    """Returns ('full' or 'half', shared-parent label) if two hatchlings/eggs are siblings, else None."""
    if a["key"] == b["key"]:
        return None
    la, lb = linked_parents(a), linked_parents(b)
    na, nb = parent_names(a), parent_names(b)
    shared_ids = set(la) & set(lb)
    shared_names = set(na) & set(nb)
    count = max(len(shared_ids), len(shared_names))
    if not count:
        return None
    label = la[next(iter(shared_ids))] if shared_ids else na[next(iter(shared_names))]
    full = count >= 2 or (len(la) >= 2 and set(la) == set(lb)) or (len(na) >= 2 and set(na) == set(nb))
    return ("full" if full else "half", label)


def sibling_word(row, kind, little=False):
    """'brother', 'half-sister', 'little brother or sister', ..."""
    sex = row["sex"] if not (is_egg(row) and row["surprise"]) else None
    word = {"boy": "brother", "girl": "sister"}.get(sex, "brother or sister")
    if kind == "half":
        word = "half-" + word.replace(" or ", " or half-")
    return ("little " if little else "") + word


def family_of(row):
    out = []
    for other in all_rows():
        rel = relation(row, other)
        if rel:
            out.append((other, rel[0]))
    return out


def family_field(row):
    fam = family_of(row)
    if not fam:
        return None
    full = [name_of(o) for o, k in fam if k == "full"]
    half = [name_of(o) for o, k in fam if k == "half"]
    parts = []
    if full:
        parts.append("Siblings: " + ", ".join(full))
    if half:
        parts.append("Half-siblings: " + ", ".join(half))
    return "\n".join(parts)[:1024]


def parent_line(kind, row, user, **extra):
    p = parent_role(user.id, row["key"])
    if not p:
        return None
    text = random.choice(PARENT_LINES[kind])
    for k, v in extra.items():
        text = text.replace("{" + k + "}", v)
    return fmt(text, row, user.display_name, p)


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
    now = time.time()
    db.execute("INSERT OR REPLACE INTO cooldowns(user_id, key, action, ts) VALUES (?, ?, ?, ?)",
               (user_id, key, action, now))
    # remember what each member does with each hatchling (used by /greet)
    db.execute("INSERT INTO interactions(user_id, key, action, count, last_at) VALUES (?, ?, ?, 1, ?) "
               "ON CONFLICT(user_id, key, action) DO UPDATE SET count = count + 1, last_at = ?",
               (user_id, key, action, now, now))
    db.commit()


def get_setting(k):
    r = db.execute("SELECT v FROM settings WHERE k=?", (k,)).fetchone()
    return r["v"] if r else None


def set_setting(k, v):
    db.execute("INSERT OR REPLACE INTO settings(k, v) VALUES (?, ?)", (k, str(v)))
    db.commit()


def is_asleep(row):
    return row["asleep_until"] > time.time()


def is_away(row):
    return bool(row["explore_until"]) and row["explore_until"] > 0


def mood(row):
    if is_away(row):
        place = EXPLORE_PLACES[row["explore_place"]]
        return (f"{place['emoji']} Out exploring {place['label']} with {row['explorer_name']} "
                f"(back {countdown(row['explore_until'])})")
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
    fam = db.execute("SELECT user_id, role FROM parents WHERE key=? ORDER BY role", (row["key"],)).fetchall()
    linked = "\n" + "  ".join(f"{f['role']}: <@{f['user_id']}>" for f in fam) if fam else ""
    e.add_field(name="Parents", value=parents_text(row) + linked, inline=False)
    e.add_field(name="Stage", value=stage_of(row["care"]), inline=True)
    e.add_field(name="Personality", value=p["label"], inline=True)
    e.add_field(name="Mood", value=mood(row), inline=False)
    e.add_field(name="Fullness", value=bar(row["fullness"]), inline=False)
    e.add_field(name="Energy", value=bar(row["energy"]), inline=False)
    e.add_field(name="Joy", value=bar(row["joy"]), inline=False)
    skills = "  ".join(f"{SKILLS[s]}: {row[s]}" for s in SKILLS)
    e.add_field(name="Skills", value=skills, inline=False)
    e.add_field(name="Future", value=becoming(row), inline=True)
    fam = family_field(row)
    if fam:
        e.add_field(name="👪 Family", value=fam, inline=False)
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
    if is_away(row):
        place = EXPLORE_PLACES[row["explore_place"]]
        await inter.response.send_message(
            f"{place['emoji']} {name_of(row)} is out exploring {place['label']} with {row['explorer_name']}! "
            f"Back {countdown(row['explore_until'])}.", ephemeral=True)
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
    msg = (parent_line("feed", row, inter.user) or
           f"🍖 {inter.user.display_name} offers {food.name.lower()}.\n{fmt(line, row, inter.user.display_name)}")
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
    msg = (parent_line("play", row, inter.user) or
           f"🎲 {inter.user.display_name} starts a game: {label.lower()}.\n{fmt(line, row, inter.user.display_name)}")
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
    msg = (parent_line("nap", row, inter.user) or
           fmt("💤 {m} tucks {n} into a warm nest of reeds. {They} is asleep before the lullaby ends.",
               row, inter.user.display_name))
    await inter.response.send_message(msg + grew + bonded)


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
    msg = (parent_line("teach", row, inter.user) or
           f"📜 {inter.user.display_name} teaches {skill.name.lower()}.\n{fmt(line, row, inter.user.display_name)}")
    await inter.response.send_message(f"{msg} (+{gained} {skill.name})" + grew + bonded)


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
            (parent_line("cuddle_asleep", row, inter.user) or
             fmt("🤍 {m} curls up next to sleeping {n}. {They} snuggles closer without waking.", row, me))
            + bonded)
    shy = info(row)["personality"] in SHY_PERSONALITIES and not parent_role(inter.user.id, key)
    if shy and bond_of(inter.user.id, key) < 6 and random.random() < 0.5:
        bonded = add_bond(inter.user, key, 1)
        return await inter.response.send_message(
            fmt("🫣 {n} hides behind a reed basket and peeks out at {m}. Keep being gentle, "
                "{they}'ll come around.", row, me) + bonded)
    adjust(key, joy=12)
    bonded = add_bond(inter.user, key, 3)
    grew = add_care(key, 1, me)
    msg = (parent_line("cuddle", row, inter.user) or
           fmt("🤍 {m} scoops up {n}, who wraps {their} tail around {m}'s wrist and chirps.", row, me))
    await inter.response.send_message(msg + grew + bonded)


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
                      description="*For tree and tribe!* Use `/hatchling` for details on one." +
                      (f"\n🎁🐟 **The {FESTIVAL_NAME} is here!** Use `/festivalgift` to open your presents."
                       if festival_year() is not None else ""))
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


@tree.command(name="setparent", description="(Elders) Link a member as a hatchling's Mama or Papa")
@app_commands.describe(hatchling="Which hatchling (or egg)", member="The parent's Discord account",
                       role="Mama or Papa")
@app_commands.autocomplete(hatchling=hatchling_autocomplete)
@app_commands.choices(role=[app_commands.Choice(name="Mama", value="Mama"),
                            app_commands.Choice(name="Papa", value="Papa")])
async def setparent(inter: discord.Interaction, hatchling: str, member: discord.Member,
                    role: app_commands.Choice[str]):
    if not is_elder(inter.user):
        return await inter.response.send_message(f"Only the {ELDER_ROLE}s can do that.", ephemeral=True)
    key = resolve(hatchling)
    if not key:
        return await inter.response.send_message("I couldn't find that hatchling.", ephemeral=True)
    db.execute("INSERT OR REPLACE INTO parents(key, user_id, role) VALUES (?, ?, ?)", (key, member.id, role.value))
    db.commit()
    row = raw(key)
    await inter.response.send_message(
        f"💞 {member.mention} is now **{role.value}** to **{name_of(row)}**. "
        f"From now on, {name_of(row)} will know {role.value} anywhere.",
        allowed_mentions=discord.AllowedMentions.none())


@tree.command(name="removeparent", description="(Elders) Unlink a member as a hatchling's parent")
@app_commands.describe(hatchling="Which hatchling (or egg)", member="The parent's Discord account")
@app_commands.autocomplete(hatchling=hatchling_autocomplete)
async def removeparent(inter: discord.Interaction, hatchling: str, member: discord.Member):
    if not is_elder(inter.user):
        return await inter.response.send_message(f"Only the {ELDER_ROLE}s can do that.", ephemeral=True)
    key = resolve(hatchling)
    if not key:
        return await inter.response.send_message("I couldn't find that hatchling.", ephemeral=True)
    db.execute("DELETE FROM parents WHERE key=? AND user_id=?", (key, member.id))
    db.commit()
    await inter.response.send_message(f"Unlinked {member.display_name} from {name_of(raw(key))}.", ephemeral=True)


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
        "`/greet` – say hello (they'll react based on your history together)\n"
        "`/mybonds` – your bond level with each\n"
        "`/caretakers` – who's cared for one the most\n"
        "`/warmegg` – keep a new egg cozy until it hatches\n"
        "`/explore` – take a hatchling on a 2-hour adventure\n"
        "`/festivalgift` · `/mygifts` – festival presents (during the festival)\n"
        "`/treasures` – see everything a hatchling has found\n\n"
        "Their hunger, energy and joy drop over time, so check in often! Each one has favorite foods, "
        "games and skills. Find them for bonus bond. The more the tribe cares for them, the faster "
        "they grow, and what you teach them shapes who they become. As your bond with a hatchling grows "
        "(Familiar Face → Trusted Scale → Root-Friend → Heart-Kin), something special happens between you two.", ephemeral=True)


# ---------------------------------------------------------------- festival
def festival_year(ts=None):
    """Returns the festival's year (the December it started) if the festival is on now, else None."""
    now = datetime.fromtimestamp(ts or time.time(), ZoneInfo(FESTIVAL_TZ))
    md = (now.month, now.day)
    if FESTIVAL_START <= FESTIVAL_END:
        return now.year if FESTIVAL_START <= md <= FESTIVAL_END else None
    if md >= FESTIVAL_START:
        return now.year
    if md <= FESTIVAL_END:
        return now.year - 1
    return None


def build_gift(row, user):
    key, uid, m = row["key"], user.id, user.display_name
    p = persona(row)
    parent = parent_role(uid, key)
    if parent:
        return fmt(random.choice(GIFT_PARENT), row, m, parent)
    lvl = bond_level(bond_of(uid, key))
    tier = lvl[1] if lvl else "new"
    pool = GIFTS[tier]
    options = [random.choice(pool["any"] + pool.get(row["personality"], []) * 2)]
    history = []
    acts = db.execute("SELECT action, count FROM interactions WHERE user_id=? AND key=? ORDER BY count DESC",
                      (uid, key)).fetchall()
    acts = [a for a in acts if a["action"] in GIFT_FAVORITES and a["count"] >= 3]
    if acts:
        history.append(GIFT_FAVORITES[acts[0]["action"]]
                       .replace("{food}", FOODS[p["food"]].lower())
                       .replace("{game}", GAMES[p["game"]][0].lower()))
    found = db.execute("SELECT item FROM treasures WHERE key=? AND finder=? ORDER BY RANDOM() LIMIT 1",
                       (key, m)).fetchone()
    if found:
        history.append(GIFT_TREASURE.replace("{item}", found["item"]))
    if db.execute("SELECT 1 FROM egg_warmth WHERE user_id=? AND key=?", (uid, key)).fetchone():
        history.append(GIFT_EGG)
    if history and random.random() < 0.5:
        options = [random.choice(history)]
    return fmt(options[0], row, m)


@tree.command(name="festivalgift", description="Open the festival present a hatchling made for you")
@app_commands.describe(hatchling="Whose present to open")
@app_commands.autocomplete(hatchling=hatchling_autocomplete)
async def festivalgift(inter: discord.Interaction, hatchling: str):
    fest = festival_year()
    if fest is None:
        return await inter.response.send_message(
            f"The {FESTIVAL_NAME} isn't on right now. The hatchlings are saving their presents for next time!",
            ephemeral=True)
    key = resolve(hatchling)
    if not key:
        return await inter.response.send_message("I couldn't find that hatchling.", ephemeral=True)
    got = db.execute("SELECT gift FROM gifts WHERE user_id=? AND key=? AND festival=?",
                     (inter.user.id, key, fest)).fetchone()
    if got:
        return await inter.response.send_message(
            f"You already opened this festival's present from {name_of(raw(key))}:\n🎁 {got['gift']}\n"
            f"*(Check `/mygifts` for all of them.)*", ephemeral=True)
    row = await precheck(inter, hatchling, "festivalgift")
    if not row:
        return
    gift = build_gift(row, inter.user)
    db.execute("INSERT INTO gifts(user_id, key, festival, gift, given_at) VALUES (?, ?, ?, ?, ?)",
               (inter.user.id, key, fest, gift, time.time()))
    db.commit()
    set_cooldown(inter.user.id, key, "festivalgift")
    adjust(key, joy=10)
    bonded = add_bond(inter.user, key, FESTIVAL_GIFT_BOND)
    await inter.response.send_message(f"🎁 {gift}\n*Happy {FESTIVAL_NAME}!* 🐟{bonded}")


@tree.command(name="mygifts", description="See the festival presents the hatchlings gave you")
async def mygifts(inter: discord.Interaction):
    rows = db.execute("SELECT * FROM gifts WHERE user_id=? ORDER BY festival DESC, given_at",
                      (inter.user.id,)).fetchall()
    fest = festival_year()
    if not rows:
        msg = ("You haven't opened any presents yet! Try `/festivalgift`." if fest is not None
               else "You haven't received any festival presents yet.")
        return await inter.response.send_message(msg, ephemeral=True)
    lines = []
    for year in sorted({r["festival"] for r in rows}, reverse=True):
        lines.append(f"**🐟 {FESTIVAL_NAME} {year}**")
        lines += [f"🎁 {r['gift']}" for r in rows if r["festival"] == year]
    if fest is not None:
        opened = {r["key"] for r in rows if r["festival"] == fest}
        left = [name_of(r) for r in all_rows() if not is_egg(r) and r["key"] not in opened]
        if left:
            lines.append(f"\n*Still waiting for you: {', '.join(left)}*")
    text = "\n".join(lines)
    await inter.response.send_message(text[:1990], ephemeral=True)


# ---------------------------------------------------------------- greetings
def build_greeting(row, user):
    key, uid, m = row["key"], user.id, user.display_name
    p = persona(row)
    pers = row["personality"]
    bond = bond_of(uid, key)
    lvl = bond_level(bond)
    tier = lvl[1] if lvl else "new"
    pool = GREET_OPENERS[tier]
    parent = parent_role(uid, key)
    if parent:
        parts = [random.choice(PARENT_GREET["any"] + PARENT_GREET.get(pers, []) * 2)]
    else:
        parts = [random.choice(pool["any"] + pool.get(pers, []) * 2)]

    history = db.execute("SELECT action, count, last_at FROM interactions WHERE user_id=? AND key=?",
                         (uid, key)).fetchall()
    last = max((h["last_at"] for h in history), default=None)
    memories = []
    if last is not None:
        days = int((time.time() - last) // 86400)
        if days >= 3:
            band = ("low" if not lvl else "heart" if tier == "Heart-Kin"
                    else "high" if tier in ("Trusted Scale", "Root-Friend") else "mid")
            memories.append(GREET_ABSENT[band].replace("{days}", str(days)))
        elif time.time() - last < 3600:
            memories.append(GREET_SOON)
    acts = [h for h in history if h["action"] in GREET_FAVORITES and h["count"] >= 3]
    if acts:
        fav = max(acts, key=lambda h: h["count"])["action"]
        best_skill = max(SKILLS, key=lambda s: row[s])
        memories.append(GREET_FAVORITES[fav]
                        .replace("{food}", FOODS[p["food"]].lower())
                        .replace("{game}", GAMES[p["game"]][0].lower())
                        .replace("{skill}", SKILLS[best_skill].lower()))
    found = db.execute("SELECT item, place FROM treasures WHERE key=? AND finder=? ORDER BY RANDOM() LIMIT 1",
                       (key, m)).fetchone()
    if found:
        place = EXPLORE_PLACES.get(found["place"], {}).get("label", "somewhere")
        memories.append(GREET_TREASURE.replace("{item}", found["item"]).replace("{place}", place))
    top = db.execute("SELECT user_id FROM bonds WHERE key=? ORDER BY points DESC LIMIT 1", (key,)).fetchone()
    if top and top["user_id"] == uid and bond >= 25:
        memories.append(GREET_TOP)
    warmed = db.execute("SELECT count FROM egg_warmth WHERE user_id=? AND key=?", (uid, key)).fetchone()
    if warmed:
        memories.append(GREET_EGG)
    if memories and not (parent and GREET_ABSENT["low"] in memories):
        parts.append(random.choice(memories))

    low_field, low = min(((f, row[f]) for f in STAT_FIELDS), key=lambda x: x[1])
    if low < 35:
        parts.append(GREET_MOOD[low_field])
    return " ".join(fmt(x, row, m, parent) for x in parts)


@tree.command(name="greet", description="Say hello to a hatchling (they'll remember you!)")
@app_commands.describe(hatchling="Who to say hello to")
@app_commands.autocomplete(hatchling=hatchling_autocomplete)
async def greet(inter: discord.Interaction, hatchling: str):
    row = await precheck(inter, hatchling, "greet", need_awake=False)
    if not row:
        return
    m = inter.user.display_name
    if is_asleep(row):
        set_cooldown(inter.user.id, row["key"], "greet")
        return await inter.response.send_message(
            fmt("👋 {m} whispers hello to sleeping {n}. {They} smiles in {their} sleep and curls up a little tighter.",
                row, m))
    text = build_greeting(row, inter.user)
    if parent_role(inter.user.id, row["key"]) and text.startswith("👋 "):
        text = text[2:].lstrip()
    set_cooldown(inter.user.id, row["key"], "greet")
    adjust(row["key"], joy=4)
    bonded = add_bond(inter.user, row["key"], 1)
    lvl = bond_level(bond_of(inter.user.id, row["key"]))
    tag = f"\n*{lvl[2]} {lvl[1]}*" if lvl else ""
    await inter.response.send_message(f"👋 {text}{tag}{bonded}")


# ---------------------------------------------------------------- exploring
class _Explorer:
    """Stands in for a Discord member when an adventure ends (for bond milestones)."""
    def __init__(self, uid, name):
        self.id, self.display_name = uid, name


def explorations_due():
    """Bring home every hatchling whose adventure is over. Returns the stories."""
    now = time.time()
    msgs = []
    for row in db.execute("SELECT * FROM hatchlings WHERE explore_until > 0 AND explore_until <= ?",
                          (now,)).fetchall():
        key = row["key"]
        place = EXPLORE_PLACES.get(row["explore_place"], EXPLORE_PLACES["river"])
        explorer = _Explorer(row["explorer_id"], row["explorer_name"] or "someone")
        started = row["explore_until"] - EXPLORE_HOURS * 3600
        db.execute("UPDATE hatchlings SET explore_until=0, explorer_id=0, last_tick=? WHERE key=?", (now, key))
        db.commit()
        row = raw(key)
        m = explorer.display_name
        lines = [f"{place['emoji']} <@{explorer.id}> **{name_of(row)}** is back from {place['label']}!",
                 fmt(place["flavor"].get(row["personality"], "{n} had a wonderful time."), row, m)]
        roll = random.random()
        if roll < MISHAP_CHANCE:
            lines.append(fmt("Along the way, {n} " + place["mishap"], row, m))
            lines.append("🎒 No treasure this time, but what a story!")
        else:
            rare = roll > 1 - place.get("rare_chance", RARE_FIND_CHANCE)
            item = fmt(random.choice(place["rares"] if rare else place["finds"]), row, m)
            edition = None
            if place.get("festival_only"):
                year = festival_year(started) or datetime.fromtimestamp(started, ZoneInfo(FESTIVAL_TZ)).year
                edition = f"New Life {year} limited edition"
            db.execute("INSERT INTO treasures(key, item, finder, place, rare, found_at, edition) "
                       "VALUES (?, ?, ?, ?, ?, ?, ?)",
                       (key, item, m, row["explore_place"], int(rare), now, edition))
            db.commit()
            lines.append(("✨ **A rare find!** " if rare else "🎒 ") + f"Brought home: **{item}**."
                         + (f" 🏮 *{edition}!*" if edition else ""))
        gained = random.randint(2, 4)
        skill = place["skill"] or random.choice(list(SKILLS))
        adjust(key, energy=-20, fullness=-15, joy=15, **{skill: gained})
        lines.append(f"(+{gained} {SKILLS[skill]})")
        if row["explore_place"] == "grove" and random.random() < GROVE_HIST_CHANCE:
            adjust(key, hist=1, joy=10)
            lines.append(fmt("🌳 And for a moment, while {n} sat among the roots, the Hist's sap glowed. "
                             "{They} has been touched by the Hist.", row))
        back_line = parent_line("explore_back", row, explorer)
        if back_line:
            lines.append(back_line)
        bonded = add_bond(explorer, key, 4)
        grew = add_care(key, 4, m)
        msgs.append("\n".join(lines) + grew + bonded)
    return msgs


@tree.command(name="explore", description="Take a hatchling on a little adventure")
@app_commands.describe(hatchling="Who's coming with you", place="Where to go")
@app_commands.autocomplete(hatchling=hatchling_autocomplete)
@app_commands.choices(place=[app_commands.Choice(
    name=f"{v['emoji']} {v['label'][0].upper() + v['label'][1:]}" + (" (festival only)" if v.get("festival_only") else ""),
    value=k) for k, v in EXPLORE_PLACES.items()])
async def explore(inter: discord.Interaction, hatchling: str, place: app_commands.Choice[str]):
    row = await precheck(inter, hatchling, "explore")
    if not row:
        return
    busy = db.execute("SELECT * FROM hatchlings WHERE explorer_id=? AND explore_until > 0",
                      (inter.user.id,)).fetchone()
    if busy:
        return await inter.response.send_message(
            f"You're already out exploring with {name_of(busy)}! You'll be back {countdown(busy['explore_until'])}.",
            ephemeral=True)
    if EXPLORE_PLACES[place.value].get("festival_only") and festival_year() is None:
        return await inter.response.send_message(
            f"🏮 The feast grounds are all packed up until the next {FESTIVAL_NAME}. Try somewhere else!",
            ephemeral=True)
    out = db.execute("SELECT * FROM hatchlings WHERE explore_until > 0 ORDER BY explore_until").fetchall()
    if len(out) >= MAX_EXPLORING:
        who = ", ".join(f"{name_of(r)} (back {countdown(r['explore_until'])})" for r in out)
        return await inter.response.send_message(
            f"🧭 The Elders only let {MAX_EXPLORING} hatchlings out of camp at a time, and the spots are taken: "
            f"{who}. Try again when one is back!", ephemeral=True)
    if row["fullness"] < EXPLORE_MIN_FULLNESS:
        return await inter.response.send_message(
            fmt("{n}'s tummy is rumbling too loudly for an adventure. Try a `/feed` first!", row))
    if row["energy"] < EXPLORE_MIN_ENERGY:
        return await inter.response.send_message(
            fmt("{n} yawns and flops over. Too sleepy for an adventure right now. Maybe a `/nap` first?", row))
    spot = EXPLORE_PLACES[place.value]
    back = time.time() + EXPLORE_HOURS * 3600
    db.execute("UPDATE hatchlings SET explorer_id=?, explorer_name=?, explore_place=?, explore_until=? WHERE key=?",
               (inter.user.id, inter.user.display_name, place.value, back, row["key"]))
    db.commit()
    set_cooldown(inter.user.id, row["key"], "explore")
    pl = parent_line("explore", row, inter.user, place=spot["label"])
    start = (f"{spot['emoji']} {pl}" if pl else
             fmt(f"{spot['emoji']} {{m}} takes {{n}} by the claw and heads off to {spot['label']}. "
                 f"{{They}} is wiggling with excitement!", row, inter.user.display_name))
    await inter.response.send_message(f"{start}\n⏳ Back {countdown(back)}.")


@tree.command(name="treasures", description="See everything a hatchling has found on adventures")
@app_commands.describe(hatchling="Whose treasures")
@app_commands.autocomplete(hatchling=hatchling_autocomplete)
async def treasures(inter: discord.Interaction, hatchling: str):
    key = resolve(hatchling)
    if not key:
        return await inter.response.send_message("I couldn't find that hatchling.", ephemeral=True)
    row = raw(key)
    items = db.execute("SELECT * FROM treasures WHERE key=? ORDER BY found_at DESC", (key,)).fetchall()
    if not items:
        return await inter.response.send_message(
            fmt("{n} hasn't found any treasures yet. Take {them} on an adventure with `/explore`!", row))
    e = discord.Embed(title=f"🎒 {name_of(row)}'s treasures", color=0xC8B27A,
                      description=f"{len(items)} treasure{'s' if len(items) != 1 else ''} found so far, "
                                  f"{sum(i['rare'] for i in items)} of them rare.")
    lines = [("🏮 " if i["edition"] else "✨ " if i["rare"] else "• ") + f"{i['item'][0].upper() + i['item'][1:]} "
             + (f"**[{i['edition'].replace(' limited edition', '')}{' ✨rare' if i['rare'] else ''}]** "
                if i["edition"] else "")
             + f"*({EXPLORE_PLACES.get(i['place'], {}).get('label', 'somewhere')}, with {i['finder']})*"
             for i in items]
    fields, current, shown = [], "", 0
    for line in lines:                       # fill up to 4 fields without cutting a line in half
        if len(current) + len(line) + 1 > 1024:
            fields.append(current)
            current = ""
            if len(fields) == 4:
                break
        current += ("\n" if current else "") + line
        shown += 1
    if current and len(fields) < 4:
        fields.append(current)
    for i, value in enumerate(fields):
        e.add_field(name="Collection" if i == 0 else "\u200b", value=value, inline=False)
    if any(i["edition"] for i in items):
        e.description += " 🏮 = festival limited edition."
    if shown < len(items):
        e.set_footer(text=f"…and {len(items) - shown} older treasures")
    await inter.response.send_message(embed=e)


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
                      description="*A speckled egg resting in warm moss at the roots of the Hist.*" if not
                      row["foundling"] else "*A mysterious egg with unfamiliar speckles, tucked safe in the warm "
                                            "moss at the roots of the Hist.*")
    e.add_field(name="Parents", value=parents_text(row), inline=False)
    e.add_field(name="Arrived" if row["foundling"] else "Laid", value=f"<t:{int(row['laid_at'])}:f>", inline=True)
    e.add_field(name="Hatches", value=f"<t:{int(row['hatch_at'])}:f>\n({countdown(row['hatch_at'])})",
                inline=True)
    e.add_field(name="Boy or girl?",
                value="🤫 A surprise!" if row["surprise"] else f"The Tree-Minders say it's a {row['sex']}.",
                inline=False)
    e.add_field(name="Warmth from the tribe", value=f"🔥 Warmed {row['warmth']} time{'' if row['warmth'] == 1 else 's'}", inline=False)
    fam = family_field(row)
    if fam:
        e.add_field(name="👪 Family waiting for it", value=fam, inline=False)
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
            base = f"Foundling {row['sex']}" if row["foundling"] else f"{possessive(row['parents'])} {row['sex']}"
            label = unique_label(base, skip_key=key)
        head_start = min(row["warmth"] or 0, WARMTH_HEAD_START_CAP)
        db.execute("UPDATE hatchlings SET hatch_at=0, hatched=?, last_tick=?, fullness=70, energy=80, "
                   "joy=?, unnamed=?, care=care+? WHERE key=?",
                   (now, now, 90 if head_start >= 20 else 75, label, head_start, key))
        db.commit()
        new = raw(key)
        p = persona(new)
        warmers = db.execute("SELECT user_id FROM egg_warmth WHERE key=? ORDER BY count DESC LIMIT 3",
                             (key,)).fetchall()
        opener = ("The foundling egg the tribe took in cracks open, and out tumbles" if row["foundling"]
                  else f"The egg of {row['parents']} cracks open, and out tumbles")
        msg = (f"🐣 **An egg has hatched!** {opener} a tiny **{row['sex']}**!\n" +
               fmt("{They} looks around, blinks, and lets out a squeaky little chirp. "
                   "The Tree-Minders say {they} seems to be a little *" + p["label"] + "* sort.", new))
        if warmers:
            names = ", ".join(f"<@{w['user_id']}>" for w in warmers)
            msg += fmt("\n🤍 The first faces {they} sees are the ones who kept {them} warm: ", new) + names + "."
        if head_start >= 20:
            msg += fmt("\n🔥 The tribe warmed this egg so much that {they} came out extra happy and strong!", new)
        fam = db.execute("SELECT user_id, role FROM parents WHERE key=? ORDER BY role", (key,)).fetchall()
        if row["foundling"] and not fam:
            msg += fmt("\n💞 {They} has no Mama or Papa to greet {them}, so the whole tribe gathers close instead. "
                       "{They} won't ever be alone here.", new)
        if fam:
            msg += "\n💞 " + " and ".join(f"{f['role']} <@{f['user_id']}>" for f in fam) + \
                   fmt(" {are} right there to welcome {them} into the world.".replace(
                       "{are}", "are" if len(fam) > 1 else "is"), new)
        fam = [(o, k) for o, k in family_of(new) if not is_egg(o)]
        if fam:
            bits = [f"{sibling_word(o, k)} **{name_of(o)}**" for o, k in fam[:4]]
            names = bits[0] if len(bits) == 1 else ", ".join(bits[:-1]) + " and " + bits[-1]
            msg += fmt("\n👪 {Their} ", new) + names + " came running to meet " + fmt("{them}!", new)
        msg += f"\nSay hello to **{name_of(new)}** with `/cuddle`! (Elders can give them a name with `/namehatchling`.)"
        msgs.append(msg)
    return msgs


async def announce_hatches():
    msgs = egg_moments_due() + hatch_due() + explorations_due()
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
@app_commands.describe(parents="Who laid it, e.g. Vee-Sei & Kal-Shein (leave empty for a foundling egg)",
                       days="Days until it hatches (default 30, about a month)", hours="Extra hours until it hatches",
                       sex="Boy, girl, or a surprise", personality="Pick one, or let it be a surprise")
@app_commands.choices(
    sex=[app_commands.Choice(name="Surprise!", value="surprise"),
         app_commands.Choice(name="Boy", value="boy"),
         app_commands.Choice(name="Girl", value="girl")],
    personality=[app_commands.Choice(name="Surprise!", value="surprise")] +
                [app_commands.Choice(name=v["label"], value=k) for k, v in PERSONALITIES.items()])
async def layegg(inter: discord.Interaction, parents: str = None,
                 days: app_commands.Range[int, 0, 60] = 30, hours: app_commands.Range[int, 0, 23] = 0,
                 sex: app_commands.Choice[str] = None, personality: app_commands.Choice[str] = None):
    if not is_elder(inter.user):
        return await inter.response.send_message(f"Only the {ELDER_ROLE}s can do that.", ephemeral=True)
    if days == 0 and hours == 0:
        return await inter.response.send_message("Give it at least an hour to hatch!", ephemeral=True)
    parents = (parents or "").strip()[:80]
    foundling = not parents
    if foundling:
        parents = "Unknown"
    surprise = sex is None or sex.value == "surprise"
    chosen_sex = random.choice(["boy", "girl"]) if surprise else sex.value
    pers = (random.choice(list(PERSONALITIES)) if personality is None or personality.value == "surprise"
            else personality.value)
    now = time.time()
    hatch_at = now + days * 86400 + hours * 3600
    key = f"egg_{int(now)}_{random.randint(100, 999)}"
    label = unique_label("Foundling egg" if foundling else f"{possessive(parents)} egg")
    db.execute("INSERT INTO hatchlings(key, name, fullness, energy, joy, last_tick, hatched, sex, parents, "
               "unnamed, personality, hatch_at, laid_at, surprise, foundling) "
               "VALUES (?, NULL, 70, 80, 75, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
               (key, now, hatch_at, chosen_sex, parents, label, pers, hatch_at, now, int(surprise), int(foundling)))
    db.commit()
    hint = "" if surprise else f" The Tree-Minders say it's a **{chosen_sex}**."
    if foundling:
        intro = ("🥚 **A mysterious egg has been brought to the tribe!** It came with no parents and no home, "
                 "its speckles unlike any the Tree-Minders have seen. It has been tucked safely into the warm moss "
                 f"by the Hist, and the Xal-Xeetch will be its family now.{hint}")
        outro = "It has no one else to keep it warm, so it needs the whole tribe. Visit it with `/warmegg` 🤍"
    else:
        intro = (f"🥚 **A new egg has been laid!** {parents} have a speckled little egg resting in the warm moss "
                 f"by the Hist.{hint}")
        outro = "Help keep it cozy with `/warmegg`. The ones who warm it most will be the first faces it sees!"
    await inter.response.send_message(
        f"{intro}\n⏳ It will hatch {countdown(hatch_at)} (<t:{int(hatch_at)}:f>).\n{outro}")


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
    line = (parent_line("warm", row, inter.user) if egg_phase(row) != "final" else None) or \
        fmt(random.choice(WARM_LINES[egg_phase(row)]), row, inter.user.display_name)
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
    for table in ("hatchlings", "bonds", "cooldowns", "egg_warmth", "parents", "gifts"):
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
    fest = festival_year()
    if channel is not None and fest is not None and not get_setting(f"festival_announced_{fest}"):
        set_setting(f"festival_announced_{fest}", 1)
        await channel.send(FESTIVAL_KICKOFF.format(name=FESTIVAL_NAME))
    now = time.time()
    for h in all_rows():
        if is_egg(h):
            continue
        row = tick(h["key"])
        if channel is None or is_away(row):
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
            pool = persona(row)["idle"] + GENERIC_IDLE
            if festival_year() is not None:
                pool = pool + FESTIVAL_IDLE * 3
            line = pick_fresh(pool)
            await channel.send(fmt(line, row))
    # sometimes two hatchlings get up to something together
    if channel is not None and random.random() < PAIR_EVENT_CHANCE:
        awake = [r for r in all_rows() if not is_egg(r) and not is_asleep(r) and not is_away(r)]
        if len(awake) >= 2:
            a, b = random.sample(awake, 2)
            related = [(x, y) for i, x in enumerate(awake) for y in awake[i + 1:] if relation(x, y)]
            if related and random.random() < 0.5:   # family moments come up often
                a, b = random.choice(related)
                if random.random() < 0.5:
                    a, b = b, a
            rel = relation(a, b)
            if rel:
                pool = SIBLING_PAIRS + (FULL_SIBLING_PAIRS if rel[0] == "full" else HALF_SIBLING_PAIRS) * 2
                line = pick_fresh(pool).replace("{shared}", rel[1])
            else:
                line = pick_fresh(PAIR_EVENTS + (FESTIVAL_PAIRS * 3 if festival_year() is not None else []))
            await channel.send("🦎 " + line.format(a=f"**{name_of(a)}**", b=f"**{name_of(b)}**"))
    # sometimes a hatchling goes to visit one of the eggs
    if channel is not None and random.random() < EGG_VISIT_CHANCE:
        await egg_visit(channel)


async def egg_visit(channel):
    eggs = [r for r in all_rows() if is_egg(r)]
    kids = [r for r in all_rows() if not is_egg(r) and not is_asleep(r) and not is_away(r)]
    if not eggs or not kids:
        return
    egg, kid = random.choice(eggs), random.choice(kids)
    pool = EGG_VISITS["any"] + EGG_VISITS.get(kid["personality"], []) * 2
    if egg_phase(egg) in ("late", "final"):
        pool += EGG_VISITS["close"] * 3
    if egg["foundling"]:
        pool += EGG_VISITS["foundling"] * 2
    rel = relation(kid, egg)
    if not rel:   # prefer visiting a sibling's egg when there is one
        for other in eggs:
            r2 = relation(kid, other)
            if r2 and random.random() < 0.6:
                egg, rel = other, r2
                pool = EGG_VISITS["any"] + EGG_VISITS.get(kid["personality"], []) * 2
                if egg_phase(egg) in ("late", "final"):
                    pool += EGG_VISITS["close"] * 3
                break
    if rel:
        pool += EGG_VISITS["sibling" if rel[0] == "full" else "half_sibling"] * 3
    template = pick_fresh(pool)
    if rel:
        template = (template.replace("{sib}", sibling_word(egg, rel[0], little=True))
                            .replace("{shared}", rel[1]))
    line = fmt(template.replace("{e}", "<<EGG>>"), kid).replace("<<EGG>>", f"**{name_of(egg)}**")
    db.execute("UPDATE hatchlings SET warmth = COALESCE(warmth, 0) + 1 WHERE key=?", (egg["key"],))
    db.commit()
    await channel.send("🥚 " + line)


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
