# Contributing

We welcome pull requests that make the swarm cheaper, faster or more reliable on long software tasks, and fixes of any size.

## Pull Request Requirements

Your PR should:

- Keep the package on the Python standard library, and keep Pi unmodified: workers load Pi and SoL-Pi through their public interfaces.
- Pass the complete test suite (`python3 -m unittest discover -s tests` and `node --test tests/*.mjs`) and add tests for the behavior it changes. Tests must not call a real model; use the fake Pi and the local provider servers under `tests/`.
- Explain what changes for a run: cost, score, wall-clock time or reliability, with measurements where available, and any trade-offs.
- Document new configuration keys in [docs/configuration.md](docs/configuration.md) and new behavior in [docs/architecture.md](docs/architecture.md).

Changes to the coordinator or worker prompts change the configuration behind the published results. Describe such changes separately, with measurements.

## Benchmarking

Our team can help benchmark changes that affect cost or score, and will report the results with the evaluated change.

## Contributor Recognition

Authors of accepted PRs will be credited as Contributors in the project documentation.
