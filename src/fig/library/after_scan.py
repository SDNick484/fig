# One job kind per line, as "kind". Append at the end. Each is added to the job queue, with
# the key "" and priority 0, after every finished library scan, even one that changed nothing.
AFTER_SCAN: list[str] = [
    # "example",
    "moodbar_backfill",
    "cover_check",
]
