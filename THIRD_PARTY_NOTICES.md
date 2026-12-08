# Third-Party Notices

`egui_spellcheck`'s own source code is licensed under the Mozilla Public
License 2.0 (see `LICENSE`). The bundled **dictionary data files** under
`src/spell_check/dictionaries/` are **not** covered by that license; they are
derived from third-party sources and are governed by the separate licenses and
notices documented below.

---

## en_US Hunspell dictionary

- Files: `en_US.aff`, `en_US.dic`
- Purpose: base English word list, used both as a bundled dictionary and as the
  de-duplication reference for the medical word list.
- Upstream: Hunspell `en_US` dictionary (SCOWL / WordNet-derived word list, as
  redistributed by the JetBrains `hunspell-dictionaries` collection —
  <https://github.com/JetBrains/hunspell-dictionaries>).
- Local changes: none (redistributed verbatim).
- Licenses and notices: the word list is based on WordNet (Princeton University)
  and SCOWL; see the included license files for the exact applicable terms.
- Included license files: `src/spell_check/dictionaries/en_US_license.txt`,
  `src/spell_check/dictionaries/en_US_WordNet_license.txt`.

---

## Medical terminology dictionary

- Files: `medical.aff`, `medical.dic`
- Generator: `src/medical_dictionary_generator/` (`main.py`), MPL-2.0.
- Local transformation: the word list is **generated** from the source
  vocabularies below. The generator streams the UMLS `MRCONSO.RRF` (and,
  optionally, a standalone RxNorm `RXNCONSO.RRF`), keeps only English,
  non-suppressed concepts from an allow-list of source vocabularies, strips
  codes/abbreviations/systematic chemical and biological-sequence strings,
  removes words already covered by `en_US`, and collapses case / hyphen /
  plural / genitive variants. See `src/medical_dictionary_generator/README.md`
  for the full pipeline. Only individual **words** survive; no codes,
  hierarchies, relationships or definitions are reproduced.

### Sources included in the bundled (public) `medical.dic`

The bundled dictionary is built from the generator's default `FREE_SAB` set. Two
of the three sources are freely redistributable; **the third (ICD-10-CM) is not,
when obtained through UMLS** — see its entry below. Each source retains its own
copyright and required attribution:

- **RxNorm** (`SAB = RXNORM`) — U.S. National Library of Medicine (NLM).
  RxNorm carries no additional UMLS redistribution restrictions (UMLS
  category 0) and is also published as a fully open standalone release.
  Required attribution:

  > This product uses publicly available data courtesy of the U.S. National
  > Library of Medicine (NLM), National Institutes of Health, Department of
  > Health and Human Services; NLM is not responsible for the product and does
  > not endorse or recommend this or any other product.

- **ICD-10-CM** (`SAB = ICD10CM`) — U.S. Centers for Disease Control and
  Prevention / National Center for Health Statistics (CDC/NCHS).

  > ⚠️ **Correction (verified 2026-12-08).** An earlier revision of this file
  > stated that ICD-10-CM is "a work of the U.S. Government; in the public
  > domain within the United States. No attribution required." **That is wrong
  > as applied to the copy this project actually reads.** The public-domain
  > status of the underlying code set does not travel with the UMLS copy of it.

  The authoritative UMLS *Source Vocabulary Documentation* appendix lists, for
  the release in use (`ICD10CM_2027`), verbatim:

  > CATEGORY 4 RESTRICTIONS APPLY to U.S. UMLS USERS — CATEGORY 3 RESTRICTIONS
  > APPLY to Non-U.S. UMLS USERS

  Under the UMLS Metathesaurus License Agreement:

  - **Category 4** (§12.4.2–12.4.3) restricts use to the **United States**, and
    restricts distribution to **U.S. affiliates** and to **encoded, patient-level
    datasets**.
  - **Category 3** (§12.3) restricts use to **internal use for research or
    product development only**, and expressly excludes *"publishing or
    translating or creating derivative works"*.

  A word list published in a crate is a published derivative work, which is
  outside both categories as written.

  **The problem is the acquisition path, not the data.** The ICD-10-CM code set
  is separately published by NCHS/CMS and treated as public domain — the CDC's
  own *ICD-10-CM Guidelines* are marked Public Domain on CDC Stacks. Sourcing
  the same descriptions from the free CDC/NCHS download rather than from
  `MRCONSO.RRF` sidesteps the UMLS category entirely, and restores the
  "public domain, no attribution required" statement to where it is actually
  true.

  **Recommendation:** change the generator to read ICD-10-CM from the free
  CDC/NCHS release instead of `MRCONSO.RRF`, and remove `ICD10CM` from the
  `FREE_SAB` UMLS allow-list. *This is a generator change owned by another
  agent; this document only records the finding.*

  **How much is at stake (measured on UMLS 2026AA, using the generator's own
  filters).** ICD-10-CM yields **~5,700 distinct alphabetic word-tokens**
  (5,757 after de-duplication against the affix-expanded `en_US` list, from
  112,108 qualifying `MRCONSO` rows). Attribution of the shipped file:

  | Measure (against the **previous 25,703-entry** build) | Count | Share of the 25,703 shipped headwords |
  | --- | --- | --- |
  | ICD-10-CM tokens also present in shipped `medical.dic` | 4,950 | 19.3% |
  | **exclusively** from ICD-10-CM (not derivable from RxNorm, HPO or `en_US`) | 2,790 | **10.9%** |

  So the exposure is **not** trivial: roughly a tenth of the shipped dictionary
  is available from no other source in the current build. But the *remedy* is
  cheap, because the recommended fix is to **re-source the same descriptions
  from the free CDC/NCHS release**, not to delete them — the output should come
  out essentially unchanged. The cost is a generator input change, not a loss of
  vocabulary. *(Attribution figures are approximate: they omit the generator's
  `MRSTY` organism filter and the plural/genitive collapses, so they bound the
  contribution rather than reproduce the build exactly.)*

  > Re-measured at review (2026-12-08) against the **current 27,756-entry** file, by generating ICD10CM-only and RXNORM+HPO-only builds with the same pipeline and intersecting case-insensitively: **5,361 (19.3%)** shipped headwords occur in the ICD10CM-only build and **2,901 (10.5%)** occur in no RXNORM+HPO build. The same method gives 4,828 / 2,581 on the old 25,703-entry file, so the original figures are reproduced to within method differences and the conclusion ("roughly a tenth") still holds.

- **HPO — Human Phenotype Ontology** (`SAB = HPO`) — © The Human Phenotype
  Ontology Consortium, provided under the Human Phenotype Ontology license,
  which permits commercial and non-commercial use and redistribution **with
  attribution**.

  > **License URL corrected (verified 2026-12-08).** This file previously cited
  > <https://hpo.jax.org/app/license>. That URL is **dead** — it returns 404,
  > and has been 404 in the Wayback Machine since 2025-05-13; the whole
  > `hpo.jax.org/app/*` path moved. The pointer HPO itself embeds in `hp.obo`
  > is <http://www.human-phenotype-ontology.org>; use that.
  >
  > The license is **widely reported by third parties to be CC BY 4.0**, but
  > that could **not be confirmed from an official HPO source** during this
  > review (no network access). It is recorded here as *reported, unverified* —
  > not as an established fact. Whoever has network access should confirm the
  > license terms from the consortium directly and replace this sentence.

  Required attribution:

  > This product includes content from the Human Phenotype Ontology
  > (<https://hpo.jax.org>). See Köhler S, et al. "The Human Phenotype Ontology
  > in 2021." Nucleic Acids Research.

### UMLS Metathesaurus (access to the source data)

The generator reads its input from the **UMLS Metathesaurus**. Downloading and
using the UMLS Metathesaurus source files requires accepting the *UMLS
Metathesaurus License Agreement* with the NLM
(<https://www.nlm.nih.gov/research/umls/>).

An earlier revision of this file asserted that the agreement "does not add
redistribution restrictions to a derived word list". **That was overstated and
is withdrawn.** The agreement contains a general redistribution clause, quoted
verbatim from clause 3:

> LICENSEE is prohibited from distributing the Metathesaurus or subsets,
> except (a) as an integral part of computer applications developed by
> LICENSEE for a purpose other than redistribution of vocabulary sources, and
> (b) if permitted by paragraph 12.

Two things follow, and they are independent of each other:

**(a) The embedded-word-list question.** A non-lawyer's reading, stated plainly
as such: this project's design looks like a reasonable fit for exception (a).
The word list is embedded inside a spell-checking application, and the
application is not sold as a word list — its value is the editor, the UI, and
the matching engine, not the vocabulary itself. That is the shape exception (a)
seems written for. **This is the author's lay reading, not legal advice, and it
has not been reviewed by counsel.** Note that exception (a) is also expressly
cumulative with (b) — so the per-source category restrictions of §12 still
apply on top, which is exactly why ICD-10-CM above is a problem and SNOMED CT /
MedDRA below are excluded.

**(b) An affirmative offline obligation.** Clause 4 states:

> LICENSEE agrees to inform NLM prior to distributing any application(s) in
> which it is using the UMLS Metathesaurus.

This is an **offline obligation** — it is discharged by contacting the NLM, not
by anything that can be committed to a repository. **Compliance could not be
determined from this repository**, and no evidence of it was found here. If this
crate is distributed with UMLS-derived data, **someone who holds the UMLS
license must confirm that NLM has been informed before release.** Treat this as
an open action item, not as a documentation nit.

Anyone regenerating `medical.dic` must hold a valid UMLS license (RxNorm may
instead be obtained from its standalone open release).

### Restrictively licensed sources — NOT included in the public build

The generator can additionally include the following sources via
`--include-licensed`, but they are **deliberately excluded from the bundled,
publicly released `medical.dic`** because their content (and any derived word
list) may not be redistributed without a separate agreement. A dictionary built
with `--include-licensed` is for personal / authorized use only and **must not
be published**:

- **SNOMED CT US Edition** (`SAB = SNOMEDCT_US`) — © SNOMED International (the
  U.S. Edition is maintained by the NLM). Use and redistribution require a
  SNOMED CT Affiliate License (<https://www.snomed.org/get-snomed>). Use within
  UMLS is free in SNOMED International Member territories (including the U.S.),
  but redistribution of SNOMED-derived content is governed by that license.

- **MedDRA** (`SAB = MDR`) — Medical Dictionary for Regulatory Activities,
  © the MedDRA trademark holder, maintained by the MSSO. Use requires a MedDRA
  subscription (<https://www.meddra.org>); redistribution is prohibited.

Numerous other UMLS sources available via `--include-sab` (e.g. NCI Thesaurus,
LOINC) carry their own restrictive terms; consult the UMLS *Source Vocabulary
Documentation* and each source's license before distributing any dictionary
built from them.

---

## ⚠️ Working-tree hazard: restrictively licensed builds on disk

**Verified 2026-12-08.** Two different `medical.dic` files exist in this working
tree, and only one of them is documented:

| File | Entries (verified with `wc -l`) | Status |
| --- | --- | --- |
| `licensed/medical.dic` | **60,580** | matches the generator README's documented final count; built with `--include-licensed`, so it contains **SNOMED CT + MedDRA** |
| `src/spell_check/dictionaries/medical.dic` | **27,756** | the file actually compiled in via `include_str!`. Regenerated from UMLS 2026AA on 2026-12-08 (was 25,703, which at the time appeared in no document). |

`licensed/` is gitignored and listed in `Cargo.toml`'s `exclude`, and nothing in
the code reads it — so it is invisible to `git`, invisible to `cargo package`,
and (before this section) invisible to the docs. That is correct as far as it
goes, but it is not the whole exposure:

> **Anyone who copies this working tree — by `cp -r`, a container image, a
> backup, a shared drive, or a zip — rather than cloning it, redistributes
> restrictively licensed SNOMED CT and MedDRA data sitting on disk.**

Gitignore protects the *repository*; it does nothing for the *directory*. If you
hand this tree to anyone, delete `licensed/` first.

The 27,756-entry shipped file being under half the size of the 60,580-entry
licensed build is expected (the licensed sources are excluded). The generator
README has since been reconciled: its size-history table now documents the
shippable `FREE_SAB` chain ending at 27,756 and marks ~60,580 as the stale,
licensed-build figure.

---

## MeSH (Medical Subject Headings)

> **Status (as of 2026-12-08): source module implemented, wired and tested;
> MeSH is NOT shipped.** `src/medical_dictionary_generator/mesh_source.py` is
> written and its self-test passes **33/33**, and `main.py` now imports it behind
> the opt-in `--mesh-file` flag. A MeSH build was generated and measured and was
> **rejected**: it adds +13.8% relative false accepts over the non-MeSH build
> (4,979 vs 4,374 of 403,475 seeded non-words, scored against an oracle that
> excludes `medical.dic`), and it ships `acetominophen` as a literal headword —
> that misspelling is a genuine MeSH preferred term (T000214), so the curated
> vocabulary is exactly where the typo came from. False accepts are the dangerous
> failure mode here, so one must-reject typo is disqualifying on its own.
>
> The shipped `medical.dic` is therefore the **27,756-entry UMLS-only build**
> (UMLS 2026AA; HPO + ICD10CM + RXNORM). **No MeSH-derived word is in any
> dictionary shipped by this crate.** If MeSH is ever adopted, the curated filter
> below and this notice must land in the same commit, and the MeSH delta needs its
> own precision pass first — the whole-label filter alone is not enough.

- Files: none currently — `medical.aff` / `medical.dic` would carry words derived
  from MeSH term strings *if* a MeSH build were adopted. Nothing MeSH-derived is
  in the shipped files today.
- Generator: `src/medical_dictionary_generator/` (`main.py` + `mesh_source.py`),
  MPL-2.0. Invoked with the curated filter
  `--kinds TopicalDescriptor,SCR_Disease,SCR_Protocol,SCR_Anatomy --require-whole-label`.
- Upstream: **Medical Subject Headings (MeSH)**, U.S. National Library of
  Medicine (NLM). Free to use **with attribution**. Release **MeSH 2026**,
  obtained as RDF N-Triples from
  <https://nlmpubs.nlm.nih.gov/projects/mesh/rdf/2026/mesh2026.nt.gz>
  (120,696,702 bytes, sha1 `05b500df2b3b1a098e94fd1668754c8fae97de49`).
- Scope: the MeSH 2026 release contains **994,153 term labels**, and the filter
  above admits only a curated subset. Measured against the **shipped
  27,756-entry build**, a MeSH build is **37,230 entries (+9,474, +34.1%)**. An
  earlier figure of "+14,600 (25,703 → ~40,300, +56.8%)" was measured against the
  pre-regeneration 25,703-entry baseline and is superseded. The remaining ~980,000
  labels are either already covered by `en_US`/the other sources, are multi-word
  phrases (unrepresentable in a Hunspell `.dic` — see the note below), or are
  excluded as fragment-only words.
- Local transformation: only individual **words** extracted from MeSH term
  strings survive. The generator keeps the curated descriptor kinds listed
  above, drops MeSH `lexicalTag` classes `ABB`/`ACR`/`LAB`/`TRD`/`NAM`/`HIST`,
  drops the MeSH tree branches `B` (Organisms) and `Z` (Geographic Locations),
  drops chemical nomenclature and organism-qualified protein strings, and
  removes words already covered by `en_US` and the other sources. No MeSH
  hierarchy, tree numbers, descriptors, concepts, annotations, definitions or
  scope notes are reproduced, and no MeSH identifier is shipped.
- Licenses and notices: NLM's Terms and Conditions for the UMLS and Related
  Products
  (<https://www.nlm.nih.gov/databases/download/terms_and_conditions.html>). No
  charges, usage fees or royalties are paid to NLM for this data.
- Included license files: none (NLM publishes no license file with MeSH; the
  terms are the URL above and the text quoted below).

### Required attribution

> Courtesy of the U.S. National Library of Medicine

This exact phrase must appear in a clear and conspicuous manner. In this crate
that means: this file, `src/spell_check/dictionaries/medical_license.md`, the
crate's `README.md` "Data sources" section, and any `about`/third-party dialog
rendered by downstream consumers of the binary.

### Required no-endorsement statement

> This product uses publicly available data courtesy of the U.S. National
> Library of Medicine (NLM), National Institutes of Health, Department of
> Health and Human Services; NLM is not responsible for the product and does
> not endorse or recommend this or any other product.

Nothing in this project may indicate or imply that NLM has endorsed this crate or
any other product.

### Required disclosure for a static snapshot

**Not currently applicable — no MeSH-derived word is shipped** (see the status
block above). The text below is the disclosure that must go live *if and when* a
MeSH build is adopted, and is kept here so the obligation is not lost.

A MeSH build ships a **frozen** copy of MeSH 2026 vocabulary rather than querying
NLM live. NLM's terms require that a redistributor either maintain the most
current version of all distributed data, **or** make known in a clear and
conspicuous manner that the product does not reflect the most current/accurate
data available from NLM. This project takes the second option:

> The medical vocabulary in this crate includes data derived from MeSH 2026, a
> static snapshot. MeSH is revised annually by NLM; this snapshot **may not
> reflect the most current or accurate data** available from NLM. See
> <https://www.nlm.nih.gov/databases/download/terms_and_conditions.html>.

The snapshot year must be stated wherever the attribution phrase appears, and
must be updated when the dictionary is regenerated from a newer release.

### Two constraints on any future MeSH regeneration

- **Do not widen the filter to the whole label set.** The default (non-whole-label)
  filters yield 35,105 new single-word tokens, of which 20,226 appear *only
  inside* a longer MeSH phrase — Latin species epithets (`ratti`,
  `hormaechei`), eponym surnames (`Jervell`, `Woltmann`), ethnic and language
  names (`Tlapanec`, `CHamorro`, `Bheel`), and dangling adjectives
  (`Radiocontrast`, `Antistatic`). Accepting those is a false-accept regression:
  a spellchecker that accepts random proper nouns is worse than one that does
  not.
- **MeSH multi-word terms are unusable today.** 122,041 new multi-word phrases
  are available, but Hunspell `.dic` is word-level (the shipped `medical.dic`
  has 27,756 head words and exactly 0 phrases). Do not attempt to solve that
  from this module.

*(Format note: the MeSH ASCII format was discontinued in January 2026 — RDF and
XML only. The year-specific RDF path above is the one that works; the
year-agnostic `/rdf/mesh.nt.gz` responds but is stale, and the old
`/2026/ASCII/desc2026.gz` and `/2026/XML/d2026.xml.gz` paths redirect to
`https://www.nlm.nih.gov/admin/bad_url.html`.)*

---

## Quarantine: `C1.MedicalDictionary.dct` — gap-analysis oracle only, **never a data source**

**Verified 2026-12-08.** A file at `../C1.MedicalDictionary.dct` (i.e. beside
the crate root, outside this git repository) is a **ZIP archive** containing:

| Member | Lines |
| --- | --- |
| `copyright.txt` | 963 bytes |
| `en-US.words` | 63,400 |
| `medical.words` | 44,488 |
| `drugs.words` | 10,019 |

It is **untracked in git** and **referenced nowhere in the code** (verified: no
match for `C1`, `C1SpellChecker`, `OpenMedSpel`, or the filename in any `.rs`,
`.py`, `.toml`, or `.md` file). It is a leftover analysis artifact.

**Verdict: this file may be used as a gap-analysis oracle — to ask "which words
does our dictionary lack?" — and for nothing else. It must never become a data
source, and no word from it may be copied into `medical.dic`.**

### Why: `medical.words` is OpenMedSpel, which is GPL

`medical.words` was proven to be **99.7% OpenMedSpel** (recovered from a Wayback
capture of the original e-medtools download and diffed). A local cross-check
against an OpenMedSpel-derived Hunspell dictionary on this machine corroborates
it: 91.75% of `medical.words` match directly, rising to **98.01%** once 2,844
space-segmented artifacts (`'acanth a'`, `'abortifacient s'`, …) are excluded.

OpenMedSpel is **GPL**, per its own author's archived README. Two complications:

- The author **never shipped a LICENSE file and never stated a GPL version**.
  Downstream, Debian packages it as **GPL-3+**.
- **This is the trap.** The archive's own `copyright.txt` quotes OpenMedSpel's
  *"provided 'as is', with no warranty of any kind"* warranty disclaimer while
  **omitting the GPL sentence entirely**. Copying the warranty disclaimer and
  dropping the copyleft notice is exactly the failure mode that turns an
  inconvenient-but-honest license into a violation.

### Why: `drugs.words` has no stated provenance at all

`drugs.words` is only **35–45% OpenMedSpel** (local cross-check: **35.35%**,
leaving **6,477** names unaccounted for). So roughly **6,800 drug names** have
no stated provenance whatsoever, and fall back to ComponentOne's own notice:

> Copyright (C) ComponentOne LLC - All rights reserved.
>
> The dictionary may be distributed with any applications that use the
> C1SpellChecker component.

"All rights reserved", with distribution permitted only *"with any applications
that use the C1SpellChecker component"* — **a component this crate does not
use.** That permission does not extend to `egui_spellcheck` at all.

### Upstream is unreachable

e-MedTools is dead (HTTP 522 since roughly 2019–2020), so the OpenMedSpel
author cannot be contacted to clarify the GPL version or grant an exception.
There is no path to legitimising this data as a source, which is what makes the
oracle-only verdict the only workable one.

**Recommendation: remove `C1.MedicalDictionary.dct`, or move it somewhere
explicitly quarantined and labelled as non-derived-from.** It is untracked and
unreferenced, so removal is safe. Note that it sits *outside* this crate's git
repository, so `git` will never warn anyone that it is there.
