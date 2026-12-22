# egui_spellcheck

`egui_spellcheck` provides a native-Rust [`egui`](https://github.com/emilk/egui)
text-editing widget with embedded Hunspell spelling dictionaries and optional
grammar hints. It works without native FFI, runtime file access, or network
access, which makes it suitable for desktop and WebAssembly applications (see
[WebAssembly](#webassembly); the `getrandom` backend the default features need
on the web is selected for you).

[`SpellCheckTextEdit`] mirrors `egui::TextEdit`'s builder-style API while
underlining misspelled words and offering suggestions in its context menu.

This project began as a widget for a few personal medical projects, hence the 
medical terminology and grammar hints.

Screenshot in action (`examples/spellcheck_demo.rs`)
![Screenshot of program](https://raw.githubusercontent.com/STocidlowski/egui_spellcheck/master/examples/screenshot.png)


## Example
```no_run
use egui_spellcheck::SpellCheckTextEdit;
fn note_editor(ui: &mut egui::Ui, note: &mut String) {
    egui::CentralPanel::default().show(ui, |ui| {
        SpellCheckTextEdit::multiline(note)
            .hint_text("Clinical note")
            .desired_width(f32::INFINITY)
            .desired_rows(8)
            .show(ui);
    });
}
```

All three features — `grammar`, `medical-en` and `fast-suggest` — are on by
default. Use `default-features = false` to build a spelling-only widget, and add
back individually whatever you need.


## Features

- A `TextEdit`-style builder API for single-line and multi-line editors.
- Misspelled words are underlined and receive suggestions in a structured
  right-click context menu that also includes dictionary actions and the
  standard editing commands (Undo, Cut/Copy/Paste/Delete, Select All).
- Personal words persist in egui's storage; ignored words are kept for the
  current session.
- A bundled medical word list, enabled by default with the `medical-en`
  feature.
- Grammar checks, enabled by default with the `grammar` feature.
- No automatic text replacement: users explicitly select every suggestion.
- An optional hold-to-dictate microphone control; see
  [Optional hold-to-dictate](#optional-hold-to-dictate).

## Installation

```toml
[dependencies]
egui_spellcheck = "0.36.4"
```

For a spelling-only widget, with no grammar engine, medical word list or fast
suggestion index:

```toml
[dependencies]
egui_spellcheck = { version = "0.36.4", default-features = false }
```

## Usage

```rust
use egui_spellcheck::SpellCheckTextEdit;

fn note_editor(ui: &mut egui::Ui, note: &mut String) {
    SpellCheckTextEdit::multiline(note)
        .hint_text("Clinical note")
        .desired_width(f32::INFINITY)
        .desired_rows(8)
        .id_salt("clinical-note")
        .show(ui);
}
```

Use `SpellCheckTextEdit::singleline` for a one-line field. The widget also
implements `egui::Widget` when only an `egui::Response` is needed.

## Optional hold-to-dictate

Added in 0.36.3. An opt-in UI API; existing `show()` and `Widget` callers paint
no microphone.

```rust,ignore
use egui_spellcheck::{DictationControl, SpellCheckTextEdit};
let output = SpellCheckTextEdit::multiline(text)
    .with_dictation(DictationControl::default())
    .show(ui);
// The host handles output.intent (Start, Finish, Cancel) after the text borrow ends.
// output.editor preserves the full TextEditOutput, caret and galley.
```

The same wrapper accepts `singleline`. The microphone uses a fixed gutter, appears
on field hover/focus, and stays visible during an active request. Hold the primary
pointer or focused Space key, release to finish, Escape/focus loss to cancel.
The host supplies availability and Starting/Recording/Processing feedback. It must
also cancel capture when the editor disappears or its semantic target changes.
This crate owns no microphone, credentials, networking, LLM or document storage.

## Demo application

The repository includes a native `eframe` demonstration that shows both a
single-line field and a clinical-note editor. It starts with intentional
spelling and grammar mistakes; right-click an underlined word to see available
suggestions.

```sh
cargo run --example spellcheck_demo
```

Medical terminology and the fast suggestion index are on by default, so the
plain dependency line above already gives you both. To build without them, see
the feature table below.

## Feature flags

| Feature | Default | Description |
| --- | --- | --- |
| `grammar` | Yes | Enables grammar hints through `harper-core`. Disable default features for spelling-only builds. |
| `medical-en` | Yes | Adds the bundled medical dictionary to every widget. Costs 316,928 B in the binary, measured `grammar` → `grammar+medical-en` on the demo example (release, unstripped) — the same baseline as the total default-feature delta. |
| `fast-suggest` | Yes | Replaces spellbook's O(N) ngram suggestion fallback with a precomputed SymSpell delete index over the medical vocabulary. Implies `medical-en`. ~176x faster on the medical suggestion path (984.3 ms → 5.6 ms for the 48-word benchmark corpus, i.e. ~20.5 ms → ~0.12 ms per word). Its cost is runtime, not size: ~14 MiB resident and a ~136 ms one-time index build that `prewarm()` absorbs. |

To pick features individually, disable the defaults and name the ones you want.
For example, grammar hints without the medical word list:

```toml
[dependencies]
egui_spellcheck = { version = "0.36.4", default-features = false, features = ["grammar"] }
```

> [!NOTE]
> **Suggestion latency, and what you give up by disabling `fast-suggest`.** The
> default path runs spellbook's affix-aware edit pass and consults the SymSpell
> index only when that pass finds nothing, which keeps the O(N) ngram scan out of
> the hot path. On the medical corpus (`hybrid/medical/*`, 48 words per
> iteration, measured 2026-12-21 on the shipped 30,257-entry dictionary):
> spellbook's ngram fallback **984.3 ms**, edit-pass-only 6.0 ms, and the
> default hybrid **5.6 ms** — about **176x** faster than the fallback
> (~20.5 ms → ~0.12 ms per word).
> Recall is unchanged: top-8 recall of the ground-truth word over 800 medical
> typos is **98.9%** for the hybrid and **98.9%** for the ngram fallback, against
> 98.1% for the edit pass alone.
>
> If you enable `medical-en` *without* `fast-suggest`, you get that ngram
> fallback instead. It scans the whole word list, so its cost grows with
> dictionary size: the published 0.36.3 list had 25,703 entries and this one has
> 30,257, and the fallback's cost on the benchmark corpus rose from 763.9 ms on
> an intermediate 27,756-entry build to 984.3 ms on the shipped one.
> Suggestions are computed off the UI thread, so typing never stalls, but the
> context menu fills in later. Disabling `fast-suggest` only makes sense if
> ~14 MiB of resident index is unwelcome in your process.
>
> The ~14 MiB resident size and the ~136 ms index build time quoted here and
> below were measured on that 27,756-entry intermediate build and have not been
> re-measured on the shipped dictionary, which is 9.0% larger.

> [!WARNING]
> **Benchmark units differ.** `suggest/medical/<bucket>` in
> `benches/spellcheck.rs` times a **batch of 12 words** per iteration, not one
> word. `hybrid/*` in `benches/hybrid.rs` times the full **48-word** corpus.
> And `suggest/merged/en_plus_medical_per_word` calls `Dictionary::suggest`
> directly rather than the crate's own path, so it does **not** exercise
> `fast-suggest` and measures ~200 ms either way, within noise, with the feature
> on or off — do not read it as evidence about `fast-suggest`.

## What counts as a word

The tokenizer splits text into maximal runs of alphabetic characters, inner
apostrophes and digits. The rules that are deliberate, and the measurements
behind them:

- **Digits continue a token, but a token must contain a letter.** `SpO2`, `CO2`
  and `O2` are single tokens; `38.4`, `120/80` and `Take 2 tablets` flag nothing.
  Previously `SpO2` split into `Sp` + `2`, so alphanumeric clinical tokens could
  never match a dictionary entry however complete the dictionary was.
- **Leading digits are kept only for ordinal suffixes** (`th`/`st`/`nd`/`rd`), so
  `56714th` is checked as one token -- which is what `en_US.aff`'s
  `COMPOUNDRULE n*1t` exists for. Any other leading digit run is trimmed, so
  `10mg` checks as `mg` rather than flagging a dose.
- **A digit-qualified abbreviation is accepted if its letters are known.**
  Keeping digits produces tokens like `CD3`, `L2` and `B12` that neither
  dictionary lists, while `CD`, `L` and `B` are known. Without this rule the
  digit change
  flagged **+6.8%** more tokens on a 60k-line clinical corpus; with it, **+0.4%**.
- **A hyphen separates words.** This is unchanged: the engine only ever sees
  `Cheyne` and `Stokes`, never `Cheyne-Stokes`. Keeping the hyphen was
  implemented and measured, and rejected: **+5.2%** more flags on a clinical
  corpus and **+18.1%** on real notes. The fix lives in the dictionary instead:
  the bundled `medical.dic` lists every hyphen sub-part as its own headword
  (before the 2026-12-08 regeneration, 1,274 hyphenated headwords were
  unreachable this way).

## Dictionary load failures

`Dictionary::new` is all-or-nothing, and a base dictionary that fails to parse
makes the widget fail *open* -- nothing is flagged, so a corrupt bundle silently
disables spell-checking rather than squiggling every word. That is the right
behaviour for a text field, but it must not be invisible. Query it explicitly:

```no_run
use egui_spellcheck::dictionary_status;
match dictionary_status() {
    egui_spellcheck::DictionaryStatus::Ok => {}
    other => log::error!("spell-check degraded: {other:?}"),
}
```

## Startup performance

Building the spelling and (especially) the grammar dictionaries is a one-time
cost that can take a few seconds on the first check. Call
[`prewarm`](https://docs.rs/egui_spellcheck) once at application startup to build
these engines ahead of time so the first check doesn't stall the UI:

```no_run
// Call once at application startup, before entering the event loop.
egui_spellcheck::prewarm();
// ... start your eframe/egui app ...
```

On native targets the warm-up runs on a background thread; on `wasm32` it runs
eagerly on the calling thread (browsers have no background thread to offload
to). The call is idempotent and safe to invoke more than once.

The warm-up covers the base dictionary, the medical dictionary, the SymSpell
fallback index built by `fast-suggest` (~136 ms), and harper's grammar engine.
On `wasm32` all of that is paid synchronously inside `prewarm()`, so it should be
called during startup rather than deferred to the first frame you would rather
not stall.

Beyond the one-time warm-up, the recurring per-check work (dominated by the
grammar linter) also runs on a shared background worker thread on native
targets: after you pause typing, the widget dispatches the check off-thread and
keeps showing the previous underlines until the fresh results arrive, so editing
never freezes. On `wasm32` the check runs synchronously on the single browser
thread.

## WebAssembly

The crate is WebAssembly-friendly and requires no network or file access at
runtime.

One dependency wrinkle is handled for you. Any build that enables `grammar` **or**
`fast-suggest` — which is to say, the default feature set — pulls `getrandom`
(through `ahash`, from both `harper-core` and `symspell_rs`), and `getrandom` 0.3
refuses to compile for `wasm32-unknown-unknown` until its browser backend is
selected. This crate declares the target-gated dependency that selects it:

```toml
# already in this crate's Cargo.toml; nothing to do in yours
[target.'cfg(target_arch = "wasm32")'.dependencies]
getrandom = { version = "0.3", features = ["wasm_js"] }
```

so `cargo build --target wasm32-unknown-unknown` works with no action on your
part. If your own dependency graph pins `getrandom` to a different major, add the
same two lines yourself — they are additive and harmless.

Two details worth knowing, both verified against `getrandom` 0.3.4:

- The **`wasm_js` feature** is what does the work. The
  `--cfg getrandom_backend="wasm_js"` rustflag is **not** sufficient on its own:
  `getrandom`'s `backends.rs` nests that `cfg` *inside* the feature gate, so the
  flag alone still errors. (getrandom's own error text claims the feature alone is
  insufficient, which is misleading on this version.) The flag is harmless and was
  required by earlier 0.3.x releases, so setting it is fine.
- A spelling-only build (`default-features = false`, no `fast-suggest`) does not
  pull `getrandom` at all and needs none of the above.

> [!NOTE]
> **This is covered by CI.** A `wasm` job runs
> `cargo clippy --target wasm32-unknown-unknown --lib -- -D warnings` for both
> `--no-default-features` and `--all-features`. It checks `--lib` rather than
> `--all-targets` because the dev-dependency `criterion` hard-errors on wasm
> ("Rayon cannot be used when targeting wasi32") even with `--no-default-features`,
> so the benches and examples cannot be built for this target at all.

## License

The `egui_spellcheck` **source code** is licensed under the
[Mozilla Public License 2.0](https://github.com/STocidlowski/egui_spellcheck/blob/master/LICENSE)
(`MPL-2.0`), a file-level copyleft
license: modifications to MPL-covered files must be shared under the MPL, but
the crate can be combined with proprietary code in a larger work.

## Dictionary data and licensing

The bundled dictionary data files (under
`src/spell_check/dictionaries/`) are **licensed separately** from the crate's
MPL-2.0 code. Full provenance and the applicable licenses are documented in
[`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md). Several of these sources
require an acknowledgement to be displayed to users; `egui_spellcheck::license_ui`
renders all of them, ready to drop into your app's About / Licenses dialog.
The sources are:

- **`en_US`** Hunspell dictionary — WordNet 2.1 / SCOWL based; see the included
  license files.
- **`medical`** word list — **generated**, not hand-maintained. The bundled
  build draws on three sources, each with its attribution in the notices:
  - **RxNorm** and **HPO** (Human Phenotype Ontology), read from the **UMLS
    Metathesaurus**. Only UMLS sources at restriction level 0 ("Category 0") are
    used, and the generator enforces that against the release's own source
    table rather than taking it on trust.
  - **ICD-10-CM**, read directly from the **CDC/NCHS** release, never through
    UMLS (the UMLS copy carries Category 4 / 3 restrictions).

  Restrictively licensed UMLS sources such as **SNOMED CT** and **MedDRA** are
  excluded from the published dictionary; they can be added only via the
  generator's `--include-licensed` switch for personal / authorized use, and a
  dictionary built that way must not be redistributed. The notices also record
  the conditions that still apply to a level 0 source: the general terms of the
  UMLS license, and HPO's own license terms.

## Development

Run the complete local validation suite with:

```sh
cargo +nightly fmt 
cargo clippy --all-targets --all-features -- -D warnings
cargo test --all-features
cargo test --no-default-features
cargo test --no-default-features --features medical-en
cargo clippy --target wasm32-unknown-unknown --lib --no-default-features -- -D warnings
cargo clippy --target wasm32-unknown-unknown --lib --all-features -- -D warnings
```

### Publish

Test:
```sh
cargo publish --dry-run
```

Publish - Once you publish a version, you cannot delete it or overwrite the code
```sh
cargo publish
```
