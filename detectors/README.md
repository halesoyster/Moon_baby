# detectors/

Pattern-detection jobs for moon_baby. Each detector subclasses `Detector`
(in `base.py`) and implements two methods:

- `should_fire(family_id, conn, config)` — query the event store, return
  `(True, context_dict)` if the detector should fire, `(False, None)` to skip.
- `compose_message(family_row, context_dict)` — produce the Telegram message
  text. Plain text / Telegram Markdown only.

The base class `run()` handles everything else: quiet-hours enforcement,
dedup, pending_memories insert, Telegram dispatch, last_fired_at update,
audit_log write.

## Scheduler

Detectors use a plain `asyncio` background loop (not APScheduler). Each
detector file exposes a `start_scheduler()` coroutine that loops indefinitely
with `asyncio.sleep`. This is launched as an `asyncio.create_task` from the
FastAPI lifespan in `api/main.py`.

**Why not APScheduler?** At PoC/Alpha scale (1–5 families), the overhead of
a full scheduler library isn't justified. The asyncio loop is easier to test
(just call `run_for_all_families` directly), has no external dependency, and
is trivially replaced with APScheduler later if we need cron-style per-family
firing times at different clock hours (e.g., `vitamin_d` at 9am local per
family). That migration is a Sprint 3 item.

## Detector registry

| detector_id      | File                  | Schedule        | Trigger condition                        |
|------------------|-----------------------|-----------------|------------------------------------------|
| `feed_gap`       | `feed_gap.py`         | every 30 min    | gap since last feed > threshold (hrs)    |
| `feed_count_eod` | `feed_count_eod.py`   | daily 8pm local | always fires; reports day's feed count   |
| `diaper_wet_low` | `diaper_wet_low.py`   | daily 6pm local | today's wet diaper count < 6             |
| `awake_window`   | `awake_window.py`     | every 15 min    | time since last sleep_end > age limit    |
| `vitamin_d`      | `vitamin_d.py`        | daily 9am local | breastfeeding/combo families; daily      |
| `vitamin_k`      | `vitamin_k.py`        | daily 9am local | same as vitamin_d; auto-disables at 90d  |
| `data_freshness` | `data_freshness.py`   | every hour      | any event_type with no log in 3hr window |

All detectors are seeded in `scripts/provision_user.py` for every new family.
Thresholds can be tuned by the threshold-evolution flow (Sprint 2 §7).
