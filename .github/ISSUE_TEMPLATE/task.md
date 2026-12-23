---
name: Task
about: Track a configuration, documentation, or lab task
title: "[task] <concise summary>"
labels: enhancement
---

## Area

- [ ] `infrastructure`
- [ ] `docs`
- [ ] `ci`
- [ ] `etl`
- [ ] `observability`

## Objective

Describe what needs to be done and link any relevant section in `docs/SCOPE.md`.

## Acceptance Criteria

- [ ] Changes are placed under the approved layout (`infrastructure/`, `src/`, `scripts/`, `docs/`, `deliverables/`).
- [ ] Docs synchronized if ports, volumes, schemas, or error codes changed.
- [ ] `make check` passes locally and in CI.
