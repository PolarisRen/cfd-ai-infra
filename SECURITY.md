# Security Policy

[English](SECURITY.md) | [简体中文](SECURITY.zh-CN.md)

## Supported versions

CFDAutoPipe is currently pre-1.0. Security fixes are made on the latest `main`
branch on a best-effort basis; no long-term-support branches are promised yet.

## Reporting a vulnerability

Please report security issues **privately**, for example through the repository's
GitHub **Security → Advisories → Report a vulnerability** form once the
repository is public. Do not open a public issue containing exploit details,
credentials, private logs or personal data.

Include only the information needed to reproduce and assess the issue:

- affected version/commit and operating system;
- a minimal description of the impact and reproduction steps;
- whether the issue involves the core library, the read-only workbench, MCP
  tools, document normalization, the community problem/recipe validator or
  packaging.

Never send real API keys, tokens, cookies, private keys, customer data, private
run logs or licensed ANSYS output. Use synthetic values and redact local paths.

We will acknowledge reports on a best-effort basis, coordinate a fix and agree
on disclosure timing with the reporter. There is no bug-bounty programme.

## Scope and safe operation

- The project is a local CFD workflow toolkit. Real meshing or solving requires
  a licensed ANSYS installation and explicit user approval; it is not a hosted
  compute service.
- The read-only workbench is intended to bind to loopback. If you expose it on
  a network interface, put authentication and transport security in front of it.
- Do not run untrusted case files, documents or third-party solver adapters
  without reviewing them. Document normalization is read-only classification
  and metadata inspection, not a virus scan, licence check or guarantee of
  safety; macros/links are not executed.
- The offline public-file scanner in the problem/recipe validator is a local
  heuristic and cannot replace GitHub secret scanning or human review.
- Third-party dependencies and ANSYS software are governed by their own
  licences and security processes. Report issues in those components upstream.
