# Alphanumeric dictionary tokens — what the generator emits and what the Rust side must do

Companion to `main.py::is_valid_alnum_token` / `extract_words`. Written because
the generator change is **inert on its own**: a `medical.dic` entry only helps if
the Rust tokenizer ever asks the dictionary about that token.

---

## 1. The problem, measured

`extract_words` used to strip every digit (`splitter = r"[^A-Za-z'\-]+"`), so the
shipped `medical.dic` contained **zero** digit-bearing entries. A probe of 20
routine clinical tokens found **18 of 20** flagged as misspelled: `SpO2`, `HbA1c`,
`BRCA1`, `G6PD`, `CYP3A4`, `eGFR`, `IL-6`, `B12`, `CD4`, `SARS-CoV-2`, `PCV13`,
`FEV1`, `IgG1`, `NaHCO3`, `CO2`, `MLH1`, `HTLV-1`, `ZnSO4`.

## 2. What the generator now emits

Digit-bearing tokens are emitted when `is_valid_alnum_token()` accepts them. The
policy is an explicit **deny-list** of the noise families found by scanning all
2,970 distinct digit-bearing tokens in the 2026AA FREE corpus:

| rejected family | count | rule | examples |
| --- | --- | --- | --- |
| leading digit | 1,079 | `token[0].isalpha()` | `25MG`, `24HR`, `12y`, `1-methyl` |
| leading lower-case | 494 | `token[0].isupper()` | `ceteareth-20`, `type1`, `beta-1a` |
| numeric range | 403 | `RANGE_TOKEN_RE` | `T11-T12`, `C12-C14`, `M60-M63` |
| brand strength | 72 | `BRAND_STRENGTH_RE` | `Kenalog-40`, `Stalevo-100` |
| ICD-10 code shape | 145 | `ICD10_CODE_RE`, **provenance-gated** | `I70`, `J63.4`, `O157` |
| excipient polymer | 86 | `EXCIPIENT_POLYMER_RE` | `PEG-400`, `PPG-26` |
| ordinal | — | `ORDINAL_RE` | `1st`, `24th` |
| > 20 chars | 16 | `MAX_TOKEN_LEN` | `PEG-PPG-18-18-dimethicone` |

Two rules are deliberately narrower than they could be, because the shape collides
with real terms:

* **The ICD-10 rule is provenance-aware** (`from_icd10cm=` kwarg, set for
  every description read from the CDC/NCHS file by `load_icd10cm_words`, and
  from `concept.SAB == "ICD10CM"` in a private build that reads the UMLS copy). `^[A-TV-Z][0-9]{2,3}$` is also the shape of `B12`,
  `B6` (vitamins), `C18`, `C19` (complement components, cytokeratin genes),
  `T11`, `T12` (thyroid receptors), `Q10` (congenital hypothyroidism screening).
  A shape-only rule removes 139 real entries to remove 139 codes.
* **Two-letter + digit codes are not filtered.** `QA0` (an ICD-10 code) has the
  same shape as `CD4`, `CO2`, `GM1`, `PO4`. 2 such codes survive; that is the
  accepted cost.

Kept on purpose: `CD4 CD8 HbA1c G6PD IL-6 … IL-18 IgG1-4 B1…B12 D1…D5 T1…T9
SARS-CoV-2 COVID-19 HTLV-1 PCV13 FEV1 CO2 NaHCO3 ZnSO4 Anti-GD1a MLH1 MSH2 KMT2D`.

`medical.aff` also gained `WORDCHARS 0123456789`, mirroring `en_US.aff:17`.

## 3. What the Rust tokenizer MUST do (this is the coupling)

`src/spell_check.rs::word_spans` originally split on digits, so `SpO2` reached
`check()` as `Sp` + `2` and the dictionary entry could never match. For these
entries to have any user-visible effect the tokenizer must:

1. **Treat an ASCII digit as a word character** — digits continue a token
   (`is_alphabetic() || ch == '\'' || ch == '\u{2019}' || ch.is_ascii_digit()`).
2. **Require at least one letter in a token**, so bare numbers are never flagged:
   `38.4`, `120/80`, `Take 2 tablets` must flag nothing.
3. **Trim a leading digit run unless the remainder is an ordinal** (`th/st/nd/rd`),
   so `10mg` checks as `mg` (a real word) rather than `10mg`, while `56714th` and
   `1st` check as whole tokens — `en_US.aff` declares `COMPOUNDRULE n*1t` / `n*mp`
   precisely for those (via `COMPOUNDRULE`, not `WORDCHARS` -- see below).

> **Status (2026-12-08):** `word_spans` in the working tree already implements all
> three (the perf agent landed it; the doc comment on `word_spans` documents the
> same three rules). Verified with a Python port of that tokenizer:
> `word_spans("SpO2") == ["SpO2"]`, `word_spans("10mg") == ["mg"]`,
> `word_spans("38.4") == []`. So the generator side and the tokenizer side now
> agree. **If `word_spans` is ever reverted to digit-splitting, the alphanumeric
> entries become dead weight and this file is the record of why they exist.**

Note that `medical.aff`'s `WORDCHARS` line is **cosmetic**: spellbook 0.4.2 has no
`WORDCHARS` parser at all (`aff/parser.rs:47` is a `// deprecated?` comment and
`WORDCHARS` is absent from `AFF_PARSERS`). Tokenisation is entirely the Rust
tokenizer's responsibility. The line is kept because it documents intent and is
correct for real Hunspell.

## 4. How to verify the integration end-to-end

Against the real engine, with a regenerated dictionary:

```
SpO2 HbA1c BRCA1 G6PD CYP3A4 IL-6 B12 CD4 SARS-CoV-2 PCV13 FEV1 NaHCO3
```
all must `check() == true`, and
```
38.4   120/80   Take 2 tablets   10mg
```
must flag **nothing** (`10mg` may check `mg`, which passes).
