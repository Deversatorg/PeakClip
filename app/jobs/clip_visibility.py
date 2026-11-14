"""Visibility of clips from a run that has failed.

The run remains in history; its files and rows remain for expiry cleanup.
"""


def available(job):
    return job is not None and job.status != "error"


def clips(job):
    return list((job.result or {}).get("clips") or []) if available(job) else []
