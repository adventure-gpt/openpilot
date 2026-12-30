"""What a typed or shared address asks for, and how well a search result answers it (WhiskersPilot).

Search services answer with something close whenever they lack the exact address: the street without the house, or the
same house number one town or state over. Taking the first answer that isn't empty hides a better one from the next
service, so geocode.py checks each result against the house number, street, town and state that were asked for.
"""
from __future__ import annotations

import itertools
import re
import unicodedata
from dataclasses import dataclass



def _table(text: str, separator: str | None = None) -> dict[str, str]:
  """A dictionary written as "key:value" entries."""
  pairs = (entry.strip().partition(':') for entry in text.split(separator))
  return {key: value for key, _, value in pairs}


US_STATES = _table("""
  al:Alabama | ak:Alaska | az:Arizona | ar:Arkansas | ca:California | co:Colorado | ct:Connecticut |
  de:Delaware | dc:District of Columbia | fl:Florida | ga:Georgia | hi:Hawaii | id:Idaho | il:Illinois |
  in:Indiana | ia:Iowa | ks:Kansas | ky:Kentucky | la:Louisiana | me:Maine | md:Maryland |
  ma:Massachusetts | mi:Michigan | mn:Minnesota | ms:Mississippi | mo:Missouri | mt:Montana | ne:Nebraska |
  nv:Nevada | nh:New Hampshire | nj:New Jersey | nm:New Mexico | ny:New York | nc:North Carolina | nd:North Dakota |
  oh:Ohio | ok:Oklahoma | or:Oregon | pa:Pennsylvania | pr:Puerto Rico | ri:Rhode Island | sc:South Carolina |
  sd:South Dakota | tn:Tennessee | tx:Texas | ut:Utah | vt:Vermont | va:Virginia | wa:Washington |
  wv:West Virginia | wi:Wisconsin | wy:Wyoming""", '|')
STATE_NAMES = {name.lower(): code for code, name in US_STATES.items()}
STATE_NAMES |= {name.replace(' ', ''): code for name, code in STATE_NAMES.items() if ' ' in name}
# the older, longer abbreviations people still type
STATE_ABBREVIATIONS = {code: code for code in US_STATES} | _table("""
  ala:al ariz:az ark:ar calif:ca cali:ca colo:co conn:ct del:de fla:fl ill:il
  ind:in kan:ks kans:ks mass:ma mich:mi minn:mn miss:ms mont:mt neb:ne nebr:ne
  nev:nv okla:ok oreg:or penn:pa penna:pa tenn:tn tex:tx vir:va wash:wa
  wis:wi wisc:wi wyo:wy wva:wv""")

# spellings of the same word, so that "Lane" matches "Ln"
SAME_WORD = _table("""
  street:st str:st saint:st avenue:ave av:ave road:rd drive:dr drv:dr lane:ln court:ct
  place:pl boulevard:blvd boul:blvd highway:hwy parkway:pkwy pky:pkwy circle:cir terrace:ter terr:ter trail:trl
  square:sq turnpike:tpke route:rt rte:rt mount:mt mountain:mtn fort:ft point:pt heights:hts center:ctr
  north:n south:s east:e west:w northeast:ne northwest:nw southeast:se southwest:sw first:1st
  second:2nd third:3rd fourth:4th fifth:5th sixth:6th seventh:7th eighth:8th ninth:9th tenth:10th""")
SUFFIXES = {'st', 'ave', 'rd', 'dr', 'ln', 'ct', 'pl', 'blvd', 'hwy', 'pkwy', 'cir', 'ter', 'trl', 'sq', 'tpke', 'rt', 'way'}
FILLER = {'the', 'of', 'at', 'and', '&'}
BEFORE_A_NAME = {'port', 'fort', 'ft', 'mount', 'mt', 'lake', 'new', 'george', 'north', 'south', 'east', 'west'}  # "Port Washington"
UNITS = re.compile(r'(?:\b(?:apt|apartment|unit|suite|ste|floor|room|rm|bldg)\b\.?\s*#?\s*(?:\d+[a-z]?|[a-z])\b|#\s*\w+)', re.IGNORECASE)
TWO_PART = [(re.compile(pattern, re.IGNORECASE), short) for pattern, short in (
  (r'\bw\.?\s?va\b\.?', 'WV'), (r'\bn\.?\s?dak\b\.?', 'ND'), (r'\bs\.?\s?dak\b\.?', 'SD'))]
HOUSE = re.compile(r'\d{1,6}(?:-\d{1,6})?[a-z]?')
ZIP = re.compile(r'\d{5}(?:-\d{4})?')


def plain(text: str) -> str:
  text = unicodedata.normalize('NFKD', text.lower())
  return ''.join(c for c in text if not unicodedata.combining(c)).replace("'", '').replace('’', '')


def words(text: str) -> list[str]:
  """The words of a name or an address, each in one spelling."""
  return [SAME_WORD.get(w, w) for w in re.split(r'[^a-z0-9]+', plain(text)) if w]


def state_code(state: str, country: str = '') -> str:
  """Two letters for a US state, 'xx' for a place outside the US, '' if a service didn't say."""
  country = (country or '').lower()
  if country and country not in ('us', 'usa', 'pr'):
    return 'xx'
  state = (state or '').lower().removeprefix('us-').strip()
  if state in US_STATES:
    return state
  return STATE_NAMES.get(state, '')


@dataclass(frozen=True)
class Asked:
  number: str = ''
  words: tuple[str, ...] = ()   # everything else but the state and ZIP code, one spelling each
  state: str = ''               # two letters
  postcode: str = ''
  canonical: str = ''           # the query written one way, whatever way it was typed

  @property
  def specific(self) -> bool:
    """Whether there is something to hold a result against. A name alone ("coffee") is left to the service."""
    return bool(self.number or self.state)


def _trailing_state(tokens: list[str], comma_before: list[bool]) -> tuple[str, int]:
  """(state, how many words at the end name it). Something has to stand in front of it."""
  lowered = [t.lower().strip('.') for t in tokens]
  for n in (3, 2, 1):
    if len(tokens) <= n or any(comma_before[len(tokens) - n + 1:]):
      continue
    name = ' '.join(lowered[-n:])
    if name in STATE_NAMES:
      previous = lowered[-n - 1]
      if n == 1 and previous in BEFORE_A_NAME and not comma_before[-1]:
        continue
      return STATE_NAMES[name], n
  if len(tokens) > 1 and (code := STATE_ABBREVIATIONS.get(lowered[-1])) is not None:
    if not comma_before[-1] and lowered[-1] in ('ct', 'ne'):  # also "Court" and "northeast"
      has_suffix = any(SAME_WORD.get(t, t) in SUFFIXES for t in lowered[:-1])
      after_suffix = SAME_WORD.get(lowered[-2], lowered[-2]) in SUFFIXES
      if (lowered[-1] == 'ct' and not has_suffix) or (lowered[-1] == 'ne' and after_suffix):
        return '', 0
    return code, 1
  return '', 0


def parse(query: str) -> Asked:
  text = re.sub(r'\b([A-Za-z])\.\s?([A-Za-z])\b\.?', r'\1\2', query)  # "N.H.", "D. C."
  for pattern, short in TWO_PART:
    text = pattern.sub(short, text)
  text = UNITS.sub(' ', text)
  tokens: list[str] = []
  comma_before: list[bool] = []
  for segment in re.split(r'[,;\n]+', text):
    for i, token in enumerate(segment.split()):
      comma_before.append(i == 0 and bool(tokens))
      tokens.append(token.strip('.'))
  tokens_lower = [t.lower() for t in tokens]

  def drop(n: int) -> None:
    del tokens[len(tokens) - n:], comma_before[len(comma_before) - n:], tokens_lower[len(tokens_lower) - n:]

  for country in (['united', 'states', 'of', 'america'], ['united', 'states'], ['usa'], ['us']):
    if len(tokens) > len(country) and tokens_lower[-len(country):] == country:
      drop(len(country))
      break
  postcode = ''
  if len(tokens) > 1 and ZIP.fullmatch(tokens[-1]):
    postcode = tokens[-1][:5]
    drop(1)
  state, n = _trailing_state(tokens, comma_before)
  if n:
    drop(n)

  number = ''
  if len(tokens) > 1 and HOUSE.fullmatch(tokens_lower[0]):
    number = tokens_lower[0]
  rest = [w for t in tokens[1 if number else 0:] for w in words(t) if w not in FILLER]
  written = ''
  for token, comma in zip(tokens, comma_before, strict=True):
    written += (', ' if comma else ' ' if written else '') + token
  if state:
    written += f", {US_STATES[state]}"
  if postcode:
    written += f" {postcode}"
  return Asked(number, tuple(rest), state, postcode, written)


@dataclass(frozen=True)
class Fit:
  exact: bool
  score: float
  note: str = ''  # why it is only the closest match, in words for the screen


def fit(asked: Asked, name: str, house: str, street: str, town: str, state: str, postcode: str) -> Fit:
  """How well a place answers the query."""
  name_words = words(name)
  found: set[str] = set()
  for part in (name_words, words(house), words(street), words(town)):  # the number can also stand behind a name
    found |= set(part) | {a + b for a, b in itertools.pairwise(part)}  # "Newcastle" is also "New Castle"
  missing = [w for w in asked.words if w not in found]
  # "Delaware" or "New York" at the end can also be the town
  wrong_state = bool(asked.state and state and state != asked.state and not set(words(US_STATES[asked.state])) <= set(words(town)))
  numbers = set(re.split(r'[-;,/ ]+', (house or '').lower()))
  number_found = not asked.number or asked.number in numbers or asked.number in name_words
  score = -3.0 * len(missing) - 4.0 * wrong_state
  if asked.number:
    score += 2.0 if number_found else -1.0 if house else 0.0
  if asked.postcode and postcode:
    score += 0.5 if postcode.startswith(asked.postcode) else -0.5

  note = ''
  if wrong_state:
    note = f"not in {US_STATES[asked.state]}"
  elif missing and asked.specific:
    note = f"\"{' '.join(missing)}\" doesn't match"
  elif not number_found:
    note = f"this is number {house}, not {asked.number}" if house else f"the map has no number {asked.number} here"
  return Fit(not (missing or wrong_state) and number_found, score, f"Closest match: {note}" if note else '')
