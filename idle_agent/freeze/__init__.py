"""Freezing the user's apps while the model works (docs/design.md §4-bis).

snapshot  what runs on the Mac right now (ps, lsappinfo, event taps, power assertions)
never     the never-freeze list: built in, from the configuration, from the menu bar app
select    pure decision: which apps would be frozen, and why the others are not
state     the state file and the lock shared by the agent, the watchdog and the CLI
freezer   SIGSTOP / SIGCONT, always through the state file
watchdog  a detached process that thaws when the agent dies, hangs, or the user comes back
"""
