SERIES: $title
EPISODE $episode of $n_episodes  (runtime $duration)

CONTEXT (short, from earlier analysis — a promo viewer has none of this):
Previously: $previously
This episode: $summary
Who is who: $speakers
Revealed in this episode: $reveals

EVENTS (id | time | type | text). CAMERA/ACTION/SFX lines describe the same footage as the dialogue around them.
$events

TASK
Find the $max_units strongest STORY UNITS in this episode for 20-60 second vertical promos aimed at viewers who have
never seen the show. A story unit is one continuous dramatic movement: a gripping opening, a turn that raises the
stakes, and a moment to stop on that leaves an urgent unanswered question.

For each unit return EVENT IDS ONLY — never times or durations; the editing software measures and cuts the footage.
- hook_event_ids: 1-2 events that could OPEN the promo and stop a scroll within 3 seconds (a striking line, slap,
  threat, entrance, shocked reaction). The promo will start at, or just before, this event.
- setup_event_id: optional, the event that makes the situation understandable to a stranger ("" if none).
- turn_event_id: the event where the stakes rise or the situation flips.
- cliff_event_ids: 1-3 events to END on, in order of preference. Each must come AFTER the hook, and stopping right
  after it must leave the question unresolved (before the answer, rescue or payoff — never on it).
- viewer_question: the one question a stranger is left asking.
- depends_on_earlier: what a viewer must already know from EARLIER episodes for this unit to make sense ("" if nothing).
- title: a short promo title. angle: one word (e.g. betrayal, rescue, humiliation, romance, revenge, secret).

Prefer units that work without context, differ from each other in situation, and keep the opening and the ending
close enough that the whole unit is roughly 20-60 seconds of footage. Use only IDs from the EVENTS list above.
