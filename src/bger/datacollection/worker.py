"""
Scheduler: runs the OpenCaseLaw sync every day at 08:00 Swiss time.

Run it next to the app:
  python -m bger.datacollection.worker          # waits for 08:00 every day
  python -m bger.datacollection.worker --now    # also runs one sync immediately on start

Env:
  SYNC_HOUR / SYNC_MINUTE   default 8 / 0
  SYNC_DAYS                 look-back window per run, default 3 (overlap catches missed days)
"""

import logging
import os
import sys

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

from bger.datacollection.sync import run_sync

TZ = "Europe/Zurich"
HOUR = int(os.environ.get("SYNC_HOUR", 8))
MINUTE = int(os.environ.get("SYNC_MINUTE", 0))
DAYS = int(os.environ.get("SYNC_DAYS", 3))

log = logging.getLogger("bger-worker")


def job():
    try:
        run_sync(days=DAYS)
    except Exception:
        log.exception("Sync run failed; will retry at the next scheduled time")


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if "--now" in sys.argv:
        job()
    scheduler = BlockingScheduler(timezone=TZ)
    scheduler.add_job(
        job,
        CronTrigger(hour=HOUR, minute=MINUTE, timezone=TZ),
        id="opencaselaw-sync",
        coalesce=True,  # if several runs were missed, run once
        misfire_grace_time=3600,  # still run if the machine was busy/asleep for < 1h
        max_instances=1,
    )
    log.info("Scheduled daily sync at %02d:%02d %s", HOUR, MINUTE, TZ)
    scheduler.start()


if __name__ == "__main__":
    main()
