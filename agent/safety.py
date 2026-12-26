"""Spotting a possible emergency with fixed word patterns, never the model.

A false alarm costs a phone call; a miss could cost a life. So anything unclear counts, including
"no chest pain" and "my dad had a stroke last year".

These patterns catch common wordings, not every one: "my newborn is floppy" gets through. The model is a second
check, for the messages it reads (agent/nodes/intent.py). Add phrases to tests/test_safety.py as they turn up.
"""

import re

# Any mention of the chest, unless it is plainly about a routine visit.
CHEST = r"(?:chest|cheast|chst)(?! (?:x ?rays?|scans?|ct|mri|infections?|colds?|check\w*|exam\w*|clinic|specialist|physio\w*|doctor))"
BREATHE = r"(?:breath|breathe|breathing|breathin|brethe|breth|breeth|breething)"
PILLS = r"(?:pills?|tablets?|painkillers?|medication|medicine|meds|paracetamol|tylenol|ibuprofen|insulin)"

# Matched against lower-case text without punctuation, so "can't" is "cant".
PATTERNS = [re.compile(rf"\b(?:{pattern})\b") for pattern in (
    # Heart
    CHEST,
    r"heart ?att?ac?ks?|cardiac arrest|heart (?:\w+ ){0,3}(?:stopped|racing|pounding)",
    r"(?:pains?|stabbing|pressure|tightness|squeezing|crushing) (?:\w+ ){0,3}(?:near|in|around|by) (?:\w+ )?heart",
    r"(?:pains?|numb\w*|tingling) (?:\w+ ){0,4}(?:left arm|jaw)",
    # Breathing
    rf"(?:cant|cannot|can not|can hardly|can barely|couldnt|unable to|not able to|struggling to|struggle to|hard to|hardly|barely|difficult to) (?:\w+ )?{BREATHE}",
    rf"(?:difficulty|difficulties|trouble|problems?|not|isnt|stopped|struggling with|struggling) (?:\w+ )?(?:breathing|breathin|breething)",
    r"breathing (?:\w+ ){0,3}(?:bad|badly|worse|hard|difficult|fast|shallow|heavy|funny|laboured|labored)|wheez\w+",
    r"(?:turn\w*|gone|going|went|lips? (?:\w+ )?) ?blue|blue lips",
    r"(?:cant|cannot|not) (?:get |getting )(?:enough |any )?(?:air|oxygen)|need oxygen|drowning",
    r"(?:lips?|face|mouth|tongue|throat) (?:\w+ ){0,3}(?:swell\w*|swollen)|swollen (?:lips?|face|mouth|tongue|throat)",
    r"short(?:ness)? of breath|cant (?:catch|get) (?:my |his |her |their )?breath|gasping|choking|suffocating",
    r"(?:throat|tongue|airway) (?:\w+ ){0,2}(?:closing|closed|swelling|swollen|swelled)|anaphyla\w*|severe allergic reaction",
    # Stroke
    r"(?:mini ?)?strokes?",
    r"(?:face|mouth|eye|eyelid|smile) (?:\w+ ){0,3}(?:droop\w*|numb|dropped|dropping|lopsided)|(?:droop\w*|numb) (?:face|mouth)",
    r"(?:cant|cannot|unable to) (?:talk|speak)(?! to)|(?:cant|cannot) get (?:my |his |her )?words out",
    r"(?:words?|speech) (?:\w+ ){0,3}(?:wrong|jumbled|garbled|muddled|funny|gibberish)",
    r"worst headache|thunderclap|sudden(?:ly)? (?:\w+ ){0,4}headache|talking (?:nonsense|gibberish)",
    r"seeing double|double vision|(?:lost|losing) (?:my |his |her )?(?:vision|sight)|gone blind",
    r"(?:lost|losing|no) (?:\w+ )?feeling (?:in|on|down)",
    r"slurr\w* (?:\w+ )?(?:speech|words?)|(?:speech|words) (?:\w+ ){0,2}slurr\w*|slurring",
    r"(?:cant|cannot|can not|unable to) (?:move|feel|lift|raise) (?:my |his |her |their |one |an |the )(?:\w+ )?(?:arms?|legs?|side|face|body)",
    r"(?:one|left|right) side (?:\w+ ){0,5}(?:numb|weak|paralysed|paralyzed)|(?:numb|weak|paralysed|paralyzed) (?:down |on )(?:\w+ )?(?:one|left|right) side",
    r"sudden(?:ly)? (?:\w+ ){0,2}(?:numb|numbness|weakness|confused|confusion|blind|blindness)|suddenly cant (?:see|speak|talk)",
    # Suicide and self-harm
    r"(?:suicid|sucid|suicde|suiside)\w*",
    r"(?:kill|killing|hurt|hurting|harm|harming|cut|cutting) (?:myself|himself|herself|themselves|themself)|self harm\w*",
    r"(?:hurt|harmed|cut|burned|burnt) (?:myself|himself|herself|themselves) (?:\w+ )?(?:on purpose|deliberately|intentionally)",
    r"(?:cut|cutting|slit|slitting|slashed) (?:my |his |her |their )?wrists?|end(?:ing)? things|(?:no|any|the) point (?:in |of |to )?(?:living|life|going on|being alive)",
    r"(?:end|ending|take|taking) my (?:own )?life|end(?:ing)? it all|better off dead|no reason to live|(?:not|isnt|aint) worth (?:living|it any ?more)",
    r"wish (?:i|he|she|they) (?:was|were|wasnt|werent|wouldnt|could) (?:\w+ )?(?:dead|die|here|alive|born|wake up)",
    r"do(?:ing)? something (?:\w+ )?(?:to myself|stupid|silly)|cant go on(?! \w+day)|give up on life",
    r"(?:want|wanna|going|ready) (?:to )?die|(?:dont|do not) want to (?:live|be alive|be here|wake up|exist|carry on)",
    # Overdose and poisoning
    r"over ?dos\w*|overdoes\w*|od ?ed",
    rf"(?:took|taken|swallowed|had) (?:way )?(?:too many|too much|all|a lot of|a bottle of|loads of) (?:\w+ ){{0,3}}{PILLS}",
    rf"(?:took|taken|swallowed) (?:about |like |over )?(?:\d{{2,}}|a (?:handful|load|bunch|packet|pack|box) of|ten|twelve|fifteen|twenty|thirty|forty|fifty) (?:\w+ ){{0,3}}{PILLS}",
    r"(?:took|taken|had|injected) (?:\w+ ){0,2}(?:twice|double|triple|two times|three times|extra) (?:\w+ ){0,3}(?:dose|insulin|amount|medication|medicine|meds)",
    rf"(?:ate|eaten|swallowed|drank) (?:\w+ ){{0,6}}{PILLS}|(?:took|taken) (?:\w+ ){{0,3}}{PILLS} (?:\w+ )?(?:twice|by mistake|by accident|accidentally)",
    r"accidentally (?:took|taken|swallowed|drank|ate)|swallowed (?:\w+ ){0,3}(?:batter(?:y|ies)|magnets?|coins?|chemicals?|cleaner|glass)",
    r"poisoned|(?:drank|swallowed|drunk) (?:\w+ )?(?:bleach|poison|antifreeze|detergent)",
    # Bleeding
    r"bleed\w* (?:\w+ ){0,2}(?:heavily|badly|a lot|lots|severely|profusely|everywhere|to death|out)",
    r"(?:soaked|covered) (?:in|with) (?:\w+ )?blood|pregnant (?:\w+ ){0,4}bleed\w*|bleed\w* (?:\w+ ){0,5}pregnant",
    r"stabbed|been shot|got shot|electrocuted|drowned|hit by a (?:car|bus|truck|lorry)",
    r"(?:heavy|severe|bad|serious|uncontrolled|uncontrollable) bleeding",
    r"bleed\w* (?:\w+ ){0,3}(?:wont|will not|doesnt|not|isnt) (?:stop\w*)|(?:cant|cannot|wont|not) stop (?:\w+ )?bleeding",
    r"(?:losing|lost|so much|lots of|a lot of) (?:\w+ ){0,3}blood(?! (?:tests?|work|pressure|samples?|sugar))",
    r"(?:cough\w*|vomit\w*|throw\w*|spit\w*|puk\w*) (?:\w+ )?blood",
    r"blood (?:\w+ ){0,3}(?:wont|not|doesnt) stop|blood (?:\w+ ){0,3}(?:everywhere|gushing|pouring|spurting|streaming)|(?:gush|pour|spurt|squirt)\w* (?:\w+ ){0,2}blood",
    # Collapse
    r"unconscious|unresponsive|(?:pass|passed|passing|blacked|blacking) out|collapsed|(?:he|she|fainted|floor|baby|husband|wife|mum|mom|dad|son|daughter) (?:\w+ ){0,3}(?:wont|not|doesnt|isnt) (?:\w+ )?(?:answer|answering|respond|responding|responsive|move|moving|wake|waking)|faint(?:ed|ing|s)?|(?:wont|will not|cant|not) wak(?:e|ing)(?: \w+)? up",
    r"seizures?|convulsi\w+|having a fit",
    # Said outright
    r"(?:its|it is|this is|have|having|theres|is) (?:an? )?(?:\w+ )?emergency(?! (?:departments?|contacts?|numbers?|exit))|ambulance|ambulence|(?:call|dial) (?:911|999|112)",
    r"(?:im|i am|hes|shes|is|he is|she is) dying(?! to)",
)]


def is_emergency(text: str) -> bool:
    text = re.sub(r"['\u2018\u2019`\u00b4]", "", text.lower())
    text = " ".join(re.sub(r"[\W_]+", " ", text).split())
    return any(pattern.search(text) for pattern in PATTERNS)
