# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).
This project uses a version scheme whose major/minor components track the
supported `egui` release (0.36.x targets egui 0.36), while the patch component
is bumped for this crate's own fixes and features within that egui line.


## Release 0.36.4

### Changed

- **`medical-en` and `fast-suggest` are now enabled by default**, alongside the
  existing default `grammar`. Measured cost of the change, on the demo example
  (release, unstripped): `medical-en` adds 316,928 bytes, measured `grammar` →
  `grammar+medical-en`, and the full default feature set takes the binary from
  22,433,280 to 22,829,056 bytes — 21.39 MiB to 21.77 MiB, +1.8%. The benefit is
  much larger: the medical suggestion path goes from 984.3 ms to 5.6 ms per pass
  over the 48-word benchmark corpus (~176x), with top-8 recall unchanged
  (98.9% vs 98.9% over 800 typos). Opt out with `default-features = false`.
- **Suggestion latency.** `suggest` no longer runs spellbook's O(N) ngram
  fallback. The new `fast-suggest` feature keeps spellbook's affix-aware edit
  pass and replaces only the fallback with a precomputed SymSpell delete index
  over the medical vocabulary, consulted solely when the edit pass finds nothing
  (`src/spell_check/fast_suggest.rs`). `prewarm()` now builds that index, so its
  ~136 ms cost (measured on the intermediate 27,756-entry build) is paid at startup rather than on the first right-click that needs
  a fallback.
- **Suggestions now run off the UI thread too.** The right-click suggestion
  lookup — tens of milliseconds typically, over a second for long words — used to
  execute inline when the menu opened, freezing the window. It now runs on its own
  dedicated worker thread, with the menu showing a placeholder until the result
  lands. It is deliberately a second thread rather than a second request type on
  the check worker (which has run off-thread since 0.35.1): that worker coalesces
  by keeping only the newest request per widget id, which is right for text checks
  but would silently drop a suggestion request arriving in the same drain, and a
  separate thread also keeps a slow `suggest` from delaying a check. If the worker
  is unavailable the lookup falls back to computing inline, so the menu can never
  be stranded on the placeholder. On `wasm32`, where there is no thread to offload
  to, both the check and the suggestion lookup run inline as before.
- **Tokenizer digit handling.** A token may now contain digits but must contain
  at least one letter, so `SpO2`, `CO2` and `O2` are single tokens instead of
  `Sp` + `2`, while `38.4` and `120/80` still flag nothing. Leading digit runs
  are kept only for ordinal suffixes (`56714th`, which `en_US.aff`'s
  `COMPOUNDRULE` expects) and trimmed otherwise, so `10mg` checks as `mg`
  rather than flagging a dose. Digit-qualified abbreviations whose letters are
  known (`CD3`, `L2`, `B12`) are accepted; without that rule the digit change
  flagged 6.8% more tokens on a 60k-line clinical corpus instead of 0.4%.
- **`medical.dic` regenerated: 25,703 → 30,257 entries, from sources cleared
  for redistribution.** This happened in two steps, and the figures below say
  which step they were measured on.

  *Sources (final, shipped build).* RxNorm and HPO are read from UMLS 2026AA,
  where both are restriction level 0. **ICD-10-CM is no longer read from UMLS**,
  whose copy carries Category 4 (US) / 3 (non-US) restrictions and was in the
  generator's default source list up to and including 0.36.3; it now comes directly from the CDC/NCHS
  FY2027 release through the generator's `--icd10cm-source`, which was a
  rejected placeholder until now. The swap is nearly lossless: of the headwords
  the UMLS-sourced build had, the shipped build lacks fourteen: four real words
  (`aspergilloma`, `malunion`, `pneumonias`, `verruga`) and ten ICD code or junk
  tokens (`i10`, `j40`, `exclude1` and the like) that should never have been
  entries. The
  generator now reads the release's `MRSAB.RRF` and **refuses to build** if any
  included UMLS source is not level 0, so a restricted source cannot slip into
  a published dictionary again.

  *Discontinued brands (final build).* RxNorm marks a brand obsolete when the
  product leaves the market, and the generator used to drop all of them, though
  clinicians go on writing `Vioxx` and `Seldane` for years. They are now kept,
  **except** those one edit away from a word that is already accepted: RxNorm's
  obsolete brands include `Azinthromycin`, `Ciproflaxacin`, `Citalopraam` and
  `Capropril`, and accepting those would stop the misspelling of the real drug
  from being flagged. Of 3,707 words that come only from obsolete brands
  (hyphen parts included, since those are what the tokenizer looks up), 799
  were screened out and the rest kept; this is where most of the growth from
  27,756 to 30,257 comes from. The screen costs some real names (`Bextra` is
  one edit from `extra`); `--near-miss-report` lists them for review.

  *Measured on the intermediate 27,756-entry build of 2026-12-08 (same
  generator rules, ICD-10-CM still from UMLS, no obsolete brands), and not
  re-measured on the final build because the clinical corpus used is no longer
  available.* Against the real engine, the flagged-token rate on 30,815 distinct
  in-sample clinical tokens fell from 6.19% to 2.33% (−62.4%). The regeneration adds
  hyphen sub-parts as standalone headwords (1,274 previously unreachable
  hyphenated headwords — the engine only ever sees `Cheyne` and `Stokes`, never
  `Cheyne-Stokes`), lowercase twins for capitalised headwords, digit-bearing
  headwords (914; 947 in the final build), and curly-apostrophe handling via `ICONV` so `Tourette's`
  with U+2019 is recognised. Title-case head words with no lower-case twin fell
  from 10,011 to 105: all 105 survivors are two characters, and 90 of them carry
  a digit (`A1`/`B12`-class vitamin, coagulation and complement factors), which
  the generator exempts deliberately through `MIN_DECAPITALISE_LEN = 3`. Of the
  472 curated clinical terms the generator tracks in `MUST_HAVE_TERMS` — 124
  clinical words, 279 abbreviations, 69 delisted brands — the real engine
  accepted 322 before this regeneration and 470 after; within the 279-term
  abbreviation block, 133 became 277
  (DKA/CBC/NPO/PRN/TID/HCV/NICU/G6P among them; only `CoA` and `cAMP` remain
  unmatched), and all 14 known typo strings that had leaked into the previous
  dictionary are rejected again.
- **`medical.aff` grew from 1,061 to 3,387 bytes** to declare the affix flags the
  regenerated `.dic` uses (`E G I M S U X`, where the old `.aff` declared only
  `M S`). The two files must be updated together; a new `.dic` against the old
  `.aff` silently loses every derived form. A test now catches that pairing.
- **The published `.crate` grows by 9 files, it does not shrink.**
  `cargo package --list` reports 23 files for 0.36.3 and 32 here: five
  `benches/`, `src/spell_check/fast_suggest.rs`, `.gitattributes`, `clippy.toml`
  and `rustfmt.toml`. The `exclude` list keeps 11 measurement-only examples out;
  without it this release would publish 43.

- **No declared minimum Rust version.** `rust-version` was removed from
  `Cargo.toml` (0.36.2 had set it to 1.95), so Cargo no longer refuses older
  toolchains up front. The crate is developed and tested on current stable.
- **Stricter lint and format configuration.** The crate now builds clean under
  clippy's `pedantic` and `nursery` groups plus a set of panic-avoidance lints
  (`unwrap_used`, `expect_used`, `indexing_slicing`, `string_slice`,
  `arithmetic_side_effects`, `as_conversions`), configured in `Cargo.toml` and
  `clippy.toml`, and is formatted with the nightly options in `rustfmt.toml`.
  Library code that could previously panic on a poisoned lock or a failed
  worker-thread spawn now degrades instead: a poisoned lock is recovered, and
  if a worker thread cannot be started the check simply does not run
  (suggestions fall back to an inline lookup), with a `log::warn!` as the only
  trace. Applying a context-menu replacement to a byte range that is no longer
  valid now leaves the text unchanged rather than panicking.

### Added

- **`DictionaryStatus` and `dictionary_status()`** — a queryable health report
  for the bundled dictionaries. `Dictionary::new` is all-or-nothing and a base
  dictionary that fails to parse makes the widget fail *open* (nothing flagged),
  which is right for a text field but must not be invisible. Status is
  `NotLoaded`, `Ok`, or a specific `*Failed` variant carrying the parse error.
- **Criterion benchmarks** under `benches/`: `spellcheck` (check/suggest latency
  and dictionary load by word-length bucket and typo class), `suggest_strategy`
  (the effect of spellbook's `with_ngram_suggestions` switch on both latency and
  recall), `suggest_impls` (spellbook vs SymSpell head-to-head), and `hybrid`
  (the shipped design, with top-8 recall reported alongside latency). Note that
  `suggest/<dict>/<bucket>` benchmarks time a **12-word batch**, not one word.
- **`--mesh-file` support in the dictionary generator** (`mesh_source.py`),
  opt-in. A MeSH-sourced build was measured and **rejected** — see below — but
  the source is kept so the measurement can be repeated.

### Fixed

- **Underlines no longer slide off their words while typing.** Check results
  lag the buffer by design — the check is debounced by 0.4 s and, on native,
  runs on a worker thread — and until a fresh result landed the widget painted
  the previous spans at their old byte offsets. Typing ahead of a flagged word
  therefore moved the word but not its underline, which appeared to slide left
  onto unrelated characters (`the quik fox` → `so the quik fox` underlined
  `he q`), and a right-click in that window resolved the wrong word. The widget
  now remembers which text its spans index and, whenever the buffer differs,
  carries them across the edit: spans before the changed region stay, spans
  after it shift by the length difference, and spans the edit touched are
  dropped until the re-check decides afresh — and dropping one always schedules
  that re-check, even if the text then returns to what was last checked (type a
  letter onto a flagged word, backspace it). This happens inside the layouter
  too, because egui applies a keystroke before laying the text out, so the
  underline is correct on the same frame as the keystroke rather than one frame
  late. It is derived from the text alone, so paste, undo, dictation and
  host-side changes to the buffer are covered the same way. Grammar underlines
  get the same treatment.

- **Ctrl+Z no longer "undoes" a click.** egui's `TextEdit` records its undo
  history as `(selection, text)` pairs, so simply clicking elsewhere in the
  field created an undo point, and the next Ctrl+Z moved the caret back while
  leaving the text alone. The widget now handles undo and redo itself (Ctrl+Z,
  Ctrl+Y, Ctrl+Shift+Z and the context menu's Undo), still on egui's own
  history, and steps past entries whose text is unchanged, so one press always
  undoes or redoes an edit. With nothing but caret moves in the history it does
  nothing at all.

- **The default feature set did not build for `wasm32-unknown-unknown`, and
  nothing in CI caught it** — despite the crate advertising WASM support as a
  headline. `getrandom`, reached via `ahash` from both `harper-core` and
  `symspell_rs`, refuses to compile until its `wasm_js` feature is enabled. The
  crate now declares that feature through a target-gated dependency, so wasm
  consumers need no extra configuration, and CI runs a `wasm` clippy job over
  both `--no-default-features` and `--all-features`. The breakage predated this
  release — `grammar` alone already had it — and `fast-suggest` added a second,
  independent path to it.

- **The dictionary generator was not deterministic.** Two runs over identical
  UMLS input produced different `medical.dic` files, differing in 3–6 casing
  entries, because two places built a lookup over a `set` and let first-seen
  order decide which of a word and its lowercase twin to drop — and `set`
  iteration order varies with `PYTHONHASHSEED`. In some runs `HbS` (sickle
  haemoglobin) was silently dropped. Both sites now iterate in a defined order
  with a documented tie-break that keeps the capitalised acronym. Two runs under
  different `PYTHONHASHSEED` values are now byte-identical apart from the
  provenance timestamp, and a test asserts it.
- **The provenance header was parsed as vocabulary.** The generator writes a
  `#`-prefixed header above the word-count line, but `fast_suggest` and two
  measurement helpers skipped a fixed one line and so indexed the header
  fragments *and the entry count itself* as words: `suggest("27757")` returned
  `["27756"]` as a real suggestion. Parsing now mirrors spellbook's own parser,
  which skips `#` lines both before the count and between entries.
- **A missing de-dup reference is now a hard error.** The generator's
  `--exclude-dic` default pointed at a path that does not exist in this
  repository, so the default run logged one line and silently skipped
  de-duplication against `en_US`, producing a 37% larger dictionary. It now
  fails fast, before any UMLS streaming.
- **`--icd10cm-source` was accepted and ignored.** The flag was a placeholder
  that did nothing while looking like it had settled the ICD-10-CM licensing
  question. It is now implemented (see the dictionary entry above).
- **The library's own tests did not compile in release mode.** A test helper
  was gated on `debug_assertions` as well as `test`, so `cargo test --release`
  and plain `cargo bench` (which builds the library's tests) failed with
  "cannot find function `misspelled_spans`". This predates 0.36.3. The gate is
  removed.
- **The wasm suggestion cache recomputed on every frame.** The `wasm32` inline
  path gated on "is the suggestion list empty" rather than on the `computed`
  flag its native counterpart uses, so any word with genuinely no suggestions
  re-ran the full lookup on every frame the menu stayed open — on the single
  browser thread. It now uses the same `computed` gate, treating an empty list
  as the real answer it is.

### Not done, and why

- **MeSH as a dictionary source was rejected.** It looked like the biggest
  coverage win available (+14,600 candidate words, +56.8%), but measured against
  the real engine it raised false accepts by 13.8% relative, and it ships
  `acetominophen` — a genuine misspelling — as a literal MeSH preferred label.
  A dictionary that teaches a typo is worse than one that misses a word.
- **136 chemical/acronym fragment regressions were not chased.** The
  regeneration made some fragmentary forms newly *un*known. Fixing them means
  widening what the generator accepts, and false accepts are the worse failure
  mode for a clinical spell-checker, so the narrower behaviour was kept.
- **No multi-word phrase layer.** The premise was measured and refuted: 97.7% of
  multi-word clinical phrases already pass. The real problem behind the
  symptom was a hyphen tokenisation bug, fixed in the dictionary instead.

### Known issues

- **`medical.dic` is not byte-reproducible across days.** The provenance header
  carries a generation timestamp, so regenerating on a later date always changes
  the file even when the vocabulary is identical. Reproducibility holds within a
  run, not across dates.

## Release 0.36.3

_Entry written retrospectively: the release itself shipped without one._

### Added

- **Opt-in hold-to-dictate control.** `SpellCheckTextEdit::with_dictation`
  takes a `DictationControl` and returns a `DictationTextEdit`, which draws the
  usual spelling editor with a microphone button beside it. It works for both
  `singleline` and `multiline` fields. Nothing changes for existing callers:
  `show()` and the `Widget` impl paint no microphone.
- **The crate draws the control and reports intent; the host does the rest.**
  `DictationTextEdit::show` returns a `DictationTextEditOutput` carrying the
  full `TextEditOutput` as `editor` (caret and galley included), the
  microphone's `Response`, and an optional `DictationIntent` of `Start`,
  `Finish` or `Cancel` for the host to act on once the text borrow ends. The
  host supplies availability (`enabled`, `disabled_reason`) and feedback through
  `DictationUiState` (`Idle`, `Starting`, `Recording`, `Processing`). This crate
  owns no microphone, credentials, networking, LLM or document storage.
- **Interaction.** Hold the primary pointer on the microphone, or Space while
  it has keyboard focus, to start; release to finish, including a release
  outside the button; Escape or loss of application focus cancels instead of
  finishing. Pressing the microphone preserves the field's selection and text
  focus. The microphone sits in a fixed-width gutter, so the field does not
  resize when it appears; it shows on field hover or focus and stays visible
  while a request is active.
- **Host obligation.** The host must cancel its capture if the editor
  disappears from the UI or its target changes while a hold is in progress; the
  widget cannot report a release it is no longer drawn to see.
- New public items re-exported at the crate root: `DictationControl`,
  `DictationIntent`, `DictationTextEdit`, `DictationTextEditOutput` and
  `DictationUiState`.

### Changed

- Crate version bumped to 0.36.3. GUI compatibility is unchanged: it still
  targets `egui`/`eframe` 0.36.2.


## Release 0.36.2

### Changed

- Updated `egui` and `eframe` to 0.36.2 and raised the minimum supported Rust
  version to 1.95.


## Release 0.35.2

### Added

- Re-exported `suggestions(word) -> Vec<String>` at the crate root. It was
  already a public function internally (best-first spelling suggestions from
  the same dictionaries the widget uses, safe to call from any thread), but
  the module holding it is private, so host applications could not reach it.
  Lets hosts build their own correction UI — e.g. a voice-driven "correct
  that" flow — on top of the widget's dictionaries.

## Release 0.35.1

### Added
- `prewarm()` public helper that builds the spelling and grammar engines ahead
  of time (on a background thread natively, eagerly on `wasm32`) so the first
  check does not stall the UI.
- Bundled, optional medical word list (`medical-en` feature) generated from the
  freely redistributable UMLS Metathesaurus sources (RxNorm, ICD-10-CM, HPO).
- `WebAssembly` and `Startup performance` sections in the README, documenting
  the `getrandom` browser-backend configuration required for wasm builds.
- Project metadata for publishing: MPL-2.0 `LICENSE`, `THIRD_PARTY_NOTICES.md`,
  per-source data license documentation, and `docs.rs` all-features metadata.

### Fixed
- Edits applied through the right-click context menu (accepted spelling/grammar
  suggestions, Undo, Cut, Delete) now mark the returned response as changed.
  Previously the buffer was rewritten without setting `response.changed()`, so
  callers that persist the text only when the response reports a change — e.g.
  an app editing a per-frame clone of shared state — silently discarded the
  applied correction on the next frame. (Paste needs no marking: it is delivered
  by egui as a real `Event::Paste` on a later frame and the field marks its own
  response changed then.)
- Pasting from the right-click context menu now replaces the highlighted text
  instead of inserting the clipboard mid-word. A right-click collapses egui's
  real selection to the click point inside the field's render, so the delegated
  paste landed at that caret; the Paste action now restores the captured
  selection (when it still matches the live buffer) before requesting the paste,
  so egui overwrites the selected range as expected.
- The selected text now stays highlighted while the right-click context menu is
  open. egui collapses the field's stored selection to the click point on the
  mouse *press* — one or more frames before the right-click is delivered on
  release — so the selection read at that point was already empty and nothing
  was re-highlighted. Remembering only the immediately previous frame was not
  enough, because egui renders several frames while the button is held and those
  frames overwrote the remembered selection with the collapsed one. The widget
  now freezes the last real selection while any pointer button is down, so it
  survives the full press → hold → release of a right-click and is painted while
  the menu is open.

### Changed
- Restructured the right-click context menu into clearly separated sections: a
  "Fix typo:" (or grammar) header with per-word/per-issue suggestions,
  "Save … to dictionary" / "Ignore for this session", then the standard editing
  actions — Undo, Cut/Copy/Paste/Delete, and Select All — each in its own
  divided group. Undo and Select All drive egui's own text-edit state (mirroring
  Ctrl+Z / Ctrl+A). Suggestions are only ever applied one at a time to the
  clicked word/issue; there is deliberately no bulk "accept all" action, keeping
  the "suggest-only, never mass-autocorrect clinical text" patient-safety
  contract.
- Spell/grammar checks now run on a shared background worker thread on native
  targets instead of inline on the UI thread, so the widget no longer freezes
  while re-checking after the user pauses typing (the previous spans stay
  visible until the fresh ones are ready). `wasm32` keeps the synchronous path
  (no background thread in the browser).
- Migrated to `egui` 0.35, including the new `egui::text::ByteIndex` text-layout
  API.
- Grammar checking (`harper-core`) no longer surfaces its own per-word spelling
  lints; spelling is handled solely by the spellbook/medical/personal
  dictionaries, removing false positives on accepted medical terms.
- Corrected licensing after the medical data source changed from LOINC to the
  UMLS Metathesaurus; the source code is licensed under MPL-2.0 and the bundled
  dictionary data is licensed separately.
- Slimmed the published crate: the Python dictionary generator, IDE config, CI
  config, and privately built (licensed) dictionaries are excluded from the
  package.
