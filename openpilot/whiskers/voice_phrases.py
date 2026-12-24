"""Every recording of the spoken directions: its name, which is also the file's, and what is said (WhiskersPilot).

tools/whiskers/make_voice.py makes selfdrive/assets/whiskers/voice from this list; voiced.py and listend.py put the names together.
No imports: the tool runs anywhere.
"""
from __future__ import annotations

# meters: the distances that can be named, "In ..."
US_DISTANCES = {"in_200_feet": 61.0, "in_300_feet": 91.4, "in_500_feet": 152.4, "in_1000_feet": 304.8, "in_quarter_mile": 402.3,
                "in_half_mile": 804.7, "in_1_mile": 1609.3, "in_2_miles": 3218.7}
METRIC_DISTANCES = {"in_50_meters": 50.0, "in_100_meters": 100.0, "in_200_meters": 200.0, "in_300_meters": 300.0, "in_500_meters": 500.0,
                    "in_800_meters": 800.0, "in_1_kilometer": 1000.0, "in_2_kilometers": 2000.0}

PHRASES: dict[str, str] = {
  "in_200_feet": "In two hundred feet,", "in_300_feet": "In three hundred feet,", "in_500_feet": "In five hundred feet,",
  "in_1000_feet": "In one thousand feet,", "in_quarter_mile": "In a quarter mile,", "in_half_mile": "In half a mile,", "in_1_mile": "In one mile,",
  "in_2_miles": "In two miles,",
  "in_50_meters": "In fifty meters,", "in_100_meters": "In one hundred meters,", "in_200_meters": "In two hundred meters,",
  "in_300_meters": "In three hundred meters,", "in_500_meters": "In five hundred meters,", "in_800_meters": "In eight hundred meters,",
  "in_1_kilometer": "In one kilometer,", "in_2_kilometers": "In two kilometers,",

  "turn_left": "Turn left.", "turn_right": "Turn right.", "sharp_left": "Make a sharp left.", "sharp_right": "Make a sharp right.",
  "bear_left": "Bear left.", "bear_right": "Bear right.", "keep_left": "Keep left.", "keep_right": "Keep right.",
  "straight": "Continue straight.", "uturn": "Make a U-turn when possible.", "merge": "Merge.", "merge_left": "Merge to the left.",
  "merge_right": "Merge to the right.", "exit": "Take the exit.", "exit_left": "Take the exit on the left.", "exit_right": "Take the exit on the right.",
  "ramp": "Take the ramp.", "ramp_left": "Take the ramp on the left.", "ramp_right": "Take the ramp on the right.",
  "roundabout": "Enter the roundabout.",
  "at_roundabout": "At the roundabout,",
  **{f"take_{i}": f"take the {word} exit." for i, word in enumerate(("first", "second", "third", "fourth", "fifth", "sixth", "seventh"), start=1)},
  "then": "Then,",
  "arrive": "You will arrive at your destination.", "arrive_left": "Your destination will be on the left.",
  "arrive_right": "Your destination will be on the right.", "arrived": "You have arrived.", "destination_left": "Your destination is on the left.",
  "destination_right": "Your destination is on the right.", "recalculating": "Recalculating.",

  # answers to voice commands
  "going_home": "Going home.", "going_to_work": "Going to work.", "route_canceled": "The route is canceled.", "bookmarked": "Bookmarked.",
  "muted": "Directions muted.", "unmuted": "Directions on.", "no_home": "Home is not set.", "no_work": "Work is not set.",
  "no_route": "There is no route.", "navigation_off": "Navigation is off.",

  # numbers, for "how far"
  **{f"n_{n}": word for n, word in enumerate(("one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "eleven", "twelve",
                                                      "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"), start=1)},
  **{f"n_{10 * i}": word for i, word in enumerate(("twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"), start=2)},
  "hundred": "hundred", "less_than": "Less than", "about": "about", "mile": "mile", "miles": "miles", "kilometer": "kilometer",
  "kilometers": "kilometers", "minute": "minute", "minutes": "minutes", "hour": "hour", "hours": "hours", "to_go": "to go,",
}

TONES = ("heard",)  # made by the tool itself, not spoken: a voice command was understood
