---
# Copy to NN-name.md (files starting with "_" are ignored), or use "Design with AI" in the settings UI.
title: Section Title
page: day                   # which page of the paper (ids in sections/pages.yaml)
order: 50                   # position on that page
# Either a zero-token generator…
# generator: news
# options: {...}            # see the generator's DEFAULT_OPTIONS
# …or an AI agent:
servers: [homeserver]
tools: [homeserver.caldav_*] # "server.tool" names or globs; omit for every tool on those servers
instructions: |              # optional, just for this section
  Be brief. Only what needs action.
# model: provider/model     # optional per-section model
max_cards: 4
# weekdays: [mon]
---
Plain-English brief for the reporter agent: what to look up, what matters, what to skip.
