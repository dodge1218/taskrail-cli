# Install and configure

1. **Install.** Python 3.10 or newer is needed; there are no other dependencies.
   - From a checkout: `python -m pip install -e .`
   - Check it worked: `taskrail help`.
2. **Configure providers.** Run `taskrail-onboard`. It writes `~/.taskrail/router.json`.
   - Keys live in env files that the config points to. Never paste a key into a chat.
   - A commented example is in `taskrail/data/router.example.json`. It covers `accounts`, `tiers`, `pools`,
     `task_classes` and `daily_token_cap`.
3. **Optional:**
   - Install the agent skills: copy `skills/<name>/` into your runtime's skills folder. The folders are listed in
     `taskrail help`.
   - Measure first, if you like: `taskrail optimize` reports where your current workflow spends. It changes nothing.
4. **Version and upgrades.**
   - Check the version with `taskrail help`.
   - Upgrades keep `~/.taskrail/` (configuration, ledgers and the savings ledger).
