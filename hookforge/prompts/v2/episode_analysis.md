SERIES: $title
EPISODE $episode of $n_episodes  (runtime $duration)

STORY SO FAR (writers' loglines of EARLIER episodes only — you must not use knowledge from later episodes):
$story_so_far

THIS EPISODE — logline: $logline
Continuity: $continuity

EVENTS (id | time | type | text). CAMERA/ACTION/SFX lines describe the same footage as the dialogue around them.
$events

TASKS
1. summary: 2 sentences, what happens.
2. speakers: for every speaker label used in this episode, the character's canonical name. Map descriptive labels
   (e.g. "The Woman In The Red Coat", "Masked Rider") to a proper name ONLY if the text of this episode or the story so far
   makes it clear; otherwise repeat the label.
3. facts: up to 6 story facts established here (who wants what, relationships, secrets), each with status and supporting event_ids.
4. reveals: information the AUDIENCE learns for the first time in this episode. level is one of
   premise | curiosity | escalation | character | twist | resolution | series_defining.
   reveal_type is one of identity (who someone really is: hidden rank, true name, alive/dead, disguise) | relationship
   (who is related to / married to / allied with whom) | scheme (a plot, crime or betrayal exposed) | other.
   major = true if a first-time viewer would consider knowing this in advance a spoiler of a later payoff.
   Give 2-5 lowercase keywords (names, titles, objects) that would appear on screen if a promo showed this reveal.
5. beats: the 8-15 most promo-relevant events. For each: types (from: $beat_types), and 0-10 scores for
   hook (would this stop a scroll in the first 3 seconds?), cliff (would cutting right after it leave an urgent unanswered question?),
   intensity. Consider dialogue AND camera framing, physical action, delivery direction and sound together.
6. promos: 1-3 promo proposals built from this episode. mode "single" = one span; "multi_beat" = 2-3 spans in the order they
   should play (a cold open may show a later moment first). Each span is {start_event_id, end_event_id}. Total footage must be
   20-60 seconds; the hook event must begin within 3 seconds of the first span's start; end on an unresolved moment, not on
   the payoff. Say in why_it_works (one line) why a stranger would keep watching.
