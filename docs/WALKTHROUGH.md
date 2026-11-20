# 3-minute walkthrough script

> Confidentiality: character names and labels from Kuku's script are replaced with placeholders (Ana, Mara, Owen…) in this public copy. The unredacted version is in the private submission.

Record locally (screen + voice). The video shows Kuku's screenplay content, so share it
**unlisted** and only through the submission form.

| Time | Screen | Say |
|---|---|---|
| 0:00–0:20 | Promos page, slate + posting plan | "Kuku editors watch every episode to find promos. HookForge reads the screenplay and returns exact clips — episode, in and out points — that hook in 3 seconds, end on a cliffhanger and make sense cold. This is the full 50-episode pack." |
| 0:20–0:45 | Series intelligence: intensity strip, arcs, reveal registry | "First it understands the series: who's who — including aliases like 'Lady in Red Coat' being Mara — the arcs, and when the audience learns each secret. That timeline is what spoiler control uses." |
| 0:45–1:30 | Open slot-1 promo dossier: storyboard, segment table, hook/cliff, evidence | "Every promo is grounded: the model can only name screenplay event IDs; code turns them into timecodes, snaps cuts so no line is cut mid-sentence, and counts footage once even though camera, action and dialogue overlap. Hook at 0.4 s, cliffhanger here, and the evidence in playback order." |
| 1:30–2:00 | Zero-context panel, spoiler panel, a cross-episode trailer with an integrity flag | "The new-viewer test is blinded — the model only sees the clip. Spoiler level comes from the reveal registry. For joined clips it flags misleading cuts, like a reaction from one episode after a line from another." |
| 2:00–2:20 | Toggle Individual ranking vs Recommended slate; switch spoiler mode | "Ranking alone gives near-duplicates of the same scene. The slate trades a little score for new angles and orders them: premise first, twists later." |
| 2:20–2:40 | Cut-point lab; reject with 'weak hook' → ranking changes | "Editors stay in control: alternative cuts, and feedback that changes ranking through visible rules." |
| 2:40–3:00 | Quality page; New run with provider switch | "Quality page: zero hard-rule violations, what got rejected and where it's weak. It reruns on any new pack, and the model is a config switch — Gemini here, Claude or a local model without code changes." |
