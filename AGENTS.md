# AGENTS.md

Rules and context for agents working on Web Access for NVDA.

## Project

An NVDA add-on (`addon/globalPlugins/webAccess`) that adds "web modules" for complex web sites.
A web module holds rules that match elements of a browse mode document (virtual buffer) and attach
quick navigation, gestures, zones, mutations (role or level changes), auto actions and
sub-modules to them.

- Minimum NVDA version: 2024.1. Last tested: see `buildVars.py`. Do not use an NVDA API that is
  missing from 2024.1 without a fallback (for example `gui.message.MessageDialog`, available from
  2025.1).
- The NVDA core source is a reference for any assumption on its APIs: check signatures,
  threading rules and behavior there, not from memory. Cite `file:line` of NVDA core in commit
  messages when a fix depends on it. Its location depends on the machine: ask if unknown.
- `addon/globalPlugins/webAccess/lib/` is vendored third-party code (markdown2, packaging): do not
  edit or review it.

### Layout

| Path | Role |
|---|---|
| `__init__.py` | Global plugin: initialization, monkey-patches (event executer, `prePopup`, gesture maps) and their restoration on `terminate` |
| `overlay.py` | `WebAccessBmdti` (browse mode tree interceptor), its helper, overlay classes, quick navigation, zone restrictions |
| `nodeHandler.py` | `NodeManager` / `NodeField`: tree of nodes parsed from the virtual buffer XML |
| `nodeMatching.py`, `cssSelectors.py`, `criteriaExpressions.py` | Matching of criteria on nodes (pure Python, unit tested) |
| `ruleHandler/` | `RuleManager`, `Rule`, `Criteria`, `Selector`, `Result`, `Zone`, properties, gestures, mutations |
| `webModuleHandler/` | `WebModule` (data layers), loading, saving, `dataRecovery` (migration of the data format) |
| `store/` | Storage of web modules: user config, scratchpad, other add-ons |
| `profiles.py` | NVDA configuration profiles embedded in web modules |
| `webAppScheduler.py`, `updateThrottle.py` | Background analysis thread and throttling of document updates |
| `gui/` | wxPython dialogs: rule manager and editors, web module editor, inspector, settings |
| `tests/unit/` | Unit tests, run without NVDA (see `tests/unit/conftest.py`) |

## Environment

Managed with [uv](https://docs.astral.sh/uv/). Development dependencies are in the `dev` group of
`pyproject.toml`, locked in `uv.lock`. `configobj` is pinned to the same Git revision as NVDA.

```sh
uv sync            # Create .venv and install the dependencies
uv run pytest      # Unit tests
uv run scons       # Build the .nvda-addon package
uv run scons pot   # Update the translation template
uv run prek install            # Run the checks of .pre-commit-config.yaml on each commit
uv run prek run --all-files    # Run them on all files
```

Use `uv add --dev` to add a dependency, never `pip install`. Keep `requires-python` aligned with the
Python version of the targeted NVDA releases.

## Git workflow

- `develop` is the main branch. `master` is stale: never branch from it, never target it.
- Always `git fetch origin` then create branches from `origin/develop`.
- Branch names: `fix/<kebab-case>` for fixes, `feature/<kebab-case>` for features. One branch per
  fix or feature, with a single topic.
- Pull requests target `develop` and are merged with squash merges.
- Stacked pull requests: before force-pushing a reordered stack, first retarget the base of every
  affected pull request. Otherwise GitHub marks pull requests as merged irreversibly and deletes
  their branches. After squash-merging one of them, rebase the next with
  `git rebase --onto origin/develop <old parent tip>`.
- Do not push to `develop` directly unless explicitly asked.

## Commits

- Messages in English. Subject: `Area: Imperative summary` (areas such as `Rules`, `Nodes`,
  `Overlay`, `Browse mode`, `Store`, `WebModules`, `Data recovery`, `GUI`, `Rule editor`,
  `Rule manager`, `Init`, `Scheduler`, `Updates`, `Tests`, `Build`, `CI`).
- Body wrapped at about 72 columns, detailed: the bug or need, its user-visible impact, the root
  cause, and the fix.
- Never name or describe client web modules, their sites or their content in commits, pull requests,
  issues or any file of this repository. Describe real-world testing generically (for example "a
  set of real-world web modules").

## Code

- Code, comments and identifiers in English. Indent with tabs. Lint and format with
  ruff (configured in `pyproject.toml`, run by prek). Fix its findings in the code rather than
  silencing them with `# noqa`. Code must run on Python 3.11 (NVDA 2024.1).
- Do not over-comment: comment only what the code cannot say (the why, a non-obvious constraint).
- Translatable strings:
  - Wrap them with `_()` before formatting: `_("Found {count} results").format(count=n)`, never
    `_("...".format(...))` nor `_(f"...")`.
  - Use named placeholders, `ngettext` / `npgettext` for plurals, and do not concatenate
    translated fragments.
  - Precede each one with a `# Translators:` comment, on the line right before the string literal
    itself (inside the call if it spans several lines, before the message of `pgettext`):
    xgettext ignores it otherwise.
  - Escape `&` as `&&` in names inserted in menu labels.
- Message boxes: do not call `gui.messageBox` (deprecated since NVDA 2025.1) nor `wx.MessageBox`
  directly. Use the add-on helper that falls back for NVDA 2024.x, and pass the current dialog as
  `parent`.
- Prefer public NVDA APIs. When a private one is unavoidable (`_captureFunc`,
  `_dynamicClassCache`, `_lastFindText`…), access it on the right object, and never write to an
  attribute NVDA owns (use an add-on specific attribute instead).
- Every monkey-patch must be restored on `terminate`, in a way that cannot be skipped by an
  earlier failure.

### Threading

NVDA requires COM / IAccessible objects, wxPython, speech and `api.processPendingEvents` to be used
on the main thread. The add-on runs code on other threads:

- the scheduler thread (`webAppScheduler`), which parses the virtual buffer and evaluates rules;
- the input hook thread, for `getScript` / `getAlternativeScript` and gesture capture functions.

On these threads, do not load web modules, query NVDAObjects, window titles or URLs, nor touch wx
controls. Cache what is needed from the main thread, and defer the rest with `wx.CallAfter`,
`core.callLater` or `queueHandler`. Do not use `threading.Timer`. Do not use `time.sleep` on the
main thread.

### Performance

Rule evaluation runs after every document update, and some overrides run on every caret move or
event. On these paths, avoid repeated parsing, imports, COM calls and full tree walks. Cache per
update cycle, and invalidate on `load`.

### Data format

Web modules are JSON files. When changing their structure or the meaning of a field:

- bump `FORMAT_VERSION_STR` and, if the API changes, `API_VERSION`, with a changelog line, in
  `webModuleHandler/webModule.py`;
- add a `recoverFrom_x_to_y` step in `webModuleHandler/dataRecovery/__init__.py`, even if there is
  nothing to convert, so that older versions refuse newer files instead of misbehaving;
- keep the loading of a web module tolerant: an invalid rule or an unknown value must be reported
  and skipped, not prevent the whole web module from loading.

## Tests

- Run `uv run pytest` before committing. The whole suite must pass.
- Add unit tests for any change in code that can run without NVDA (matching, selectors,
  expressions, data recovery, rule properties…). Write plain pytest functions with `assert`,
  `parametrize` for tables of cases, and the fixtures of `tests/unit/conftest.py` (`ruleHandler`
  and `nodeHandler` load these modules with NVDA stubs) and helpers of `tests/unit/support.py`.
  Do not import from another test module.
- Register stubs in `sys.modules` only through the `stubs` fixture or `monkeypatch`, so that they
  are removed after the test module.
- A test must exercise the add-on code: do not test a stub, the standard library, or restate a
  trivial implementation.
- Changes depending on NVDA at runtime (overlay, threading, GUI) cannot be unit tested: say so,
  and list what needs a manual test in NVDA.
