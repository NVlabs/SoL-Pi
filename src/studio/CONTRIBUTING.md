# Contributing

Bug reports and pull requests are welcome.

- Describe the workflow, the profile and the engine versions involved.
- Add or update a test in `tests/` for a change in behavior. `python3 tests/check_connection.py` and `python3 -m unittest discover -s tests -p test_discovery.py` need no external engine; `npm test` needs the engines listed in `docs/MANUAL_SETUP.md`.
- When a tool's name, description or arguments change, update the matching file in `schema/`.
- Give new code files the SPDX header used in this repository. Files in `templates/` are copied into user projects and stay without it.
- Dependencies must allow use in an MIT-licensed project. List new ones in `THIRD_PARTY_NOTICES.md`.
