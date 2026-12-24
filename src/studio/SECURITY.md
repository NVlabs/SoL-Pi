# Security Policy

SoL-Studio runs with the filesystem, process, network and credential permissions of the client that starts it. It is not a sandbox or a permission boundary.

- Tools run code, build scripts and project files supplied by the model. Use SoL-Studio only with projects you trust.
- The workspace sets the working directory. It does not limit which files the code can read or write.
- Logs in `.studio/` can hold tool arguments, returned text and images. Keep secrets out of the project and out of tool arguments, and do not commit `.studio/`.

## Reporting a vulnerability

Use the repository's GitHub Security Advisories page to submit a private report. Do not open a public issue for a suspected vulnerability.

Include the affected version or commit, the client and profile, the impact, reproduction steps and any mitigation you know of.
