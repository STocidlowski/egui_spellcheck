# Capitalisation: why the generator de-capitalises head words

Companion to `main.py::add_lowercase_headwords`. Written because the obvious fix
for this bug is a **runtime** setting that costs 1.4x on the check path, and the
free fix is counter-intuitive enough to be worth writing down.

---

## 1. The bug

spellbook 0.4.2 `Checker::spell_casing` (`src/checker.rs:194`) dispatches on the
casing of the **input**:

```rust
match classify_casing(word) {
    Casing::None | Casing::Camel | Casing::Pascal => {
        if check_word(word) { return true }              // exact lookup only
        if self.check_lower_as_title && !Pascal { spell_casing_title(title(word)) }
        if self.check_lower_as_upper { spell_casing_upper(upper(word)) }
        None
    }
    Casing::All  => self.spell_casing_upper(word),
    Casing::Init => self.spell_casing_title(word),
}
```

`spell_casing_title` (checker.rs:375) is the function that tries the **lower-case**
form — and it is only reached when the input was already capitalised. So an
all-lower-case input gets exactly one lookup, and a **Title-case head word never
matches its lower-case input**:

| head word | input | accepted? |
| --- | --- | --- |
| `Eclampsia` | `Eclampsia` | yes |
| `Eclampsia` | `eclampsia` | **no** |
| `eclampsia` | `eclampsia` | yes |
| `eclampsia` | `Eclampsia` | yes (`spell_casing_title` tries lower) |
| `eclampsia` | `ECLAMPSIA` | yes (`spell_casing_upper` tries lower) |
| `HbA1c` | `HbA1c` | yes |
| `HbA1c` | `hba1c` | **no** |

A lower-case head word is therefore *strictly more permissive* than a capitalised
one. In the shipped `medical.dic`, **10,011 of 25,703 head words (39%)** are
capitalised with no lower-case twin — UMLS sentence-cases concept strings, and
`collapse_case_variants` keeps the best capitalised form when no lower-case form
exists in the source.

Case-only failures are **3.4% of flagged token occurrences** in-sample and
**4.1%** held-out. (An earlier estimate of ~30% counted *distinct tokens* where a
Title-case token matched a Title-case head word exactly; that is not a failure.)

## 2. Two routes, measured

Measured with a faithful Python model of `word_spans` + `spell_casing` + SFX
expansion (`/workspace/scratch_casefix/engine.py`, `affix.py`) on the verifier's
own pools (`joined_free3.txt` in-sample, `joined_held.txt` held-out SNOMEDCT/MDR),
against the shipped dictionaries as baseline.

| route | in-sample | held-out | runtime cost |
| --- | --- | --- | --- |
| A baseline | — | — | — |
| C `check_lower_as_title(true)` | −4.4% | −3.6% | **1.4x per check** (perf-fix: 1.294 vs 0.947 µs/word) |
| **D generator emits lower-case head words** | −1.2% | −3.3% | **0** |

**D adopted** (perf-fix's recommendation, independently confirmed). It is free at
runtime and symmetric.

## 3. The policy, and why it is not just "lowercase everything"

`add_lowercase_headwords`, run after `collapse_case_variants` and before the
affix collapses:

* **`init` class** (`Eclampsia`) → **replace** with the lower-case form. Free: a
  lower-case head word already accepts Title and ALL-CAPS input, so nothing is
  lost and the dictionary does not grow.
* **`all` / `pascal` / `camel`** (`NPO`, `HbA1c`, `Anti-GD1a`) → **add** a
  lower-case twin and **keep** the original. spellbook's `titlecase()`
  (`aff.rs:1208`) upper-cases the first character and **lower-cases the rest**, so
  `title("hba1c") == "Hba1c" != "HbA1c"`: a lower-case twin cannot match a Pascal
  input, and dropping the original would regress `HbA1c`.
* Words shorter than `MIN_DECAPITALISE_LEN` (3) are untouched — two-letter names
  are acronyms (`CT`, `PE`, `RA`) whose capitalisation is the point.
* An added twin **inherits the source's affix flags**, or `npos` would be rejected
  while `NPOs` is accepted.

Net effect on the regenerated dictionary: title-case head words with no
lower-case twin fall from 10,011 to **105** (all of them `A1`…`B12`-class
short tokens), at a cost of ~1,500 extra entries.

## 4. False-accept cost — the caveat that had to be measured

1,459,830 genuine single-edit misspellings (delete / transpose / substitute /
insert over 3,000 sampled head words, real-word variants excluded):

| route | accepted | rate |
| --- | --- | --- |
| A baseline | 87 | 0.0060% |
| **D (adopted)** | **87** | **0.0060% — zero added** |
| C `check_lower_as_title` | 110 | 0.0075% |

Route C's 23 extra accepts are all Camel-casing artifacts of RxNorm's mixed-case
styling (`dilTIAZem`, `inFLIXimab`, `Sal-aTropine`) — spellbook's Pascal branch
tries the lower form, so a mid-word capital makes a typo look like a casing
variant. Route D does not touch that path and adds nothing.

**Collision risk** (the worry that a brand would collide with a common word, e.g.
`A`-prefixed brands): **0 of the 10,011 title-only head words** have a lower-case
form that is an `en_US` head word. The concern does not materialise.

## 5. What the Rust side should NOT do

Do **not** set `check_lower_as_title(true)` once the regenerated dictionary is in
place. It buys −4.4%/−3.6% on top of a dictionary that already ships the
lower-case head words, at 1.4x check cost on the UI path, and it is the route
that adds the 23 false accepts above. If a future dictionary is ever built with
`--keep-capitalisation`, that setting becomes necessary again — the two are
alternatives, not complements.
