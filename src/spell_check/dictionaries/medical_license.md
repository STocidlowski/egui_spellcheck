# Medical dictionary — source data license & attributions

_Last updated: 2026-12-08._

> **Count reconciliation (2026-12-08, integration).** `medical.dic` was
> regenerated from UMLS 2026AA and is now **27,756 entries** (was 25,703);
> `medical.aff` also gained the `ICONV` and Latin/Greek `SFX` rules the new
> build depends on (plus a `WORDCHARS` line, which spellbook ignores). Counts and percentages elsewhere in this file
> were measured against the previous 25,703-entry build and have **not** been
> re-derived — where a figure is expressed as a share of the shipped file, treat
> it as approximate against the current build. The generator writes the
> authoritative count into the `#`-comment provenance header at the top of
> `medical.dic`, which is the number to trust.
>
> MeSH was evaluated in the same round and **rejected** — see the MeSH section at
> the end of this file. The shipped build is UMLS-only.

The `medical.dic` / `medical.aff` files are a **generated word list**, not a
copy of any source database. They are produced by
`src/medical_dictionary_generator/` from the **UMLS Metathesaurus** (and,
optionally, a standalone RxNorm release). Only individual dictionary words
survive generation — no codes, identifiers, hierarchies, relationships or
definitions from the source vocabularies are reproduced.

The generator code is licensed under MPL-2.0, but the **data** below is governed
by the following third-party licenses. See the repository-root
`THIRD_PARTY_NOTICES.md` for the full statement.

## Sources in the public build

Two of the three sources below are freely redistributable. **ICD-10-CM is not,
when it is obtained through UMLS** — see its entry.

### RxNorm (SAB = RXNORM)
Produced by the U.S. National Library of Medicine (NLM). No additional UMLS
redistribution restrictions (UMLS category 0); also available as a fully open
standalone release. Required attribution:

> This product uses publicly available data courtesy of the U.S. National
> Library of Medicine (NLM), National Institutes of Health, Department of Health
> and Human Services; NLM is not responsible for the product and does not
> endorse or recommend this or any other product.

### ICD-10-CM (SAB = ICD10CM)
Produced by the U.S. CDC/NCHS.

> ⚠️ **Corrected 2026-12-08.** This entry previously read "a work of the U.S.
> Government; public domain within the United States. No attribution is
> required." **That is wrong for the copy read out of UMLS.** The code set's
> public-domain status does not travel with the UMLS copy of it.

The UMLS *Source Vocabulary Documentation* appendix states, for `ICD10CM_2027`:

> CATEGORY 4 RESTRICTIONS APPLY to U.S. UMLS USERS — CATEGORY 3 RESTRICTIONS
> APPLY to Non-U.S. UMLS USERS

- **Category 4** (licence §12.4.2–12.4.3): use restricted to the **United
  States**; distribution restricted to **U.S. affiliates** and **encoded,
  patient-level datasets**.
- **Category 3** (licence §12.3): **internal use for research / product
  development only**, expressly excluding *"publishing or translating or
  creating derivative works"*.

Publishing a derived word list in a crate is outside both categories as written.

**The problem is the acquisition path, not the data.** ICD-10-CM is separately
published by NCHS/CMS and treated as public domain (the CDC's *ICD-10-CM
Guidelines* are marked Public Domain on CDC Stacks). Taking the descriptions
from the free CDC/NCHS download instead of `MRCONSO.RRF` sidesteps the UMLS
category entirely. **Recommended:** re-source ICD-10-CM from CDC/NCHS and drop
`ICD10CM` from the generator's UMLS `FREE_SAB` allow-list. That is a generator
change owned elsewhere; this file only documents it.

Measured on UMLS 2026AA with the generator's own filters, ICD-10-CM yields
**~5,700 distinct alphabetic word-tokens** (5,757 after de-dup against the
affix-expanded `en_US` list). Of those, 4,950 appear in the shipped
`medical.dic` (19.3% of its 25,703 headwords), and **2,790 (10.9%) come from no
other source** in the current build — i.e. they are not derivable from RxNorm,
HPO or `en_US`. The exposure is therefore real, but the remedy is cheap: the
recommendation is to **re-source** these from CDC/NCHS, not to delete them, so
the output should be essentially unchanged. *(Attribution figures are
approximate — they omit the `MRSTY` organism filter and the plural/genitive
collapses, so they bound the contribution rather than reproduce the build.)*

> Re-measured at review (2026-12-08) against the **current 27,756-entry** file, by generating ICD10CM-only and RXNORM+HPO-only builds with the same pipeline and intersecting case-insensitively: **5,361 (19.3%)** shipped headwords occur in the ICD10CM-only build and **2,901 (10.5%)** occur in no RXNORM+HPO build. The same method gives 4,828 / 2,581 on the old 25,703-entry file, so the original figures are reproduced to within method differences and the conclusion ("roughly a tenth") still holds.

### HPO — Human Phenotype Ontology (SAB = HPO)
© The Human Phenotype Ontology Consortium. Provided under the HPO license,
permitting commercial and non-commercial use/redistribution **with attribution**.

> **License URL corrected 2026-12-08.** The previously cited
> <https://hpo.jax.org/app/license> is **dead** (404; 404 in Wayback since
> 2025-05-13 — the whole `hpo.jax.org/app/*` path moved). Use the pointer HPO
> embeds in `hp.obo`: <http://www.human-phenotype-ontology.org>.
>
> Third parties widely report the license as **CC BY 4.0**, but this was **not
> verified against an official HPO source** (no network access during this
> review). Recorded as *reported, unverified* — confirm it before relying on it. Required attribution:

> This product includes content from the Human Phenotype Ontology
> (<https://hpo.jax.org>). See Köhler S, et al. "The Human Phenotype Ontology in
> 2021." Nucleic Acids Research.

## Access to the source data — UMLS Metathesaurus

Downloading/using the UMLS Metathesaurus source files (`MRCONSO.RRF`, etc.)
requires accepting the UMLS Metathesaurus License Agreement with the NLM
(<https://www.nlm.nih.gov/research/umls/>). Anyone regenerating `medical.dic`
must hold a valid UMLS license (RxNorm may instead be obtained from its
standalone open release).

### General redistribution clause (licence clause 3)

Verbatim:

> LICENSEE is prohibited from distributing the Metathesaurus or subsets,
> except (a) as an integral part of computer applications developed by LICENSEE
> for a purpose other than redistribution of vocabulary sources, and (b) if
> permitted by paragraph 12.

**A non-lawyer's reading, labelled as such:** this project looks like a
reasonable fit for exception (a) — the word list is embedded in a spellchecker,
and the project does not sell it as a word list. That is an informal reading,
not legal advice, and it has not been reviewed by counsel. Exception (a) is
cumulative with (b), so the per-source §12 category restrictions still apply on
top — which is precisely why ICD-10-CM is a problem above.

### Offline obligation (licence clause 4) — **OPEN ACTION ITEM**

Verbatim:

> LICENSEE agrees to inform NLM prior to distributing any application(s) in
> which it is using the UMLS Metathesaurus.

This obligation is discharged **offline**, by contacting the NLM — it cannot be
satisfied by anything in this repository. **Compliance could not be determined
from the repo**, and no evidence of it was found. Before distributing a build
containing UMLS-derived data, a UMLS licensee must **confirm that NLM has been
informed**.

## Restrictive sources — excluded from the public build

The generator can add these via `--include-licensed`, but the resulting
dictionary MUST NOT be redistributed and is **not** the file shipped here:

- **SNOMED CT US Edition** (SAB = SNOMEDCT_US) — requires a SNOMED CT Affiliate
  License (<https://www.snomed.org/get-snomed>). © SNOMED International.
- **MedDRA** (SAB = MDR) — requires a MedDRA subscription
  (<https://www.meddra.org>); redistribution prohibited.

## ⚠️ Two `medical.dic` files on disk — verified 2026-12-08

| File | Entries (declared count line) | What it is |
| --- | --- | --- |
| `licensed/medical.dic` | **60,580** | built with `--include-licensed`; contains **SNOMED CT + MedDRA**. Matches the generator README's documented final count. |
| `src/spell_check/dictionaries/medical.dic` | **27,756** | the file compiled into the crate via `include_str!`. Regenerated from UMLS 2026AA on 2026-12-08 (was 25,703). |

`licensed/` is gitignored and `Cargo.toml`-excluded, and no code reads it — so it
is invisible to git and to `cargo package`. But:

> **Copying this working tree (rather than cloning it) redistributes
> restrictively licensed SNOMED CT + MedDRA data sitting on disk.** `cp -r`, a
> container image, a backup or a shared drive all carry `licensed/` along.
> Delete it before handing the directory to anyone.

The size gap is expected (licensed sources excluded). The generator README has
since been reconciled: its size-history table ends at 27,756 and labels ~60,580
as the stale licensed-build figure.

## MeSH — Medical Subject Headings

> **Status as of 2026-12-08: source implemented, wired and tested; MeSH is NOT
> shipped.** `src/medical_dictionary_generator/mesh_source.py` is written and its
> self-test passes **33/33**, and `main.py` now imports it behind the opt-in
> `--mesh-file` flag. A MeSH build was generated and measured, and **rejected**:
> against 403,475 seeded non-words scored by an oracle that excludes
> `medical.dic`, it produced **4,979 false accepts vs 4,374** for the non-MeSH
> build — **+13.8% relative**. Worse, it ships `acetominophen` as a literal
> headword: that misspelling is a genuine MeSH preferred term (T000214), so the
> curated vocabulary is precisely where the typo came from. A false accept is the
> dangerous failure mode here, so that alone is disqualifying.
>
> The shipped `medical.dic` is therefore the **27,756-entry UMLS-only build**.
> **No MeSH-derived word is in any dictionary shipped here.** If MeSH is ever
> adopted, this notice and the data must land in the **same commit**, and the
> MeSH delta needs its own precision pass first — the whole-label filter alone is
> not sufficient (6,098 of the 9,002 delta headwords are unknown to an
> independent medical oracle, and 110 of them are ≤3 characters).

- **MeSH** (Medical Subject Headings) — U.S. National Library of Medicine (NLM).
  Free to use **with attribution**. Release **MeSH 2026**, taken as RDF
  N-Triples from
  <https://nlmpubs.nlm.nih.gov/projects/mesh/rdf/2026/mesh2026.nt.gz>
  (120,696,702 bytes, sha1 `05b500df2b3b1a098e94fd1668754c8fae97de49`).
- **Scope: a curated subset, not the label set.** MeSH 2026 carries **994,153
  term labels**; the generator's curated filter
  `--kinds TopicalDescriptor,SCR_Disease,SCR_Protocol,SCR_Anatomy --require-whole-label`
  admits **9,474 new head words** against the current build — **27,756 → 37,230
  (+34.1%)**. (An earlier figure of "+14,600, 25,703 → ~40,300, +56.8%" was
  measured against the pre-regeneration 25,703-entry baseline and is superseded.)
  Only individual words survive generation — no MeSH hierarchy, tree numbers,
  concepts, definitions, scope notes or identifiers are reproduced.
  `THIRD_PARTY_NOTICES.md` carries the long version: full filter, excluded
  `lexicalTag` classes and tree branches, and why widening the filter or adding
  multi-word terms would each be a false-accept regression.
- If MeSH is ever adopted it becomes a **fourth** source in the public build;
  update the source count in "Sources in the public build" and the head-word
  counts in the table above at that time.

Required attribution — this exact phrase, in a clear and conspicuous manner:

> Courtesy of the U.S. National Library of Medicine

Required no-endorsement clause (nothing here may imply NLM endorsement):

> This product uses publicly available data courtesy of the U.S. National
> Library of Medicine (NLM), National Institutes of Health, Department of Health
> and Human Services; NLM is not responsible for the product and does not
> endorse or recommend this or any other product.

Required static-snapshot disclosure — **not currently applicable**, since no MeSH
data is shipped (see the status block above). The text below is what must go live
if and when a MeSH build is adopted, and is kept here so the obligation is not
lost. A MeSH build redistributes a frozen copy rather than querying NLM live:

> The medical vocabulary in this crate includes data derived from **MeSH 2026**,
> a static snapshot. MeSH is revised annually by NLM; this snapshot **may not
> reflect the most current or accurate data** available from NLM.

The snapshot year must be stated wherever the attribution phrase appears, and
updated whenever the dictionary is regenerated from a newer release.

## Quarantine: `C1.MedicalDictionary.dct` — oracle only, never a data source

**Verified 2026-12-08.** `../C1.MedicalDictionary.dct` (beside the crate root,
outside this git repo) is a ZIP holding `copyright.txt`, `en-US.words`
(63,400), `medical.words` (44,488) and `drugs.words` (10,019). It is untracked
and referenced nowhere in the code.

**Verdict: usable as a gap-analysis oracle ("which words are we missing?") and
for nothing else. No word from it may be copied into `medical.dic`.**

- `medical.words` is **99.7% OpenMedSpel** (proven by diffing against a Wayback
  recovery of the original e-medtools download; a local OpenMedSpel-derived
  dictionary corroborates 91.75% raw / **98.01%** excluding space-segmented
  artifacts). OpenMedSpel is **GPL** per its author's own archived README — but
  the author **never shipped a LICENSE file and never stated a GPL version**
  (Debian downstreams it as GPL-3+).
- **The trap:** the archive's `copyright.txt` quotes OpenMedSpel's *"provided
  'as is', with no warranty of any kind"* disclaimer while **omitting the GPL
  sentence**. Keeping the warranty disclaimer and dropping the copyleft notice
  is a license violation, not a shortcut.
- `drugs.words` is only **35–45% OpenMedSpel** (local check: **35.35%**), so
  ~**6,800 drug names** have no stated provenance and sit under ComponentOne's
  *"All rights reserved"*, which permits distribution only *"with any
  applications that use the C1SpellChecker component"* — **a component this
  crate does not use.**
- e-MedTools is dead (HTTP 522 since ~2019–2020), so the OpenMedSpel author
  cannot be asked to clarify the GPL version or grant an exception.

**Recommendation: remove or explicitly quarantine the file.** It is untracked and
unreferenced, so removal is safe — and because it lives outside this crate's git
repo, git will never flag its presence.
