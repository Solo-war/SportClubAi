# Premium Fitness Redesign Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give every client-facing Vue screen a cohesive premium fitness look with a dark graphite palette, lime accents, clear typography, and responsive layouts.

**Architecture:** Keep Vue Router, existing page components, API contracts, and interaction logic. Add shared design tokens and reusable global primitives in `App.vue` or a focused stylesheet imported by `main.js`; migrate each existing screen group to those shared styles without introducing a UI dependency.

**Tech Stack:** Vue 3, Vue Router, JavaScript, CSS, Vite, Playwright.

**Spec:** Product direction approved in chat on 2026-12-11: apply the selected premium fitness direction to all client screens, preserving their behavior.

## Global Constraints

- Apply the redesign to `/`, `/app`, `/app/login`, `/app/questionnaire`, `/app/profile`, `/app/plans/new`, `/app/plans/requests/:requestId`, and `/app/plans/current`.
- Preserve existing route paths, accessible names, form semantics, API calls, loading/error states, and plan behavior.
- Use a dark graphite base, lime accent, high-contrast text, and responsive layouts; keep keyboard focus clearly visible.
- Do not add a component library, change backend/API behavior, or add decorative data that looks like real user progress.

## Review Focus

- Existing forms stay legible and usable on narrow screens — verify questionnaire and login at mobile viewport.
- Selected plan, disabled/pending action, error, and success states remain visually distinct — verify plan request and publication flows.
- Shared styles do not leak across screens or override native input states — verify all client routes and keyboard focus.
- Reduced-motion preferences are respected for any transitions — test with `prefers-reduced-motion: reduce`.
- Long Russian labels, diagnostics, and IRI fallback text do not overflow — test representative questionnaire and diagnostic screens.

---

### Task 1: Define shared premium theme and page shell

**Files:**
- Modify: `src/App.vue`
- Modify: `src/main.js` only if extracting and importing a stylesheet
- Create: `src/styles/theme.css` if styles are extracted
- Test: `tests/browser/questionnaire.spec.js`

**Interfaces:**
- Produces CSS custom properties for page background, surface, elevated surface, primary text, muted text, lime accent, border, danger, success, radius, and focus ring.
- Produces reusable `.cabinet`, `.form-panel`, `.form-actions`, button, field, link, status, and responsive layout rules.

- [ ] Add/extend a browser assertion that the app shell is present at `/app/login`, the primary action remains keyboard focusable, and content fits at a 390px viewport.
- [ ] Run `CHROMIUM_PATH=/snap/bin/chromium npx playwright test tests/browser/questionnaire.spec.js --grep "мобильный каркас"`; confirm RED because the theme/shell assertion is not present.
- [ ] Implement shared tokens and primitives: graphite `#111410`/`#1A1E19`, elevated surfaces `#222820`, lime `#C7F36B`, primary text `#F4F6F0`, muted text `#A6B09F`; adapt as needed to maintain WCAG AA contrast.
- [ ] Keep existing semantic markup and establish a centered responsive shell with consistent spacing, surface borders, and focus-visible treatment.
- [ ] Run the focused Playwright test and `npm run build`; confirm PASS.
- [ ] Commit as `style: add premium fitness theme primitives`.

### Task 2: Restyle entry and questionnaire screens

**Files:**
- Modify: `src/HomeView.vue`
- Modify: `src/LoginView.vue`
- Modify: `src/QuestionnaireView.vue`
- Test: `tests/browser/questionnaire.spec.js`

**Interfaces:** Consume shared theme primitives from Task 1; keep all existing field labels and form submission behavior.

- [ ] Add assertions for the login and questionnaire visual states at desktop and mobile widths, including checked radio/checkbox, alert, and disabled submit states.
- [ ] Run the focused questionnaire browser tests; confirm the new visual assertions fail before styling.
- [ ] Restyle entry and login as a compact welcome/auth surface; group questionnaire fields into readable sections and style choice controls with clear checked states.
- [ ] Preserve loading, draft, validation, retry, and conflict messages with accessible contrast and existing roles.
- [ ] Run `CHROMIUM_PATH=/snap/bin/chromium npx playwright test tests/browser/questionnaire.spec.js` and `npm run build`; confirm PASS.
- [ ] Commit as `style: redesign entry and questionnaire screens`.

### Task 3: Restyle profile and plan selection/result screens

**Files:**
- Modify: `src/ProfileView.vue`
- Modify: `src/PlanOptions.vue`
- Modify: `src/PlanRequestView.vue`
- Test: `tests/browser/plan-requests.spec.js`
- Test: `tests/browser/plan-generation-live.spec.js`

**Interfaces:** Keep plan option data, diagnostics, selection controls, and route/API behavior unchanged.

- [ ] Add browser assertions for selected/unselected plan cards, error/review states, readable diagnostic text, and mobile stacking.
- [ ] Run the focused tests and verify the new visual assertions fail before styling.
- [ ] Present profile information as compact summary cards; make plan duration and selection state the strongest card elements; style manual-review and exclusion diagnostics distinctly.
- [ ] Keep selection state available through `aria-pressed` and status announcements; do not imply publication until the existing confirm action succeeds.
- [ ] Run `CHROMIUM_PATH=/snap/bin/chromium npx playwright test tests/browser/plan-requests.spec.js tests/browser/plan-generation-live.spec.js` and `npm run build`; confirm PASS.
- [ ] Commit as `style: redesign profile and plan selection`.

### Task 4: Restyle current plan and finish responsive/accessibility pass

**Files:**
- Modify: `src/CurrentPlanView.vue`
- Modify: shared theme stylesheet or `src/App.vue`
- Test: `tests/browser/plan-publication.spec.js`
- Test: `tests/browser/plan-publication-live.spec.js`
- Test: all `tests/browser/*.spec.js`

**Interfaces:** Consume existing plan status, execution permission, reason codes, and revalidation controls without changing behavior.

- [ ] Add assertions for active, paused, revalidation-required, and service-unavailable states at desktop and mobile widths.
- [ ] Run focused publication tests and verify visual assertions fail before styling.
- [ ] Style the current plan as a clear weekly schedule with prominent session duration, prescription details, and distinct status/action areas.
- [ ] Check contrast for lime-on-graphite and muted text; preserve focus visibility and honor reduced-motion settings for transitions.
- [ ] Run all browser tests, `npm run build`, and `git diff --check`; confirm PASS.
- [ ] Commit as `style: finish current plan and responsive polish`.

### Task 5: Final visual acceptance

**Files:**
- Test: `tests/browser/*.spec.js`
- Modify only if fixing discovered styling regressions

- [ ] Run `CHROMIUM_PATH=/snap/bin/chromium npx playwright test`; expect every browser scenario to pass.
- [ ] Run `npm run build`; expect Vite production build success.
- [ ] Inspect all client routes at 390px and desktop widths; verify no horizontal overflow, clipped labels, or low-contrast text.
- [ ] Run `git diff --check` and commit any isolated acceptance fixes with a descriptive message.

## Self-review

- Scope covers every current client route and the components that render them; staff screens do not exist in the current router and are out of scope.
- Existing API behavior, state transitions, and route names remain owned by existing Vue logic; tasks touch styling and minimal class/semantic hooks only.
- Tests are attached to current browser scenarios. New test titles/selectors should be added only where missing; avoid test-only selectors if an accessible role or existing semantic class is sufficient.
- No image or icon dependency is required for this pass; the visual identity comes from typography, spacing, surfaces, and color.
- Sequential order is intentional: shared tokens first, then screen groups, then current-plan states and acceptance. Multiple tasks edit shared CSS and therefore should not run concurrently.
