---
title: Homelab
page: day
order: 50
servers: [homeserver]
tools: [arr_get_stack_health, arr_get_queue, arr_get_calendar, k8s_events_list, k8s_nodes_top]
max_cards: 3
---
A short homelab status. Only report what needs me:

- Failing health checks, warning events in the cluster, nodes under memory/CPU pressure.
- Downloads that are stalled or failed.

If everything is healthy, one "brief" card: "All systems normal".
Then a "brief" card of new episodes and films arriving this week (from arr_get_calendar), so I know what's on.
