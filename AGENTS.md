# AGENTS.md — Shared Project Rules

This file is the source of truth for coding-agent behavior in this repository.
It applies to Antigravity, OpenCode, and any other AI coding agent.

## 1. Project context

Screen Translator is a Windows desktop application that captures all or a
user-selected screen region, recognizes English text, translates it into
Vietnamese, and displays the result in a lightweight floating overlay.

Read `README.md`, `PROJECT_SPEC.md`, `ARCHITECTURE.md`, `ROADMAP.md`,
`AI_AGENT_INSTRUCTIONS.md`, `PERFORMANCE.md`, `ENGINE_SELECTION.md`,
`CONTEXT_AND_GLOSSARY.md`, and `DECISIONS.md` before making architectural
or cross-module changes.

## 2. Non-negotiable product requirements

- Support all three configurable translation engine families: dedicated MT,
  local LLM through Ollama, and Cloud API.
- Keep OCR independent from translation providers.
- Do not add automatic game detection or game-process integration.
- Preserve English-to-Vietnamese as the initial language direction.
- Keep the dashboard separate from background processing; starting translation
  hides or minimizes the dashboard while the overlay and workers continue.
- Keep Gaming Mode resource-conscious. The approximately 1 GB RAM figure is a
  benchmark target, not a guaranteed result.
- Do not silently change scope, architecture, language direction, or engine
  availability.

## 3. Required working method

- Work on one small, testable task at a time.
- Before editing, state the goal, affected files, assumptions, and test plan.
- Inspect the existing implementation before changing it.
- Prefer the smallest change that satisfies the task.
- Do not create the entire application in one pass.
- Do not install dependencies, download models, or change runtime versions
  without explaining the need and obtaining user approval when the change is
  material.
- Do not overwrite user work or discard uncommitted changes.
- After editing, run the narrowest relevant tests, then broader tests if
  appropriate.
- Stop after the task and report results. Wait for user confirmation before
  moving to the next task.

## 4. Architecture boundaries

- UI code must not perform OCR, model inference, or blocking network requests.
- Capture, OCR, text processing, translation providers/router, context,
  storage, resource monitoring, and UI remain separate responsibilities.
- Use a common provider contract for MT, Ollama, and Cloud API.
- Keep cache lookup before provider execution where applicable. Cache keys
  must account for source text, provider, model, and translation-affecting
  settings.
- Use bounded queues, timeouts, cancellation where feasible, and explicit
  error states.
- Do not keep screenshots longer than necessary. Screenshot persistence is
  opt-in unless a documented decision changes this.
- Do not assume Radeon 780M acceleration is available. Verify the backend.

## 5. Performance and privacy

- Prefer CPU OCR in Gaming Mode unless measurement justifies another path.
- Keep local LLM disabled by default in Gaming Mode.
- Avoid loading multiple translation models concurrently.
- Measure peak working set under realistic continuous use; do not claim the
  1 GB target is met without repeatable measurements.
- Report Ollama or other external process memory separately from the app.
- Never log API keys, credentials, or sensitive user content unnecessarily.
- Never send screenshots to a cloud service by default. The user must choose
  a cloud engine and understand what text is transmitted.
- Use `.env.example`; keep `.env`, secrets, model weights, runtime caches,
  and private user data out of Git as appropriate.

## 6. Code quality and tests

- Follow the existing project style and avoid unnecessary abstractions.
- Add or update tests for changed behavior.
- Keep tests deterministic; do not require a live API or large model unless
  the test is explicitly an integration test.
- Handle missing models, unavailable services, timeouts, malformed responses,
  and cancellation without crashing the UI.
- Do not hide errors with broad exception handling or silent fallbacks.
- Update documentation when behavior, configuration, dependencies, or
  architectural decisions change.

## 7. Git safety

- Inspect `git status` before editing or staging.
- Never reset, clean, force-push, or discard changes unless the user explicitly
  requests it.
- Do not commit unless the user asks or the agreed workflow explicitly
  authorizes a commit.
- Keep commits focused and explain their contents.
- If another agent has modified the same files, stop and coordinate rather
  than overwriting its work.

## 8. Required completion report

At the end of each task, report:
1. Goal completed.
2. Files created or changed.
3. Dependencies added or changed.
4. Commands and tests run, with actual results.
5. Known issues or unverified assumptions.
6. Git status if relevant.
7. The single next recommended step.

Do not claim a test passed unless it was actually run and passed.
