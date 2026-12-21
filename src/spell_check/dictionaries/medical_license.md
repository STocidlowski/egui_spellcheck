# Medical dictionary — source data license & attributions

_Last updated: 2026-12-21._

> **Current build.** `medical.dic` was regenerated on 2026-12-21 and has
> **30,257 entries**. Its sources are **RxNorm** and **HPO**, read from UMLS
> 2026AA, and **ICD-10-CM**, read directly from the CDC/NCHS FY2027 release and
> not from UMLS. The `#`-comment provenance header at the top of `medical.dic`
> records the sources, their UMLS restriction levels, the date and the entry
> count, and is the record to trust. The last published crate (0.36.3) had
> 25,703 entries.
>
> MeSH was evaluated and **rejected**; it is not in the shipped build. See the
> MeSH section below.

The `medical.dic` / `medical.aff` files are a **generated word list**, not a
copy of any source database. They are produced by
`src/medical_dictionary_generator/` from the **UMLS Metathesaurus** and the
**CDC/NCHS ICD-10-CM** release. Only individual dictionary words survive
generation — no codes, identifiers, hierarchies, relationships or definitions
from the source vocabularies are reproduced.

The generator code is licensed under MPL-2.0, but the **data** below is governed
by the following third-party licenses. See the repository-root
`THIRD_PARTY_NOTICES.md` for the full statement.

## Sources in the public build

The maintainer's rule for the public build is that only sources at Source
Restriction Level (SRL) 0 in the release's own `MRSAB.RRF` are read from UMLS.
The generator enforces this by default. In UMLS 2026AA, RXNORM (version
`20AA_260302F`) and HPO (version `2025_11_24`) are SRL 0; ICD10CM is SRL 4,
MedDRA 3 and SNOMED CT US 9. SRL 0 does not mean free of terms: the general
terms of the UMLS licence and each publisher's own terms still apply.

### RxNorm (SAB = RXNORM)
Produced by the U.S. National Library of Medicine (NLM). Its terms of service
(<https://www.nlm.nih.gov/research/umls/rxnorm/docs/termsofservice.html>,
verified 2026-12-21) say the RxNorm normalized names and codes are "in the
public domain as it is created by the U.S. government" and that "it is requested
that in any subsequent use, NLM be given appropriate acknowledgement."
Attribution, in NLM's requested wording:

> This product uses publicly available data courtesy of the U.S. National
> Library of Medicine (NLM), National Institutes of Health, Department of Health
> and Human Services; NLM is not responsible for the product and does not
> endorse or recommend this or any other product.

The same terms ask redistributors to keep the data current or disclose that it
is not. Disclosure for this crate:

> The medical vocabulary in this crate includes words derived from RxNorm version
> 20AA_260302F, as contained in UMLS 2026AA. It is a static snapshot and **does
> not reflect the most current/accurate data available from NLM**.

The snapshot includes brand names RxNorm marks obsolete (e.g. Vioxx); the
presence of a name does not mean the product is marketed.

### ICD-10-CM (CDC/NCHS release, not UMLS)
Developed by the U.S. Centers for Disease Control and Prevention, National
Center for Health Statistics (CDC/NCHS). Read from `icd10cm-tabular_-2027.xml`
in the FY2027 release (effective October 1, 2026); `THIRD_PARTY_NOTICES.md`
gives the download URL and checksum.

The CDC ICD-10-CM pages carry no ICD-10-CM-specific copyright or reuse statement
(verified 2026-12-21). The CDC index page says "The World Health Organization
(WHO), which owns and publishes ICD-10, authorized NCHS to develop ICD-10-CM."
CDC's general policy (<https://www.cdc.gov/other/agencymaterials.html>) says
"Most of the information on the CDC and ATSDR websites is not subject to
copyright, is in the public domain, and may be freely used or reproduced without
obtaining copyright permission.", with conditions including "Attribution to the
agency that developed the material must be provided in your use of the
materials.", "You must state that the material is otherwise available on the
agency website for no charge." and "You may not change the substantive content
of the materials". This file records those statements; it does not decide how
they apply to ICD-10-CM, nor whether a word list extracted from the descriptions
changes their "substantive content" (see `THIRD_PARTY_NOTICES.md`). Attribution
used by this project:

> This product includes words derived from ICD-10-CM (FY2027 release), developed
> by the Centers for Disease Control and Prevention (CDC), National Center for
> Health Statistics (NCHS). The material is otherwise available on the agency
> website for no charge: <https://www.cdc.gov/nchs/icd/icd-10-cm/files.html>.

The UMLS copy (`SAB = ICD10CM`) is not used: UMLS applies Category 4
restrictions to it for U.S. users and Category 3 for non-U.S. users. Earlier
builds did read that copy, and an earlier revision of this file wrongly
described it as public domain with no attribution required. The current build
lacks only fourteen of the previous build's headwords, ten of them code or junk tokens (listed in
`THIRD_PARTY_NOTICES.md`).

### HPO — Human Phenotype Ontology (SAB = HPO)
© The Human Phenotype Ontology Consortium. Provided under the consortium's own
HPO licence (a custom licence, not a Creative Commons one).

The consortium's own licence page
(<https://human-phenotype-ontology.github.io/license.html>, read 2026-12-21)
does **not** name CC BY 4.0 or any other standard licence. It states that the
HPO files are "freely available" and that "anyone can download the HPO and
use the ontologies or other HPO files under three conditions":

1. "That the Human Phenotype Ontology Consortium is acknowledged and cited
   properly."
2. "That any HPO Consortium file(s) displayed publicly include the date(s)
   and/or version number(s) of the relevant HPO file(s)."
3. "That neither the content of the HPO file(s) nor the logical relationships
   embedded within the HPO file(s) be altered in any way."

It also says "Services and products have to display a short acknowledgement
statement, that makes clear that the service/product is using HPO", with this wording: "This service/product is using the Human
Phenotype Ontology (*version information*). Find out more at
<http://www.human-phenotype-ontology.org>."

**Open question, not resolved here.** This project ships individual words
extracted from HPO term labels, filtered and merged with other sources, not
the HPO files themselves. Whether condition 3 reaches a derived word list is
a licence-interpretation question for the maintainer or counsel; this file
records the terms and does not answer it. Third-party reports that HPO is
"CC BY 4.0" could not be traced to an official HPO source and should not be
relied on.

Link status on 2026-12-21: `https://hpo.jax.org/app/license` (the URL HPO's
own GitHub `LICENSE.md` and README still point to) and
`https://hpo.jax.org/license` return 404; `https://hpo.jax.org` loads.

Attribution used by this project:

> This product is using the Human Phenotype Ontology (version 2025-11-24, as
> distributed in UMLS 2026AA). Find out more at
> <http://www.human-phenotype-ontology.org>. See Köhler S, et al. "The Human
> Phenotype Ontology in 2021." Nucleic Acids Research.

## Access to the source data — UMLS Metathesaurus

The RxNorm and HPO rows are read from UMLS, so its licence applies to the
shipped file. Downloading/using the UMLS Metathesaurus source files
(`MRCONSO.RRF`, etc.) requires accepting the UMLS Metathesaurus License
Agreement with the NLM (<https://www.nlm.nih.gov/research/umls/>). Anyone
regenerating `medical.dic` must hold a valid UMLS license; the generator cannot
currently read NLM's standalone RxNorm release instead.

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
top — which is why the public build reads only SRL 0 sources from UMLS and takes
ICD-10-CM from CDC/NCHS.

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

The generator's restriction-level check refuses these by default. It can add them
via `--include-licensed` for private use, but the resulting dictionary MUST NOT be redistributed and is **not** the file shipped here:

- **SNOMED CT US Edition** (SAB = SNOMEDCT_US) — requires a SNOMED CT Affiliate
  License (<https://www.snomed.org/get-snomed>). © SNOMED International.
- **MedDRA** (SAB = MDR) — requires a MedDRA subscription
  (<https://www.meddra.org>); redistribution prohibited.

## ⚠️ Two `medical.dic` files on disk — counts rechecked 2026-12-21

| File | Entries (declared count line) | What it is |
| --- | --- | --- |
| `licensed/medical.dic` | **60,580** | built with `--include-licensed`; contains **SNOMED CT + MedDRA**. |
| `src/spell_check/dictionaries/medical.dic` | **30,257** | the file compiled into the crate via `include_str!`. Regenerated on 2026-12-21 from UMLS 2026AA (HPO, RXNORM) and the CDC/NCHS FY2027 ICD-10-CM release. |

`licensed/` is gitignored and `Cargo.toml`-excluded, and no code reads it — so it
is invisible to git and to `cargo package`. But:

> **Copying this working tree (rather than cloning it) redistributes
> restrictively licensed SNOMED CT + MedDRA data sitting on disk.** `cp -r`, a
> container image, a backup or a shared drive all carry `licensed/` along.
> Delete it before handing the directory to anyone.

The size gap is expected (licensed sources excluded).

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
> The shipped `medical.dic` (30,257 entries) is therefore built without MeSH. The
> MeSH measurements here were made against the earlier 2026-12-08 build (27,756
> entries) and have not been repeated.
> **No MeSH data is used in any dictionary shipped here.** If MeSH is ever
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
  admits **9,474 new head words** against the 2026-12-08 build — **27,756 → 37,230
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
