"""Portable MAP_PR_AI entry point (shared with installed wheel)."""
from projectmap.launcher import entrypoint, main

if __name__=="__main__":
    raise SystemExit(entrypoint())
