# Security Policy

[English](SECURITY.en.md) | [简体中文](SECURITY.md)

## Supported versions

The current CFDAutoPipe version is **v1.7.7**. This is an early-maintenance project: security fixes are handled on the latest `main` branch on a best-effort basis. **There is no LTS branch, fixed response target or deployment SLA, and there is no bug-bounty programme.** This project is not a security-certified product and offers no security-compliance certification.

## Reporting a vulnerability

Please report security issues **privately**, for example through the repository's GitHub **Security → Advisories → Report a vulnerability** form. Do not open a public issue containing exploit details, credentials, private logs or personal data.

Include only the information needed to reproduce and assess the issue:

- affected version/commit and operating system;
- a minimal description of the impact and reproduction steps;
- whether the issue involves the core library, the read-only workbench API/UI, MCP tools, document normalization, the community problem/recipe validator or packaging.

Never send real API keys, tokens, cookies, private keys, customer data, private run logs or licensed ANSYS / STAR-CCM+ output. Use synthetic values and redact local paths.

We acknowledge reports, coordinate fixes and agree on disclosure timing on a best-effort basis; no specific response or fix deadline is promised.

## Scope and safe operation

- The project is a local CFD evidence-recording and workflow toolkit. Real meshing or solving requires a locally installed, licensed commercial solver (**Ansys Fluent** or **Siemens STAR-CCM+**) and explicit user approval; it is not a hosted compute service and does not distribute solvers or licences.
- **The current main workbench is the DSH read-only workbench and its local read-only Workbench API** (default loopback address `127.0.0.1:8765`). The read-only workbench/API is designed to bind to **loopback only** and has **no built-in authentication or TLS**. Do not expose it directly on a network interface; if network/remote access is genuinely required, put independent authentication, authorisation and transport security in front of it and accept the exposure risk. Apart from the single controlled user-confirmed focus-metrics write, the main workbench exposes no compute/solver-control endpoint.
- `webui/` is the **older NiceGUI workbench prototype (`legacy`)**, not the current main workbench. If it is still run, it must likewise not be exposed to a network and must not be treated as the current read-only workbench security boundary.
- **Do not run untrusted case files, documents or third-party solver adapters without reviewing them.** Document normalization is read-only classification and metadata inspection, not a virus scan, licence check or guarantee of safety; it does not execute macros/links and cannot prove content is safe.
- The offline public-file scanner in the problem/recipe validator, document checks and hash checks are **local heuristics/integrity checks**, not antivirus or security scanners or security certification, and cannot replace GitHub secret scanning, dependency scanning or human security review. A hash establishes byte identity only, not safety or correctness.
- The fake backend and offline tests verify orchestration/data contracts only, not physical accuracy; real-solver approval records are caller-declared and bound to config/budget, **not authentication, a digital signature or an authorisation system**.
- Third-party dependencies and commercial solver software (Fluent/STAR-CCM+) are governed by their own licences and security processes; report issues in those components upstream.
