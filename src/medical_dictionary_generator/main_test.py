"""Unit tests for the medical spellcheck generator."""

import os
import tempfile

from enums import UMLSLanguageOfTerm, UMLSSuppresssFlag, UMLSTermAbbreviation
from main import (
    AFF_CONTENT,
    CHEMICAL_LOCANT_MIN_LEN,
    CRATE_ROOT,
    EN_US_AFF,
    EN_US_DIC,
    FREE_SAB,
    ICONV_FOLDS,
    INCLUDED_SAB,
    LATIN_PLURAL_CLASSES,
    LICENSED_SAB,
    MIN_DECAPITALISE_LEN,
    MUST_HAVE_TERMS,
    ORGANISM_TUIS,
    OUTPUT_DIR,
    DROP_COUNTS,
    ReferenceDictionaryError,
    _parse_included_sab,
    add_hyphen_sub_parts,
    add_lowercase_headwords,
    build_word_set,
    classify_hunspell_casing,
    collapse_attested_pairs,
    collapse_case_variants,
    collapse_genitives,
    collapse_hyphenated_words,
    collapse_plurals,
    detect_umls_release,
    ensure_must_have_terms,
    expand_word,
    extract_words,
    fold_diacritics,
    is_relevant,
    is_valid_alnum_token,
    load_excluded_cuis,
    load_reference_words,
    load_reference_words_expanded,
    log_parse_drop_counts,
    medical_affix_rules,
    parse_affix_rules,
    parse_line,
    provenance_comment,
    remove_reference_words,
    resolve_reference_dictionary,
    write_dictionary,
)

AFF_SAMPLE = """SET UTF-8

PFX U Y 1
PFX U   0     un         .

PFX A Y 1
PFX A   0     re         .

SFX G Y 2
SFX G   e     ing        e
SFX G   0     ing        [^e]

SFX P Y 3
SFX P   y     iness      [^aeiou]y
SFX P   0     ness       [aeiou]y
SFX P   0     ness       [^y]

SFX S Y 4
SFX S   y     ies        [^aeiou]y
SFX S   0     s          [aeiou]y
SFX S   0     es         [sxzh]
SFX S   0     s          [^sxzhy]
"""

SAMPLE = (
    "C0000005|ENG|P|L0000005|PF|S0007492|Y|A26634265||M0019694|D012711|MSH|PEP|"
    "D012711|(131)I-Macroaggregated Albumin|0|N|256|"
)
FRENCH = (
    "C0000005|FRE|P|L6220710|PF|S7133957|Y|A13433185||M0019694|D012711|MSHFRE|PEP|"
    "D012711|Albumine|3|N||"
)
SUPPRESSED = (
    "C0000005|ENG|S|L0270109|PF|S0007491|Y|A26634266||M0019694|D012711|MSH|ET|"
    "D012711|Obsoleteword|0|O|256|"
)
# A MeSH Supplementary Concept Record name (TTY=NM): a systematic chemical name
# that should be dropped by the TTY filter even though it is English and not
# suppressed.
CHEMICAL_NM = (
    "C0000123|ENG|S|L0000123|PF|S0000123|Y|A00000123|||C012345|MSH|NM|"
    "C012345|2-(acetyloxy)benzoic acid compound|0|N|256|"
)
# An abbreviation (TTY=AB): a contracted form, not a word a clinician dictates.
ABBREVIATION_AB = (
    "C0000234|ENG|S|L0000234|PF|S0000234|Y|A00000234|||012345|SNOMEDCT_US|AB|"
    "012345|MI|0|N|256|"
)
# An obsolete entry term (TTY=OET): non-current content dropped by the filter.
OBSOLETE_OET = (
    "C0000345|ENG|S|L0000345|PF|S0000345|Y|A00000345|||012346|SNOMEDCT_US|OET|"
    "012346|Oldterm|0|N|256|"
)
# A clinical concept from an included source (SNOMEDCT_US) with a dictatable
# term type (PT): kept by the default SAB allow-list.
SNOMED_SAMPLE = (
    "C0004238|ENG|P|L0004238|PF|S0016288|Y|A02923541|||49436004|SNOMEDCT_US|PT|"
    "49436004|Atrial fibrillation|9|N|256|"
)
# An English, non-suppressed concept from a source that is NOT in the default
# allow-list (NCBI Taxonomy - a bacterium species name): dropped by the SAB
# filter even though language/suppress/TTY would otherwise keep it.
NCBI_SPECIES = (
    "C0314745|ENG|P|L0314745|PF|S0357757|Y|A00000999|||562|NCBI|SCN|"
    "562|Escherichia coli|0|N|256|"
)


def test_parse_line_basic():
    concept = parse_line(SAMPLE)
    assert concept is not None
    assert concept.CUI == "C0000005"
    assert concept.LAT == UMLSLanguageOfTerm.ENG
    assert concept.STR == "(131)I-Macroaggregated Albumin"
    assert concept.SUPPRESS == UMLSSuppresssFlag.N
    assert concept.ISPREF is True


def test_parse_line_blank_and_malformed():
    assert parse_line("") is None
    assert parse_line("not|enough|fields") is None


def test_is_relevant_language_and_suppress():
    # included_sab=set() accepts all sources, isolating the language/suppress
    # checks from the SAB allow-list (SAMPLE is from MSH, not in the default).
    assert is_relevant(parse_line(SAMPLE), included_sab=set()) is True
    assert is_relevant(parse_line(FRENCH), included_sab=set()) is False
    assert is_relevant(parse_line(SUPPRESSED), included_sab=set()) is False


def test_obsolete_rxnorm_brand_names_are_kept():
    # RxNorm obsoletes a brand when it leaves the market; the name is still a
    # correct spelling that clinicians write. Only RXNORM + BN + obsolete (O)
    # is let through; every other suppressed row stays dropped.
    def row(sab, tty, suppress, name="Vioxx"):
        return f"C0000001|ENG|P|L1|PF|S1|Y|A1||1||{sab}|{tty}|1|{name}|0|{suppress}|256|"

    obsolete_brand = parse_line(row("RXNORM", "BN", "O"))
    assert obsolete_brand is not None and obsolete_brand.SUPPRESS == UMLSSuppresssFlag.O
    assert is_relevant(obsolete_brand) is True
    assert is_relevant(obsolete_brand, keep_obsolete_brands=False) is False
    # Obsolete, but not a brand name.
    assert is_relevant(parse_line(row("RXNORM", "SCD", "O"))) is False
    # A brand name suppressed by an editor rather than obsoleted.
    assert is_relevant(parse_line(row("RXNORM", "BN", "E"))) is False
    assert is_relevant(parse_line(row("RXNORM", "BN", "Y"))) is False
    # An obsolete brand-typed row from another source.
    assert is_relevant(parse_line(row("MMSL", "BN", "O")), included_sab=set()) is False
    # A current brand is unaffected either way.
    assert is_relevant(parse_line(row("RXNORM", "BN", "N")), keep_obsolete_brands=False) is True
    words = build_word_set([obsolete_brand])
    assert "Vioxx" in words, words
    assert build_word_set([obsolete_brand], keep_obsolete_brands=False) == set()


def test_is_relevant_sab_filter():
    # By default only the freely redistributable sources (FREE_SAB) are kept.
    snomed = parse_line(SNOMED_SAMPLE)
    assert snomed is not None and snomed.SAB == "SNOMEDCT_US"
    # SNOMED CT is a restrictively licensed source, excluded from the free
    # default so the bundled output can be published.
    assert is_relevant(snomed) is False
    # ...but kept when the licensed sources are explicitly included.
    assert is_relevant(snomed, included_sab=FREE_SAB | LICENSED_SAB) is True
    # A non-allow-listed source (NCBI taxonomy) is dropped by default...
    species = parse_line(NCBI_SPECIES)
    assert species is not None and species.SAB == "NCBI"
    assert is_relevant(species) is False
    # ...but accepted when the SAB filter is disabled (empty set = all sources).
    assert is_relevant(species, included_sab=set()) is True
    # MSH is not in the default allow-list either.
    assert is_relevant(parse_line(SAMPLE)) is False


def test_is_relevant_drops_chemical_tty():
    # Chemical-name-heavy term types (here NM, a MeSH SCR name) are dropped even
    # when English and non-suppressed. included_sab=set() isolates the TTY check
    # (the fixture is from MSH, outside the default SAB allow-list).
    concept = parse_line(CHEMICAL_NM)
    assert concept is not None
    assert concept.TTY == UMLSTermAbbreviation.NM
    assert is_relevant(concept, included_sab=set()) is False


def test_is_relevant_drops_abbreviation_and_obsolete_tty():
    # Abbreviations/acronyms/short forms and obsolete content are dropped even
    # when English and non-suppressed.
    # included_sab=set() isolates the TTY check from the SAB allow-list (the
    # fixtures are SNOMEDCT_US, a licensed source outside the free default).
    ab = parse_line(ABBREVIATION_AB)
    assert ab is not None
    assert ab.TTY == UMLSTermAbbreviation.AB
    assert is_relevant(ab, included_sab=set()) is False

    oet = parse_line(OBSOLETE_OET)
    assert oet is not None
    assert oet.TTY == UMLSTermAbbreviation.OET
    assert is_relevant(oet, included_sab=set()) is False


def test_extract_words_filters_numbers_and_punctuation():
    words = list(extract_words("(131)I-Macroaggregated Albumin 5mg, well-being"))
    # Hyphenated runs of letters are kept as a single token.
    assert "I-Macroaggregated" in words
    assert "Albumin" in words
    assert "well-being" in words
    # No digits, single letters or empty tokens.
    assert all(not any(ch.isdigit() for ch in w) for w in words)
    assert "I" not in words


def test_extract_words_drops_amino_acid_sequences():
    # Hyphenated runs of single letters are biological sequences, not words.
    assert list(extract_words("A-T")) == []
    assert list(extract_words("A-T-G-G")) == []
    assert list(extract_words("a-t-a-t-t-t-g-g-c-g-a-t-g-g-c-t-t-c")) == []
    # Real hyphenated words and mixed tokens are still kept.
    assert "well-being" in list(extract_words("well-being"))
    assert "I-Macroaggregated" in list(extract_words("I-Macroaggregated"))


def test_extract_words_drops_peptide_sequences():
    # Three-letter amino acid sequences (and capped/modified variants) are
    # chemical notations, not words, so they must be dropped.
    assert list(extract_words("Val-Leu-Asn-Tyr-Tyr-Val-Trp")) == []
    assert list(extract_words("Val-Leu-Gly-OH")) == []
    assert list(extract_words("Val-Lys")) == []
    assert list(extract_words("Val-Lys-PABC-DOX")) == []
    assert list(extract_words("Val-MeArg-Gly-Asp")) == []
    assert list(extract_words("Val-leu")) == []  # lower-case variant
    # Real hyphenated words with at most one amino-acid-looking component stay.
    assert "well-being" in list(extract_words("well-being"))
    assert "I-Macroaggregated" in list(extract_words("I-Macroaggregated"))
    assert "Pro-American" in list(extract_words("Pro-American"))


def test_extract_words_drops_spelled_out_peptide_names():
    # Spelled-out peptide / acyl chemical names are not words.
    assert list(extract_words("glutamyl-leucyl-aspartyl-leucyl-alanyl-valyl-glutamyl-phenylalanine")) == []
    assert list(extract_words("glutamyl-lysyl")) == []
    assert list(extract_words("glutamyl-phenylalanine")) == []
    assert list(extract_words("glutamyl-methionine")) == []
    assert list(extract_words("glutamyl-tRNA")) == []
    assert list(extract_words("GLUTAMYL-L-TYROSYL-L-PROLYL")) == []
    assert list(extract_words("glutamyl-L-tyrosyl-L-cysteinyl-L-cysteinyl-L-asparaginyl")) == []
    # Full amino-acid names on their own remain valid dictionary words.
    assert "phenylalanine" in list(extract_words("phenylalanine"))
    assert "glutamyl" in list(extract_words("glutamyl"))
    # Ordinary hyphenated words are still kept.
    assert "well-being" in list(extract_words("well-being"))
    assert "Pro-American" in list(extract_words("Pro-American"))
    assert "I-Macroaggregated" in list(extract_words("I-Macroaggregated"))


def test_collapse_hyphenated_words():
    words = {
        # Repetitive hyphenated compounds: parts are independently coverable, so
        # they should be dropped (Hunspell accepts them via BREAK).
        "cytokine-induced",
        "Cytokine-Induced",
        "Cytokine-associated",
        "Cytokine-Cytokine",
        # Standalone medical words that cover the parts above.
        "cytokine",
        # A hyphenated word whose second part is NOT covered anywhere -> kept.
        "I-Macroaggregated",
    }
    # "induced" / "associated" come from the base (en_US) reference.
    reference = {"induced", "associated"}
    result = collapse_hyphenated_words(words, reference)
    assert "cytokine-induced" not in result
    assert "Cytokine-Induced" not in result
    assert "Cytokine-associated" not in result
    assert "Cytokine-Cytokine" not in result
    # Standalone roots and un-coverable hyphenated words remain.
    assert "cytokine" in result
    assert "I-Macroaggregated" in result


def test_collapse_hyphenated_words_no_reference():
    # Without a reference set, parts must be covered by standalone medical words.
    words = {"surgically-placed", "surgically", "placed", "hemoglobinuria-associated"}
    result = collapse_hyphenated_words(words)
    assert "surgically-placed" not in result  # both parts present standalone
    assert "surgically" in result
    assert "placed" in result
    # "associated" is not present standalone, so this one is kept.
    assert "hemoglobinuria-associated" in result


def test_build_word_set_skips_irrelevant():
    concepts = [parse_line(SAMPLE), parse_line(FRENCH), parse_line(SUPPRESSED)]
    # included_sab=set() accepts all sources so this exercises language/suppress.
    words = build_word_set(concepts, included_sab=set())
    assert "Albumin" in words
    assert "Albumine" not in words  # French, filtered out
    assert "Obsoleteword" not in words  # suppressed


def test_build_word_set_applies_sab_filter():
    # With an allow-list, only words from included sources survive. SNOMEDCT_US
    # is a licensed source, so it is added explicitly here to exercise the
    # keep-branch alongside the dropped sources.
    concepts = [parse_line(SNOMED_SAMPLE), parse_line(NCBI_SPECIES), parse_line(SAMPLE)]
    words = build_word_set(concepts, included_sab=FREE_SAB | LICENSED_SAB)
    assert "Atrial" in words and "fibrillation" in words  # SNOMEDCT_US, kept
    assert "Escherichia" not in words  # NCBI species name, dropped
    assert "coli" not in words
    assert "Albumin" not in words  # MSH, not in the default allow-list


def test_load_excluded_cuis_reads_organism_tuis():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "MRSTY.RRF")
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("C0000001|T007|A1|Bacterium|AT1|256|\n")   # organism
            handle.write("C0000002|T047|A2|Disease|AT2|256|\n")     # not organism
            handle.write("C0000003|T005|A3|Virus|AT3|256|\n")       # organism
        cuis = load_excluded_cuis(path)
        assert cuis == {"C0000001", "C0000003"}


def test_load_excluded_cuis_missing_file():
    assert load_excluded_cuis(os.path.join(tempfile.gettempdir(), "no_mrsty.rrf")) == set()


def test_build_word_set_excludes_organism_cuis():
    # The SNOMED clinical concept is kept; an organism concept (same allowed
    # source, SNOMEDCT_US) is dropped purely because its CUI is excluded.
    organism = (
        "C0085496|ENG|P|L0085496|PF|S0085496|Y|A00009999|||3092008|SNOMEDCT_US|PT|"
        "3092008|Bacillus cereus|0|N|256|"
    )
    concepts = [parse_line(SNOMED_SAMPLE), parse_line(organism)]
    words = build_word_set(
        concepts,
        included_sab=FREE_SAB | LICENSED_SAB,
        exclude_cuis={"C0085496"},
    )
    assert "fibrillation" in words            # clinical concept kept
    assert "Bacillus" not in words            # organism CUI dropped
    assert "cereus" not in words


def test_organism_tuis_cover_expected_kingdoms():
    # Sanity: bacteria, fungi and viruses are all in the excluded set.
    assert {"T007", "T004", "T005"} <= ORGANISM_TUIS


def test_load_reference_words_strips_flags_and_count():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "ref.dic")
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("3\n")  # leading count line
            handle.write("albumin/SM\n")
            handle.write("running po:verb\n")
            handle.write("Crohn's\n")
        ref = load_reference_words(path)
        # Count line ignored; flags and morphological data stripped; lower-cased.
        assert "albumin" in ref
        assert "running" in ref
        assert "crohn's" in ref
        assert "3" not in ref


def test_load_reference_words_missing_file():
    assert load_reference_words(os.path.join(tempfile.gettempdir(), "does_not_exist.dic")) == set()


def test_remove_reference_words_case_insensitive():
    words = {"Albumin", "metformin", "troponin"}
    reference = {"albumin"}  # already in en_US (lower-cased)
    result = remove_reference_words(words, reference)
    assert "Albumin" not in result  # removed despite different casing
    assert "metformin" in result
    assert "troponin" in result


def test_remove_reference_words_empty_reference_keeps_all():
    words = {"metformin", "troponin"}
    assert remove_reference_words(words, set()) == words


def test_parse_affix_rules_reads_cross_and_payload():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "ref.aff")
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(AFF_SAMPLE)
        rules = parse_affix_rules(path)
        assert set("UAGPS").issubset(rules)
        # Header line itself must not become a rule (4-field headers are skipped).
        assert all(r.add or r.strip is not None for r in rules["S"])
        # Cross-product flag is taken from the class header.
        assert all(r.cross for r in rules["U"])
        # "0" strip/add normalised to empty string.
        u_rule = rules["U"][0]
        assert u_rule.strip == "" and u_rule.add == "un"


def test_expand_word_generates_derived_forms():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "ref.aff")
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(AFF_SAMPLE)
        rules = parse_affix_rules(path)
        # willing/UPY-style: prefix "un" + suffix "ness" cross-product.
        forms = expand_word("willing", "UP", rules)
        assert {"willing", "unwilling", "willingness", "unwillingness"} <= forms
        # wind/UASG-style: prefixes + "-ing" suffix.
        forms = expand_word("wind", "UAG", rules)
        assert {"wind", "unwind", "rewind", "winding", "unwinding", "rewinding"} <= forms
        # A word with no flags only yields itself.
        assert expand_word("metformin", "", rules) == {"metformin"}


def test_load_reference_words_expanded_removes_derived_noise():
    with tempfile.TemporaryDirectory() as tmp:
        dic = os.path.join(tmp, "ref.dic")
        aff = os.path.join(tmp, "ref.aff")
        with open(aff, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(AFF_SAMPLE)
        with open(dic, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("1\n")
            handle.write("willing/UP\n")
        ref = load_reference_words_expanded(dic, aff)
        # Derived forms are now part of the reference set (lower-cased)...
        assert {"willing", "unwilling", "willingness", "unwillingness"} <= ref
        # ...so they are removed from a medical list case-insensitively.
        medical = {"Unwilling", "Unwillingness", "metformin"}
        result = remove_reference_words(medical, ref)
        assert result == {"metformin"}


def test_load_reference_words_expanded_falls_back_without_aff():
    with tempfile.TemporaryDirectory() as tmp:
        dic = os.path.join(tmp, "ref.dic")
        with open(dic, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("1\n")
            handle.write("willing/UP\n")
        # Missing/empty aff: only the bare head word is loaded.
        ref = load_reference_words_expanded(dic, os.path.join(tmp, "missing.aff"))
        assert ref == {"willing"}


def test_collapse_case_variants_keeps_lowercase_root():
    words = {
        # Triplet that collapses onto the lower-case form.
        "cytokine", "Cytokine", "CYTOKINE",
        # Pair with no lower-case form: keep the Title-case (fewest capitals),
        # not the ALL-CAPS variant.
        "Tylenol", "TYLENOL",
        # All-caps only (no lower / title form): kept as-is.
        "MRSA",
        # Unique lower-case word.
        "metformin",
    }
    result = collapse_case_variants(words)
    assert "cytokine" in result
    assert "Cytokine" not in result and "CYTOKINE" not in result
    assert "Tylenol" in result and "TYLENOL" not in result
    assert "MRSA" in result
    assert "metformin" in result
    # Each lower-cased word appears exactly once.
    assert len(result) == len({w.lower() for w in result})


def test_ensure_must_have_terms_readds_missing():
    # "pneumonia" is missing and not covered by the reference -> re-added.
    # "edema" is covered by the (base dictionary) reference -> not re-added.
    # "metformin" already present -> untouched.
    words = {"metformin"}
    must_have = {"pneumonia", "edema", "metformin"}
    reference = {"edema"}
    result = ensure_must_have_terms(words, must_have=must_have, reference=reference)
    assert "pneumonia" in result  # re-added
    assert "edema" not in result  # covered by en_US, intentionally not re-added
    assert "metformin" in result  # already present


def test_ensure_must_have_terms_case_insensitive_present():
    # A capitalised variant already present counts as present (no duplicate).
    words = {"Pneumonia"}
    result = ensure_must_have_terms(words, must_have={"pneumonia"}, reference=set())
    assert "pneumonia" not in result  # not re-added as a separate lower-case form
    assert result == {"Pneumonia"}


def test_default_must_have_terms_are_extractable_words():
    # Every curated must-have term must survive tokenisation (i.e. be a valid
    # single word), so the safety net can always re-add it.
    for term in MUST_HAVE_TERMS:
        assert list(extract_words(term)) == [term], term


def test_parse_included_sab():
    assert _parse_included_sab(None) is None          # use default INCLUDED_SAB
    assert _parse_included_sab("all") == set()         # accept every source
    assert _parse_included_sab("") == set()
    assert _parse_included_sab("MSH, NCI ,RXNORM") == {"MSH", "NCI", "RXNORM"}
    # The default allow-list excludes the taxonomy source.
    assert "NCBI" not in INCLUDED_SAB
    # The default is the freely redistributable set; the restrictively licensed
    # sources (SNOMED CT, MedDRA) are opt-in only via --include-licensed.
    assert INCLUDED_SAB == FREE_SAB
    assert "RXNORM" in INCLUDED_SAB
    assert "SNOMEDCT_US" not in INCLUDED_SAB
    assert "SNOMEDCT_US" in LICENSED_SAB
    assert "MDR" in LICENSED_SAB
    # Free and licensed sets must not overlap.
    assert FREE_SAB.isdisjoint(LICENSED_SAB)


def test_write_dictionary_format():
    with tempfile.TemporaryDirectory() as tmp:
        dic_path, aff_path = write_dictionary(["beta", "Alpha", "alpha"], output_dir=tmp)
        assert os.path.exists(dic_path)
        assert os.path.exists(aff_path)
        lines = open(dic_path, encoding="utf-8").read().splitlines()
        # First line is the word count.
        assert lines[0] == str(len(lines) - 1)
        # De-duplicated and sorted (case-insensitive primary order).
        assert lines[1:] == ["Alpha", "alpha", "beta"]
        aff = open(aff_path, encoding="utf-8").read()
        assert aff.startswith("SET UTF-8")
        assert "SFX S" in aff


def test_write_dictionary_emits_affix_flags():
    with tempfile.TemporaryDirectory() as tmp:
        dic_path, _ = write_dictionary(
            ["millilitre", "sepsis"],
            output_dir=tmp,
            flags={"millilitre": "S"},
        )
        lines = open(dic_path, encoding="utf-8").read().splitlines()
        assert lines[1:] == ["millilitre/S", "sepsis"]
        # The flag is included in the count line as a normal entry.
        assert lines[0] == "2"


def test_medical_affix_rules_has_plural_suffix():
    rules = medical_affix_rules()
    assert "S" in rules
    assert all(rule.kind == "SFX" for rule in rules["S"])


def test_collapse_plurals_basic_pair():
    # The regular singular/plural pair collapses onto "millilitre/S"; the plural
    # entry is dropped and the singular is tagged with the S flag.
    words = {"millilitre", "millilitres", "sepsis"}
    remaining, flags = collapse_plurals(words)
    assert "millilitres" not in remaining
    assert "millilitre" in remaining
    assert flags == {"millilitre": "S"}
    # A word with no stored plural is untouched and unflagged.
    assert "sepsis" in remaining


def test_collapse_plurals_case_insensitive():
    # A capitalised plural ("Millimoles") collapses onto the lower-case singular
    # ("millimole"); Hunspell accepts the capitalised plural from the lower root.
    words = {"millimole", "Millimoles"}
    remaining, flags = collapse_plurals(words)
    assert "Millimoles" not in remaining
    assert remaining == {"millimole"}
    assert flags == {"millimole": "S"}


def test_collapse_plurals_es_and_ies():
    # "-es" after a sibilant and "y"->"ies" plurals are recognised too.
    words = {"reflex", "reflexes", "biopsy", "biopsies"}
    remaining, flags = collapse_plurals(words)
    assert remaining == {"reflex", "biopsy"}
    assert flags == {"reflex": "S", "biopsy": "S"}


def test_collapse_plurals_keeps_unpaired_plural():
    # A plural with no stored singular survives (we never invent the singular).
    words = {"forceps", "adnexa"}
    remaining, flags = collapse_plurals(words)
    assert remaining == {"forceps", "adnexa"}
    assert flags == {}


def test_medical_affix_rules_has_genitive_suffix():
    rules = medical_affix_rules()
    assert "M" in rules
    suffixes = rules["M"]
    assert suffixes and all(rule.kind == "SFX" for rule in suffixes)
    # The single rule appends "'s" with no condition/strip.
    rule = suffixes[0]
    assert rule.add == "'s" and rule.strip == ""


def test_collapse_genitives_basic_pair():
    # The base/genitive pair collapses onto "Towne/M"; the "'s" entry is dropped
    # and the base word is tagged with the M flag.
    words = {"Towne", "Towne's", "sepsis"}
    remaining, flags = collapse_genitives(words)
    assert "Towne's" not in remaining
    assert "Towne" in remaining
    assert flags == {"Towne": "M"}
    # A word with no stored genitive is untouched and unflagged.
    assert "sepsis" in remaining


def test_collapse_genitives_case_insensitive():
    # A differently-cased genitive collapses onto the stored base word.
    words = {"tourette", "Tourette's"}
    remaining, flags = collapse_genitives(words)
    assert "Tourette's" not in remaining
    assert remaining == {"tourette"}
    assert flags == {"tourette": "M"}


def test_collapse_genitives_keeps_unpaired_genitive():
    # A "'s" form with no stored base survives (we never invent the base).
    words = {"Down's", "sepsis"}
    remaining, flags = collapse_genitives(words)
    assert remaining == {"Down's", "sepsis"}
    assert flags == {}


def test_plural_and_genitive_flags_combine():
    # Mirrors the issue example: Tourette has both a plural (collapsed to /S) and
    # a genitive (collapsed to /M); the two passes' flags merge into "Tourette/SM".
    words = {"Tourette", "Tourettes", "Tourette's", "Towne", "Towne's"}
    words, plural_flags = collapse_plurals(words)
    assert "Tourettes" not in words
    words, genitive_flags = collapse_genitives(words)
    assert "Tourette's" not in words and "Towne's" not in words
    head_flags: dict[str, str] = {}
    for word, flag in plural_flags.items():
        head_flags[word] = head_flags.get(word, "") + flag
    for word, flag in genitive_flags.items():
        head_flags[word] = head_flags.get(word, "") + flag
    assert head_flags["Tourette"] == "SM"
    assert head_flags["Towne"] == "M"


def test_collapse_genitives_then_write_emits_M_flag():
    words = {"Towne", "Towne's"}
    remaining, flags = collapse_genitives(words)
    with tempfile.TemporaryDirectory() as tmp:
        dic_path, _ = write_dictionary(remaining, output_dir=tmp, flags=flags)
        lines = open(dic_path, encoding="utf-8").read().splitlines()
        assert lines[1:] == ["Towne/M"]


# ===========================================================================
# Item 1 - the de-duplication footgun
# ===========================================================================

def test_reference_default_points_at_a_real_file():
    # The default reference used to be derived from OUTPUT_DIR, which resolved to
    # <generator>/dictionaries/en_US.dic - a path that does not exist - so
    # de-duplication silently no-oped and the output grew ~37%.
    assert os.path.exists(EN_US_DIC), EN_US_DIC
    assert os.path.exists(EN_US_AFF), EN_US_AFF
    assert EN_US_DIC.endswith(os.path.join("spell_check", "dictionaries", "en_US.dic"))


def test_reference_resolution_is_independent_of_output_dir():
    # The two must never share a base again.
    assert os.path.dirname(EN_US_DIC) != OUTPUT_DIR
    assert EN_US_DIC.startswith(CRATE_ROOT)
    assert OUTPUT_DIR.startswith(CRATE_ROOT)


def test_missing_reference_is_a_hard_error_by_default():
    missing = os.path.join(tempfile.gettempdir(), "definitely_not_here.dic")
    try:
        resolve_reference_dictionary(missing, "")
    except ReferenceDictionaryError as exc:
        assert "not found" in str(exc)
        return
    raise AssertionError("a missing reference must raise, not warn")


def test_missing_reference_opt_out_flag():
    missing = os.path.join(tempfile.gettempdir(), "definitely_not_here.dic")
    dic, aff = resolve_reference_dictionary(
        missing, "", allow_missing_reference=True
    )
    assert dic is None and aff is None  # dedup disabled, no exception


def test_empty_exclude_dic_disables_dedup_without_error():
    dic, aff = resolve_reference_dictionary("", "")
    assert dic is None and aff is None


def test_resolve_reference_passes_through_real_paths():
    dic, aff = resolve_reference_dictionary(EN_US_DIC, EN_US_AFF)
    assert (dic, aff) == (EN_US_DIC, EN_US_AFF)
    # A missing .aff is not fatal (affix expansion is an optimisation).
    dic, aff = resolve_reference_dictionary(
        EN_US_DIC, os.path.join(tempfile.gettempdir(), "nope.aff")
    )
    assert (dic, aff) == (EN_US_DIC, None)


def test_dedup_cannot_silently_noop():
    # The real failure mode, end to end: with a valid reference the words that
    # en_US already covers are removed; with de-dup disabled they are not. If a
    # missing reference silently no-oped, the two counts would be equal.
    rows = [
        # "Albumin" and "running" are ordinary English words present in en_US.
        "C0000005|ENG|P|L0000005|PF|S0007492|Y|A26634265||M0019694|D012711|RXNORM|PT|"
        "D012711|Albumin running|0|N|256|",
        "C0000006|ENG|P|L0000006|PF|S0007493|Y|A26634266||M0019695|D012712|RXNORM|PT|"
        "D012712|Troponin|0|N|256|",
    ]
    with tempfile.TemporaryDirectory() as tmp:
        mrconso = os.path.join(tmp, "MRCONSO.RRF")
        with open(mrconso, "w", encoding="utf-8", newline="\n") as fh:
            fh.write("\n".join(rows) + "\n")
        out = os.path.join(tmp, "out")
        from main import generate

        dic, _ = generate(
        allow_restricted_sources=True,  # pipeline test, not a public build
            umls_location=tmp, output_dir=out, exclude_dic=EN_US_DIC,
            exclude_aff=EN_US_AFF, mrsty_file=None, ensure_must_have=False,
            stamp_provenance=False,
        )
        # Compared case-insensitively: the de-capitalisation pass (see
        # add_lowercase_headwords) legitimately rewrites "Albumin" -> "albumin",
        # and this test is about de-duplication, not casing.
        with_dedup = {
            ln.split("/")[0].lower()
            for ln in open(dic, encoding="utf-8").read().splitlines()[1:]
        }
        dic2, _ = generate(
        allow_restricted_sources=True,  # pipeline test, not a public build
            umls_location=tmp, output_dir=out, exclude_dic="",
            mrsty_file=None, ensure_must_have=False, stamp_provenance=False,
        )
        without_dedup = {
            ln.split("/")[0].lower()
            for ln in open(dic2, encoding="utf-8").read().splitlines()[1:]
        }
    assert "albumin" in without_dedup and "troponin" in without_dedup
    assert "albumin" not in with_dedup, "de-dup did not remove an en_US word"
    assert "troponin" in with_dedup
    assert len(with_dedup) < len(without_dedup)


def test_generate_fails_fast_on_missing_reference():
    # generate() must validate the reference BEFORE streaming MRCONSO.
    from main import generate

    raised = False
    try:
        generate(
        allow_restricted_sources=True,  # pipeline test, not a public build
            umls_location=tempfile.gettempdir(),
            mrconso_file="does-not-exist.rrf",
            output_dir=tempfile.gettempdir(),
            exclude_dic=os.path.join(tempfile.gettempdir(), "nope.dic"),
        )
    except ReferenceDictionaryError:
        raised = True
    assert raised


def test_cli_flags_parse():
    # argparse validates every help string when the flag is added (a literal '%'
    # raises ValueError), so simply building the parser catches malformed help.
    from main import _parse_args

    args = _parse_args(["--limit", "1", "--allow-missing-reference"])
    assert args.limit == 1 and args.allow_missing_reference is True


# ===========================================================================
# Item 2 - unknown enum values must be counted, not silently dropped
# ===========================================================================

SLK_ROW = (
    "C0004238|SLK|P|L0004238|PF|S0016288|Y|A02923541|||49436004|SNOMEDCT_US|PT|"
    "49436004|Atrial fibrillation|9|N|256|"
)
SLV_ROW = (
    "C0004238|SLV|P|L0004238|PF|S0016289|Y|A02923542|||49436004|SNOMEDCT_US|PT|"
    "49436004|Atrial fibrillation|9|N|256|"
)
UNKNOWN_LAT_ROW = (
    "C0004238|ZZZ|P|L0004238|PF|S0016290|Y|A02923543|||49436004|SNOMEDCT_US|PT|"
    "49436004|Atrial fibrillation|9|N|256|"
)


def test_slk_and_slv_languages_parse():
    # 239,988 MRCONSO rows carried these LAT values and were silently dropped.
    for row in (SLK_ROW, SLV_ROW):
        concept = parse_line(row)
        assert concept is not None, row
        assert concept.STR == "Atrial fibrillation"
    from enums import UMLSLanguageOfTerm

    assert UMLSLanguageOfTerm.SLK == "SLK"
    assert UMLSLanguageOfTerm.SLV == "SLV"
    # They are non-English, so they are still filtered out of the word list.
    assert is_relevant(parse_line(SLK_ROW), included_sab=set()) is False


def test_unknown_enum_value_is_counted_not_silent():
    DROP_COUNTS.clear()
    assert parse_line(UNKNOWN_LAT_ROW) is None
    assert DROP_COUNTS["LAT=ZZZ"] == 1
    log_parse_drop_counts()
    DROP_COUNTS.clear()


def test_drop_counts_reset_between_parses():
    DROP_COUNTS.clear()
    parse_line(SLK_ROW)
    assert not DROP_COUNTS  # known value: nothing counted


def test_unknown_tty_is_counted():
    DROP_COUNTS.clear()
    row = (
        "C0004238|ENG|P|L0004238|PF|S0016288|Y|A02923541|||49436004|SNOMEDCT_US|"
        "QQQ|49436004|Atrial fibrillation|9|N|256|"
    )
    assert parse_line(row) is None
    assert DROP_COUNTS["TTY=QQQ"] == 1
    DROP_COUNTS.clear()


# ===========================================================================
# Item 4 - alphanumeric (digit-bearing) tokens
# ===========================================================================

def test_extract_words_keeps_clinical_alphanumeric_tokens():
    # The shipped dictionary used to contain ZERO digits, so every one of these
    # was flagged as misspelled.
    for text, expected in [
        ("HbA1c", "HbA1c"),
        ("G6PD", "G6PD"),
        ("IL-6", "IL-6"),
        ("CD4", "CD4"),
        ("SARS-CoV-2", "SARS-CoV-2"),
        ("COVID-19", "COVID-19"),
        ("B12", "B12"),
        ("NaHCO3", "NaHCO3"),
    ]:
        assert expected in list(extract_words(text)), text


def test_extract_words_rejects_code_and_strength_noise():
    # Vertebral ranges, RxNorm strengths, ordinals, excipient polymers and
    # lower-case chemical fragments must NOT enter the dictionary, whatever
    # their provenance.
    for junk in [
        "T11-T12", "C12-C14", "25MG", "24HR", "12y",
        "Kenalog-40", "Stalevo-100", "PEG-400", "PPG-26", "1st", "24th",
        "ceteareth-20", "oligopeptide-74", "type1", "beta-1a",
    ]:
        assert list(extract_words(junk)) == [], junk
        assert not is_valid_alnum_token(junk), junk


def test_icd10_code_rule_is_provenance_aware():
    # The ICD-10 *shape* rule must only fire for rows that actually come from
    # ICD10CM. Shape alone cannot tell a diagnosis code from a real term:
    # B12/B6 are vitamins, C18/C19 are complement components and cytokeratin
    # genes, T11/T12 are thyroid receptors, Q10 is congenital hypothyroidism
    # screening - all real, all matching ^[A-TV-Z][0-9]{2}$.
    # NOTE: two-letter-plus-digit codes such as ICD-10's "QA0" are NOT filtered,
    # because the shape collides with real terms that must survive (CD4, CO2,
    # GM1, PO4). There are 2 such tokens in the 2026AA FREE corpus.
    for code in ["I70", "O157", "C18"]:
        assert not is_valid_alnum_token(code, from_icd10cm=True), code
        assert is_valid_alnum_token(code), code          # other SABs: kept
        assert code in list(extract_words(code, from_icd10cm=False)), code
        assert list(extract_words(code, from_icd10cm=True)) == [], code
    # A dotted code is split on the '.', and the alphabetic prefix is rejected
    # by the same rule, so nothing survives.
    assert list(extract_words("J63.4", from_icd10cm=True)) == []
    assert list(extract_words("J63.4")) == ["J63"]
    # ... and the vitamins/genes survive a non-ICD10CM parse.
    assert "B12" in list(extract_words("Vitamin B12"))
    assert "C18" in list(extract_words("Complement C18"))


def test_is_valid_alnum_token_accepts_real_terms():
    for good in ["CD4", "CD8", "HbA1c", "G6PD", "IL-6", "IgG1", "PCV13",
                 "FEV1", "CO2", "MLH1", "SARS-CoV-2", "Anti-GD1a", "T2"]:
        assert is_valid_alnum_token(good), good


def test_extract_words_allow_digits_false_restores_old_behaviour():
    # Digits act as separators: "HbA1c" -> "HbA" + "c" (c is dropped, <2 chars).
    assert list(extract_words("HbA1c", allow_digits=False)) == ["HbA"]
    assert list(extract_words("SpO2", allow_digits=False)) == ["SpO"]
    assert "HbA1c" not in list(extract_words("HbA1c", allow_digits=False))


def test_generated_dictionary_contains_digits():
    # End-to-end: the written .dic must contain digit-bearing entries.
    with tempfile.TemporaryDirectory() as tmp:
        dic, _ = write_dictionary(["HbA1c", "CD4", "zinc"], output_dir=tmp)
        text = open(dic, encoding="utf-8").read()
        assert "HbA1c" in text and "CD4" in text


# ===========================================================================
# Item 5 - MUST_HAVE_TERMS coverage
# ===========================================================================

def test_extract_words_rescues_locant_prefixed_chemical_names():
    # With digits as word characters, "2-methylbutyryl-CoA" arrives as ONE token
    # and the alphanumeric policy rejects it (leading digit). Before digits were
    # word characters it split on the digit and yielded "methylbutyryl". Without
    # the locant fallback 393 in-sample tokens regressed; this pins the fix.
    assert "methylbutyryl-CoA" in list(extract_words("2-methylbutyryl-CoA"))
    assert "methylglutaconic" in list(
        extract_words("(2S)-2-methylglutaconic acid")
    )
    assert "naphthylamine" in list(extract_words("1-naphthylamine"))
    assert "diphosphoglycerate" in list(extract_words("2,3-diphosphoglycerate"))
    # The fallback is narrow: an upper-case or short remainder stays rejected, so
    # the unit fragments a digit-split used to leak do not come back.
    for junk in ["25MG", "24HR", "12y", "1st"]:
        assert list(extract_words(junk)) == [], junk
    assert CHEMICAL_LOCANT_MIN_LEN == 6


def test_must_have_terms_covers_clinical_abbreviations():
    # A precision audit measured 37 of 49 routine abbreviations absent from the
    # shipped dictionary; these are the ones that must never be missing again.
    probe = [
        "NPO", "PRN", "BID", "TID", "QID", "DKA", "HCV", "HBV", "NICU", "PICU",
        "CMP", "BMP", "ABG", "HTN", "ESRD", "IBS", "IBD", "AFib", "SpO2",
        "HbA1c", "eGFR", "BRCA1", "CYP3A4", "IL-6", "CD4", "G6PD", "TFTs",
        "PLT", "WBC", "HGB", "RDW", "OGTT", "MRCP", "ERCP", "POCUS", "SBO",
    ]
    missing = [t for t in probe if t not in MUST_HAVE_TERMS]
    assert not missing, f"abbreviations missing from MUST_HAVE_TERMS: {missing}"


def test_must_have_terms_recovers_delisted_brands():
    # Brands a 2026AA regen drops because RxNorm marks them SUPPRESS=O but which
    # are still dictated constantly.
    probe = ["Zofran", "Synercid", "Ofirmev", "Axid", "Talwin", "Mefoxin",
             "Sulfazine", "Vesanoid", "Evusheld"]
    missing = [t for t in probe if t not in MUST_HAVE_TERMS]
    assert not missing, f"delisted brands missing from MUST_HAVE_TERMS: {missing}"


def test_must_have_terms_is_large_and_all_extractable():
    assert len(MUST_HAVE_TERMS) > 400  # was 124
    for term in MUST_HAVE_TERMS:
        assert list(extract_words(term)) == [term], term


def test_must_have_terms_have_no_case_collisions():
    # Two entries differing only in case would fight each other in
    # collapse_case_variants and one would silently win.
    seen: dict[str, str] = {}
    clashes = []
    for term in MUST_HAVE_TERMS:
        low = term.lower()
        if low in seen and seen[low] != term:
            clashes.append((seen[low], term))
        seen.setdefault(low, term)
    assert not clashes, f"case-colliding must-have terms: {clashes}"


# ===========================================================================
# Item 6 - Latin/Greek morphology, applied only to attested pairs
# ===========================================================================

def test_affix_flags_and_classes_stay_in_sync():
    # A flag in AFF_CONTENT that no collapse pass applies is pure false-accept
    # risk with no size benefit; a class with no AFF_CONTENT rule is dead code.
    rules = medical_affix_rules()
    for flag, pairs in LATIN_PLURAL_CLASSES.items():
        assert flag in rules, f"flag {flag} has no SFX class in AFF_CONTENT"
        generated = {(r.strip, r.add) for r in rules[flag]}
        assert generated == set(pairs), (flag, generated, set(pairs))
    # And the pre-existing flags are untouched.
    assert "S" in rules and "M" in rules


def test_collapse_attested_pairs_us_i():
    words = {"alveolus", "alveoli", "diverticulosis"}
    remaining, flags = collapse_attested_pairs(words)
    assert "alveoli" not in remaining
    assert flags == {"alveolus": "I"}
    # No attested plural -> no flag (this is what keeps false accepts at zero).
    assert "diverticulosis" in remaining


def test_collapse_attested_pairs_a_ae_and_um_a():
    words = {"areola", "areolae", "acetabulum", "acetabula"}
    remaining, flags = collapse_attested_pairs(words)
    assert remaining == {"areola", "acetabulum"}
    assert flags == {"areola": "E", "acetabulum": "U"}


def test_collapse_attested_pairs_greek_sis_and_x():
    words = {"dermatosis", "dermatoses", "pneumothorax", "pneumothoraces"}
    remaining, flags = collapse_attested_pairs(words)
    assert remaining == {"dermatosis", "pneumothorax"}
    assert flags == {"dermatosis": "G", "pneumothorax": "X"}


def test_collapse_attested_pairs_does_not_invent_plurals():
    # The blanket rule would have generated ~1,200 non-words ("diverticuloses",
    # "sarcoidoses", "anaphylaxes", ...). None may be produced here.
    words = {"diverticulosis", "sarcoidosis", "anaphylaxis", "kyphosis"}
    remaining, flags = collapse_attested_pairs(words)
    assert remaining == words
    assert flags == {}


def test_collapse_attested_pairs_expands_back_to_the_attested_form():
    # The point of the flag: Hunspell must regenerate the exact dropped form.
    rules = medical_affix_rules()
    forms = expand_word("alveolus", "I", rules)
    assert "alveoli" in forms
    forms = expand_word("pneumothorax", "X", rules)
    assert "pneumothoraces" in forms


def test_bare_latin_rules_would_overgenerate_which_is_why_attestation_gates_them():
    # Documents WHY the flags are only applied to attested pairs: the raw rules
    # happily invent non-words. "sepsis" -> "sepses" is exactly the kind of false
    # accept a blanket -sis -> -ses rule would have shipped (~1,200 of them).
    rules = medical_affix_rules()
    assert "sepses" in expand_word("sepsis", "G", rules)
    # ...and the generator never emits that flag for a word with no attested
    # plural, so the rule is unreachable in practice.
    _, flags = collapse_attested_pairs({"sepsis"})
    assert flags == {}


# ===========================================================================
# Item 7 - curly apostrophe (ICONV)
# ===========================================================================

def test_aff_has_iconv_for_the_curly_apostrophe():
    # Dictation software emits U+2019; without ICONV "Tourette\u2019s" is rejected
    # while "Tourette's" is accepted.
    assert "ICONV ’ '" in AFF_CONTENT
    # The declared count must equal the number of ICONV rules, or the parser
    # fails and the whole dictionary silently fails open.
    lines = [ln for ln in AFF_CONTENT.splitlines() if ln.startswith("ICONV")]
    assert lines[0] == f"ICONV {len(lines) - 1}", lines[0]


def test_aff_iconv_folds_the_diacritics_umls_actually_contains():
    # medical.dic and en_US.dic are pure ASCII, so every accented eponym
    # (Charcot, Sjogren, Kienbock, Meniere, Brown-Sequard) was flagged when
    # dictated with its accents. The generator folds the dictionary side; these
    # rules fold the user-input side.
    rules = {}
    for ln in AFF_CONTENT.splitlines():
        parts = ln.split()
        if len(parts) == 3 and parts[0] == "ICONV":
            rules[parts[1]] = parts[2]
    for accented, ascii_form in ICONV_FOLDS:
        assert rules.get(accented) == ascii_form, (accented, ascii_form)
    # And folding a real corpus token produces the ASCII form we store.
    assert fold_diacritics("Sjögren") == "Sjogren"
    assert fold_diacritics("Charcôt's") == "Charcot's"
    assert fold_diacritics("Brown-Séquard") == "Brown-Sequard"
    assert fold_diacritics("plain") == "plain"


def test_generated_dictionary_is_pure_ascii():
    # The ICONV strategy only works if the dictionary side stays ASCII.
    with tempfile.TemporaryDirectory() as tmp:
        dic, _ = write_dictionary(
            ["Sjogren", "Charcot", "Kienbock"], output_dir=tmp
        )
        text = open(dic, encoding="utf-8").read()
        assert text.isascii()


def test_extract_words_folds_diacritics():
    # Folding happens before tokenising, so an accented letter never becomes a
    # word separator (folding per-token would give "Sj" + "gren").
    assert "Sjogren" in list(extract_words("Sjögren syndrome"))
    assert "Charcot-Marie-Tooth" in list(
        extract_words("Charcot-Marie-Tooth disease")
    )
    # (the trailing "'s" is removed later by collapse_genitives, not here)
    assert "Meniere's" in list(extract_words("Menière's disease"))
    # The whole hyphenated token is what extract_words yields; the standalone
    # sub-part is add_hyphen_sub_parts' job (tested separately).
    assert "Brown-Sequard" in list(extract_words("Brown-Séquard syndrome"))
    assert not any(
        ord(c) > 127 for c in "".join(extract_words("Sjögren Kienböck"))
    )


# ===========================================================================
# Item 9 - capitalisation: a capitalised head word must accept lower-case input
# ===========================================================================

def test_classify_hunspell_casing_matches_spellbook():
    # Values are spellbook's own unit tests (src/lib.rs:573-581), transliterated.
    assert classify_hunspell_casing("foobar") == "none"
    assert classify_hunspell_casing("Foobar") == "init"
    assert classify_hunspell_casing("FOOBAR") == "all"
    assert classify_hunspell_casing("fooBar") == "camel"
    assert classify_hunspell_casing("FooBar") == "pascal"
    # Digits are neither upper nor lower, so they do not change the class.
    assert classify_hunspell_casing("HbA1c") == "pascal"
    assert classify_hunspell_casing("NPO") == "all"
    assert classify_hunspell_casing("eclampsia") == "none"


def test_add_lowercase_headwords_replaces_init_and_adds_twins():
    words = {"Eclampsia", "NPO", "HbA1c", "Eclampsias", "Tylenol", "tylenol", "CT"}
    out, twins = add_lowercase_headwords(words)
    # init-class: REPLACED (a lower-case head word already accepts Title+ALLCAPS).
    assert "eclampsia" in out and "Eclampsia" not in out
    # all/pascal-class: ADDED alongside, because a lower-case head word does not
    # accept a Pascal input (spellbook titlecase() lower-cases the tail).
    assert "npo" in out and "NPO" in out
    assert "hba1c" in out and "HbA1c" in out
    # A word whose lower-case twin is already present is left alone (that group
    # is collapse_case_variants' job, not this pass's).
    assert "Tylenol" in out and "tylenol" in out
    # Too-short acronyms are untouched - their capitalisation is the point.
    assert "CT" in out and "ct" not in out
    assert MIN_DECAPITALISE_LEN == 3
    # The twins are reported so their affix flags can be carried over.
    assert twins == {"npo": "NPO", "hba1c": "HbA1c"}


def test_generate_carries_flags_onto_lowercase_twins():
    # generate() must give an added lower-case twin the affix flags its source
    # ended up with, or "npos" would be rejected while "NPOs" is accepted.
    from main import generate

    with tempfile.TemporaryDirectory() as tmp:
        mrconso = os.path.join(tmp, "MRCONSO.RRF")
        rows = []
        for i, s in enumerate(["NPO", "NPO", "NPOs", "NPOs"]):
            rows.append(
                f"C{i:07d}|ENG|P|L{i:07d}|PF|S{i:07d}|Y|A{i:08d}||||"
                f"RXNORM|IN|{i}|{s}|0|N||"
            )
        with open(mrconso, "w", encoding="utf-8", newline=chr(10)) as fh:
            fh.write(chr(10).join(rows) + chr(10))
        dic, _ = generate(
        allow_restricted_sources=True,  # pipeline test, not a public build
            umls_location=tmp, output_dir=os.path.join(tmp, "out"),
            exclude_dic="", mrsty_file=None, ensure_must_have=False,
            stamp_provenance=False,
        )
        lines = {
            ln.split("/")[0]: ln
            for ln in open(dic, encoding="utf-8").read().splitlines()[1:]
        }
        assert "NPO" in lines and "npo" in lines, sorted(lines)
        assert lines["npo"].endswith("/S"), lines


def test_generate_decapitalises_by_default():
    from main import generate

    with tempfile.TemporaryDirectory() as tmp:
        mrconso = os.path.join(tmp, "MRCONSO.RRF")
        rows = []
        for i, (sab, tty, s) in enumerate(
            [("RXNORM", "IN", "Eclampsia"), ("RXNORM", "IN", "Eclampsia"),
             ("RXNORM", "IN", "Eclampsia"), ("RXNORM", "IN", "Eclampsia")]
        ):
            rows.append(
                f"C{i:07d}|ENG|P|L{i:07d}|PF|S{i:07d}|Y|A{i:08d}||||"
                f"{sab}|{tty}|{i}|{s}|0|N||"
            )
        with open(mrconso, "w", encoding="utf-8", newline=chr(10)) as fh:
            fh.write(chr(10).join(rows) + chr(10))
        out = os.path.join(tmp, "out")
        dic, _ = generate(
        allow_restricted_sources=True,  # pipeline test, not a public build
            umls_location=tmp, output_dir=out, exclude_dic="",
            mrsty_file=None, ensure_must_have=False, stamp_provenance=False,
        )
        words = {ln.split("/")[0] for ln in open(dic, encoding="utf-8").read().splitlines()[1:]}
        assert "eclampsia" in words and "Eclampsia" not in words
        dic2, _ = generate(
        allow_restricted_sources=True,  # pipeline test, not a public build
            umls_location=tmp, output_dir=out, exclude_dic="",
            mrsty_file=None, ensure_must_have=False, stamp_provenance=False,
            decapitalise=False,
        )
        kept = {ln.split("/")[0] for ln in open(dic2, encoding="utf-8").read().splitlines()[1:]}
        assert "Eclampsia" in kept and "eclampsia" not in kept


# ===========================================================================
# Item 10 - hyphen sub-parts and remaining gaps
# ===========================================================================

def test_add_hyphen_sub_parts_emits_parts_but_keeps_wholes():
    out = add_hyphen_sub_parts(["Cheyne-Stokes", "well-being", "plain"])
    assert {"Cheyne-Stokes", "Cheyne", "Stokes"} <= out
    assert {"well", "being"} <= out and "plain" in out
    # A part shorter than 2 chars is dropped, and a part is never empty.
    assert "" not in out and "a" not in add_hyphen_sub_parts(["A-B"])


def test_add_hyphen_sub_parts_is_not_frequency_filtered():
    # Measured: a "part must appear in >= 2 head words" filter cut the benefit
    # from 73% to 12% because 91% of parts occur in exactly one head word. The
    # pass must stay unfiltered, so a part seen once still survives.
    out = add_hyphen_sub_parts(["Zygotrixi-Stokes"])
    assert "Zygotrixi" in out and "Stokes" in out


def test_add_hyphen_sub_parts_rejects_code_noise_parts():
    # Parts go through the same token validators as whole words, so a numeric
    # strength part is not emitted on its own. (A peptide string never reaches
    # this pass at all - extract_words already dropped it - so this tests the
    # part validator, not the peptide filter.)
    out = add_hyphen_sub_parts(["Kenalog-40", "Stalevo-100"])
    assert "Kenalog" in out and "Stalevo" in out
    assert "40" not in out and "100" not in out
    # MAX_TOKEN_LEN only trims digit-bearing tokens; a long all-alphabetic part
    # is a real clinical word ("esophagogastroduodenoscopy" is 26) and is kept.
    out2 = add_hyphen_sub_parts(["Esophagogastroduodenoscopy-Bar"])
    assert "Esophagogastroduodenoscopy" in out2 and "Bar" in out2


def test_add_hyphen_sub_parts_is_provenance_aware():
    # An ICD-10-shaped part is only rejected when the caller says the source is
    # ICD10CM.
    assert "C18" in add_hyphen_sub_parts(["Complement-C18"])
    assert "C18" not in add_hyphen_sub_parts(["Complement-C18"], from_icd10cm=True)


def test_fold_diacritics_is_idempotent_and_ascii_only():
    for s in ["Sj\u00f6gren", "Charc\u00f4t", "Meni\u00e8re", "plain", "a-b-c"]:
        once = fold_diacritics(s)
        assert fold_diacritics(once) == once
        assert once.isascii()


def test_aff_iconv_covers_every_folded_character():
    # Every character fold_diacritics can strip must have a matching ICONV rule,
    # or accented *input* would not fold the same way as the dictionary.
    aff = AFF_CONTENT
    for src, dst in ICONV_FOLDS:
        assert f"ICONV {src} {dst}" in aff, src
    assert f"ICONV {len(ICONV_FOLDS) + 1}" in aff  # count line covers the folds + apostrophe


# ===========================================================================
# Item 11 - MeSH as an optional source
# ===========================================================================

def test_load_mesh_words_requires_a_single_token_label():
    # "whole-label" means the label yields exactly ONE token. A qualifier label
    # like "Aspirin/administration & dosage" must contribute nothing; Aspirin
    # may only enter through a label that is itself just "Aspirin".
    import mesh_source as mesh
    from main import load_mesh_words

    path = os.path.join(tempfile.mkdtemp(), "mesh.nt")
    m, v, rdf = mesh.MESH_NS, mesh.MESH_VOCAB, mesh.RDF_TYPE

    def descriptor(dnum, mnum, tnum, label):
        return [
            f"<{m}D{dnum}> <{rdf}> <{v}TopicalDescriptor> .",
            f"<{m}D{dnum}> <{v}preferredConcept> <{m}M{mnum}> .",
            f"<{m}D{dnum}> <{v}concept> <{m}M{mnum}> .",
            f"<{m}M{mnum}> <{rdf}> <{v}Concept> .",
            f"<{m}M{mnum}> <{v}preferredTerm> <{m}T{tnum}> .",
            f"<{m}M{mnum}> <{v}term> <{m}T{tnum}> .",
            f"<{m}T{tnum}> <{v}prefLabel> \"{label}\"@en .",
        ]

    lines = (
        descriptor("000001", "0000001", "0000001", "Zygotrixi")
        # A qualifier pair: two tokens, must contribute nothing. "Zygotrixi"
        # may only enter through a label that is itself just "Zygotrixi".
        + descriptor("000002Q000008", "0000002", "0000002",
                     "Zygotrixi/administration & dosage")
        # A two-word descriptor: cannot be a .dic entry at all.
        + descriptor("000003", "0000003", "0000003", "Zygotrixi Syndrome")
    )
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    words = load_mesh_words(path)
    assert words == {"Zygotrixi"}, words


def test_mesh_provenance_line_names_the_release_and_attribution():
    # NLM's terms require a frozen snapshot to disclose that it is frozen, and
    # require the attribution phrase to appear conspicuously.
    lines = provenance_comment(10, mesh_year=2026)
    mesh_line = [ln for ln in lines if "MeSH" in ln]
    assert len(mesh_line) == 1, lines
    assert "2026" in mesh_line[0]
    assert "Courtesy of the U.S. National Library of Medicine" in mesh_line[0]
    assert "does NOT reflect the most current" in mesh_line[0]
    # Absent when MeSH was not used - a FREE_SAB-only build must not claim it.
    assert not any("MeSH" in ln for ln in provenance_comment(10))


def test_aff_declares_digits_as_word_chars():
    # Mirrors en_US.aff so "HbA1c" is one token to Hunspell as well as to us.
    assert "WORDCHARS 0123456789" in AFF_CONTENT


def test_write_dictionary_is_utf8_with_curly_safe_aff():
    with tempfile.TemporaryDirectory() as tmp:
        _, aff_path = write_dictionary(["Tourette"], output_dir=tmp)
        aff = open(aff_path, encoding="utf-8").read()
        assert "ICONV ’ '" in aff


# ===========================================================================
# Item 8 - provenance stamping
# ===========================================================================

def test_provenance_header_shape():
    lines = provenance_comment(
        entry_count=42, umls_location="", included_sab={"RXNORM"}, generated_utc="X"
    )
    assert all(ln.startswith("#") for ln in lines)
    assert any("entries: 42" in ln for ln in lines)
    assert any("RXNORM" in ln for ln in lines)
    assert any("generated (UTC): X" in ln for ln in lines)


def test_write_dictionary_emits_provenance_before_the_count_line():
    with tempfile.TemporaryDirectory() as tmp:
        header = ["# one", "# two"]
        dic, _ = write_dictionary(
            ["alpha", "beta"], output_dir=tmp, provenance=header
        )
        lines = open(dic, encoding="utf-8").read().splitlines()
        assert lines[:2] == header
        # The count line is the first NON-comment line and is still parseable.
        body = [ln for ln in lines if not ln.startswith("#")]
        assert body[0] == "2"
        assert body[1:] == ["alpha", "beta"]


def test_no_generated_entry_starts_with_hash():
    # spellbook silently DROPS any entry line beginning with '#', so a word like
    # that would vanish without an error. write_dictionary must refuse instead.
    with tempfile.TemporaryDirectory() as tmp:
        try:
            write_dictionary(["#oops", "alpha"], output_dir=tmp)
        except ValueError as exc:
            assert "#" in str(exc)
            return
        raise AssertionError("an entry starting with '#' must be rejected")


def test_comment_lines_never_inline():
    # An inline comment would be stored as part of the word.
    with tempfile.TemporaryDirectory() as tmp:
        dic, _ = write_dictionary(
            ["alpha"], output_dir=tmp, provenance=["# header"]
        )
        for line in open(dic, encoding="utf-8").read().splitlines():
            if line.startswith("#"):
                assert "#" not in line[1:]
            else:
                assert "#" not in line


def test_detect_umls_release_from_meta_dir():
    with tempfile.TemporaryDirectory() as tmp:
        meta = os.path.join(tmp, "2031ZZ", "META")
        os.makedirs(meta)
        # No MRSAB.RRF -> fall back to the release in the path.
        assert detect_umls_release(meta) == "2031ZZ"
        with open(os.path.join(meta, "MRSAB.RRF"), "w", encoding="utf-8") as fh:
            fh.write("x|y|z|w|v|u|t|s|r|2031ZZ|\n")
            fh.write("x|y|z|w|v|u|t|s|r|2031ZZ|\n")
        assert detect_umls_release(meta) == "2031ZZ"


def test_provenance_is_written_by_generate(tmp_dir=None):
    # generate() stamps by default; --no-provenance-stamp turns it off.
    with tempfile.TemporaryDirectory() as tmp:
        from main import generate

        generate(
        allow_restricted_sources=True,  # pipeline test, not a public build
            umls_location=tempfile.gettempdir(),
            mrconso_file="does-not-exist.rrf",
            output_dir=tmp,
            exclude_dic="",
            mrsty_file=None,
            limit=0,
            ensure_must_have=False,
        )
        first = open(os.path.join(tmp, "medical.dic"), encoding="utf-8").read()
        assert first.startswith("# medical.dic")
        assert "# UMLS release:" in first
        generate(
        allow_restricted_sources=True,  # pipeline test, not a public build
            umls_location=tempfile.gettempdir(),
            mrconso_file="does-not-exist.rrf",
            output_dir=tmp,
            exclude_dic="",
            mrsty_file=None,
            limit=0,
            ensure_must_have=False,
            stamp_provenance=False,
        )
        second = open(os.path.join(tmp, "medical.dic"), encoding="utf-8").read()
        assert not second.startswith("#")


# ===========================================================================
# Determinism: the generator must produce byte-identical output across
# processes. A `set` of strings iterates in hash order, and CPython randomises
# string hashing per process unless PYTHONHASHSEED is pinned, so any keep/drop
# decision that depends on set iteration order makes the shipped medical.dic
# unreproducible. This actually happened: four runs of identical input produced
# four files differing in 3-6 capitalised entries (HbS, UTIs, IBS, CRPS, TTS,
# ACTUATS, ROS) - a clinical term could silently vanish from a regeneration.
# ===========================================================================

# Words chosen so that an SFX-S form collides case-insensitively with BOTH a
# capitalised acronym and the lower-case twin add_lowercase_headwords invents.
# `Hb` + `s` -> `hbs`, and the list holds `HbS` (real UMLS term, sickle
# haemoglobin) plus `hbs` (our synthetic twin). The same shape repeats for
# IB/IBS, CRP/CRPS, TT/TTS, UTI/UTIs, ACTUAT/ACTUATS.
_COLLAPSE_SEED_WORDS = [
    "Hb", "HbS", "IB", "IBS", "CRP", "CRPS", "TT", "TTS", "UTI", "UTIs",
    "ACTUAT", "ACTUATS", "ROS", "RO", "millilitre", "millilitres",
    "Towne", "Towne's", "alveolus", "alveoli", "sepsis", "dermatosis",
]

# A tiny driver that runs the real pipeline stages and prints the resulting
# dictionary body, so a byte comparison covers the whole collapse chain.
_DETERMINISM_DRIVER = r'''
import json, sys
sys.path.insert(0, %(here)r)
import main

words = set(json.loads(sys.argv[1]))
words, twins = main.add_lowercase_headwords(words)
words, plural_flags = main.collapse_plurals(words)
words, genitive_flags = main.collapse_genitives(words)
words, latin_flags = main.collapse_attested_pairs(words)
head_flags = {}
for flags in (plural_flags, genitive_flags, latin_flags):
    for word, flag in flags.items():
        head_flags[word] = head_flags.get(word, "") + flag
import tempfile, os
with tempfile.TemporaryDirectory() as tmp:
    dic, _ = main.write_dictionary(words, output_dir=tmp, flags=head_flags,
                                   provenance=None)
    sys.stdout.write(open(dic, encoding="utf-8").read())
'''


def _run_under_hash_seeds(driver: str, argv_json: str, seeds=range(8)) -> list[bytes]:
    """Run `driver` in a fresh interpreter per seed; return its stdout bytes."""
    import subprocess
    import sys

    here = os.path.dirname(os.path.abspath(__file__))
    script = driver % {"here": here}
    outputs = []
    for seed in seeds:
        env = dict(os.environ, PYTHONHASHSEED=str(seed))
        proc = subprocess.run(
            [sys.executable, "-c", script, argv_json],
            capture_output=True, env=env, check=True, cwd=here,
        )
        outputs.append(proc.stdout)
    return outputs


def test_collapse_pipeline_is_byte_identical_across_hash_seeds():
    # THE regression test for the non-deterministic generator. Eight fresh
    # interpreters with eight different PYTHONHASHSEED values must agree
    # byte-for-byte on the whole collapse chain's output. Before the fix this
    # produced up to 8 distinct outputs from the same input.
    import json

    outputs = _run_under_hash_seeds(
        _DETERMINISM_DRIVER, json.dumps(_COLLAPSE_SEED_WORDS)
    )
    distinct = set(outputs)
    assert len(distinct) == 1, (
        f"collapse pipeline is NOT deterministic: {len(distinct)} distinct "
        f"outputs over {len(outputs)} hash seeds"
    )
    # Guard against a vacuous pass: the driver must actually emit entries.
    body = outputs[0].decode().splitlines()
    assert len(body) > 10, body


def test_collapse_keeps_capitalised_acronym_over_lowercase_twin():
    # The tie-break itself, asserted as a semantic (not merely "same twice") and
    # checked across hash seeds so it cannot pass by lucky set order.
    # `HbS` is a real UMLS term; `hbs` is the twin add_lowercase_headwords
    # invents. `Hb` + SFX-S generates `hbs`, and the collapse must drop OUR
    # synthetic twin, never the acronym a clinician actually types.
    import json

    out = _run_under_hash_seeds(
        _DETERMINISM_DRIVER,
        json.dumps(["Hb", "HbS", "IB", "IBS", "CRP", "CRPS"]),
    )
    assert len(set(out)) == 1, "acronym/twin collapse is seed-dependent"
    entries = set(out[0].decode().splitlines()[1:])
    for acronym in ("HbS", "IBS", "CRPS"):
        assert acronym in entries, f"{acronym} dropped - acronym lost to its twin"
    for twin in ("hbs", "ibs", "crps"):
        assert twin not in entries, f"synthetic twin {twin} survived"


def test_collapse_attested_pairs_tiebreak_is_deterministic():
    # collapse_attested_pairs had the identical setdefault-over-a-set bug, and it
    # needs a case-collision to expose it: ALVEOLI (all-caps, from UMLS) plus the
    # `alveoli` twin add_lowercase_headwords invents. `alveolus` + Latin class I
    # derives `alveoli`, so the two twins fight over which one is removed.
    import json

    words = ["alveolus", "ALVEOLI", "areola", "AREOLAE", "sepsis"]
    outputs = _run_under_hash_seeds(_DETERMINISM_DRIVER, json.dumps(words))
    assert len(set(outputs)) == 1, (
        f"collapse_attested_pairs is not deterministic: {len(set(outputs))} "
        f"distinct outputs over {len(outputs)} hash seeds"
    )
    entries = set(outputs[0].decode().splitlines()[1:])
    # The capitalised source form survives; our invented lower-case twin is the
    # one consumed by the collapse.
    assert "ALVEOLI" in entries, entries
    assert "alveoli" not in entries, entries
    assert "AREOLAE" in entries, entries
    assert "areolae" not in entries, entries


def test_lower_map_prefers_capitalised_removal_target():
    # Unit-level: _lower_map stores the word a collapse is allowed to DROP, so
    # the lower-case twin must win the slot and the acronym must be safe. Fed
    # lists in two orders: the buggy version was first-seen-wins over whatever it
    # was handed, so order-independence is exactly what this pins down.
    from main import _lower_map

    expected = {"hbs": "hbs", "ibs": "ibs"}
    assert _lower_map(["hbs", "HbS", "ibs", "IBS"]) == expected
    assert _lower_map(["HbS", "ibs", "HBS", "IBS", "hbs"]) == expected
    # A group with no lower-case twin puts the MOST-capitalised variant in the
    # removal slot, so the fewest-capitals variant survives - matching
    # collapse_case_variants (a Title entry also accepts ALL-CAPS, not vice versa).
    assert _lower_map(["HBS", "Hbs"]) == {"hbs": "HBS"}


def _write(path, text):
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)


# One current SRL-0 source, one current restricted source, and a superseded
# (CURVER=N) row for the SRL-0 source carrying a different level, which must be
# ignored. Fields: 4 = RSAB, 14 = SRL, 22 = CURVER.
_MRSAB_SAMPLE = (
    "C1|C1|RXNORM_25AB|RXNORM|RxNorm|RXNORM|25AB|||2026AA||X|X|0|1|1||||ENG|UTF-8|Y|Y|RXNORM|cite|\n"
    "C2|C2|RXNORM_24AB|RXNORM|RxNorm|RXNORM|24AB|||2025AA||X|X|9|1|1||||ENG|UTF-8|N|Y|RXNORM|cite|\n"
    "C3|C3|ICD10CM_2027|ICD10CM|ICD-10-CM|ICD10CM|2027|||2026AA||X|X|4|1|1||||ENG|UTF-8|Y|Y|ICD10CM|cite|\n"
)


def test_source_restriction_levels_are_read_from_mrsab():
    from main import load_source_restriction_levels

    with tempfile.TemporaryDirectory() as tmp:
        _write(os.path.join(tmp, "MRSAB.RRF"), _MRSAB_SAMPLE)
        assert load_source_restriction_levels(tmp) == {"RXNORM": "0", "ICD10CM": "4"}
    # No MRSAB.RRF means the level cannot be checked; that must not read as "ok".
    with tempfile.TemporaryDirectory() as tmp:
        try:
            load_source_restriction_levels(tmp)
        except FileNotFoundError:
            pass
        else:
            raise AssertionError("a missing MRSAB.RRF must be an error")


def test_restricted_sources_are_refused_for_a_public_build():
    from main import SourceRestrictionError, check_source_restriction_levels

    levels = {"RXNORM": "0", "ICD10CM": "4", "HPO": "0"}
    check_source_restriction_levels({"RXNORM"}, levels)
    check_source_restriction_levels(set(), levels)
    for bad in ({"RXNORM", "ICD10CM"}, {"NOT_IN_MRSAB"}):
        try:
            check_source_restriction_levels(bad, levels)
        except SourceRestrictionError as exc:
            for sab in bad - {"RXNORM"}:
                assert sab in str(exc), exc
        else:
            raise AssertionError(f"{bad} must be refused")


def test_default_sources_exclude_umls_icd10cm():
    # The public build's UMLS sources, both restriction level 0. ICD-10-CM
    # comes from CDC/NCHS through --icd10cm-source, never from MRCONSO.
    assert FREE_SAB == {"RXNORM", "HPO"}
    assert "ICD10CM" not in INCLUDED_SAB


def test_near_miss_obsolete_brands_are_dropped():
    from main import _is_one_edit_apart, drop_near_miss_words

    # One substitution, insertion, deletion, adjacent swap; not two edits.
    assert _is_one_edit_apart("benzoyl", "benzoul")
    assert _is_one_edit_apart("azithromycin", "azinthromycin")
    assert _is_one_edit_apart("carisoprodol", "arisoprodol")
    assert _is_one_edit_apart("benzoyl", "benozyl")
    assert not _is_one_edit_apart("benzoyl", "benzoyl")
    assert not _is_one_edit_apart("vioxx", "viagra")
    assert not _is_one_edit_apart("abcd", "badc")

    accepted = {"azithromycin", "Carisoprodol", "benzoyl", "extra", "Vioxx"}
    kept, dropped = drop_near_miss_words(
        {"Azinthromycin", "Arisoprodol", "Benozyl", "Bextra", "Darvon", "vioxx"}, accepted
    )
    assert kept == {"Darvon", "vioxx"}, kept          # vioxx: same word, other casing
    assert dropped == {
        "Azinthromycin": "azithromycin",
        "Arisoprodol": "carisoprodol",
        "Benozyl": "benzoyl",
        "Bextra": "extra",
    }, dropped
    # Candidates are not screened against each other.
    kept, dropped = drop_near_miss_words({"Zzbrandone", "Zzbrandona"}, {"unrelated"})
    assert kept == {"Zzbrandone", "Zzbrandona"} and not dropped


def test_build_word_set_reports_obsolete_brand_only_words():
    def row(tty, suppress, name):
        return f"C0000001|ENG|P|L1|PF|S1|Y|A1||1||RXNORM|{tty}|1|{name}|0|{suppress}|256|"

    only: set = set()
    words = build_word_set(
        [
            parse_line(row("BN", "O", "Vioxx Oldbrandzz")),
            parse_line(row("BN", "N", "Vioxx")),  # also current, so not "only obsolete"
            parse_line(row("IN", "N", "rofecoxib")),
        ],
        obsolete_brand_only=only,
    )
    assert {"Vioxx", "Oldbrandzz", "rofecoxib"} <= words, words
    assert only == {"Oldbrandzz"}, only


def test_generate_drops_near_miss_obsolete_brands_end_to_end():
    from main import generate

    def row(tty, suppress, name):
        return f"C0000001|ENG|P|L1|PF|S1|Y|A1||1||RXNORM|{tty}|1|{name}|0|{suppress}|256|"

    with tempfile.TemporaryDirectory() as tmp:
        _write(
            os.path.join(tmp, "MRCONSO.RRF"),
            "\n".join(
                [
                    row("IN", "N", "zzithromycin"),
                    row("BN", "O", "Zzinthromycin"),   # one edit from the ingredient
                    row("BN", "O", "Zzithromycim-Plus"),  # ...and so is this one's sub-part
                    row("BN", "O", "Qqdarvonzz"),      # nothing nearby
                ]
            )
            + "\n",
        )

        def entries(**kwargs):
            out = os.path.join(tmp, "out")
            kwargs.setdefault("exclude_dic", None)
            dic, _ = generate(
                umls_location=tmp, output_dir=out, exclude_aff=None,
                mrsty_file=None, ensure_must_have=False, stamp_provenance=False,
                allow_restricted_sources=True, **kwargs,
            )
            with open(dic, encoding="utf-8") as handle:
                return {line.strip().split("/")[0].lower() for line in handle}

        # With no reference dictionary there is nothing to screen against, so
        # the screen is skipped rather than half-applied.
        assert "zzinthromycin" in entries()
        ref_dic = os.path.join(tmp, "ref.dic")
        _write(ref_dic, "1\nplaceholderword\n")
        screened = entries(exclude_dic=ref_dic)
        assert "zzithromycin" in screened and "qqdarvonzz" in screened, screened
        assert "zzinthromycin" not in screened, screened
        # The sub-part of an obsolete hyphenated brand is screened as well: it is
        # the form the tokenizer looks up.
        assert "zzithromycim" not in screened, screened
        kept_all = entries(exclude_dic=ref_dic, drop_brand_near_misses=False)
        assert "zzinthromycin" in kept_all and "zzithromycim" in kept_all, kept_all


def test_generate_refuses_a_restricted_source_before_reading_mrconso():
    from main import SourceRestrictionError, generate

    with tempfile.TemporaryDirectory() as tmp:
        _write(os.path.join(tmp, "MRSAB.RRF"), _MRSAB_SAMPLE)
        # No MRCONSO.RRF exists: reaching the parser would raise a different
        # error, so this also proves the refusal comes first.
        try:
            generate(
                umls_location=tmp,
                output_dir=tmp,
                included_sab={"RXNORM", "ICD10CM"},
                mrsty_file=None,
            )
        except SourceRestrictionError as exc:
            assert "ICD10CM (SRL 4)" in str(exc), exc
        else:
            raise AssertionError("ICD10CM from UMLS must be refused")


_ICD_TABULAR_SAMPLE = """<?xml version="1.0" encoding="utf-8"?>
<ICD10CM.tabular>
  <version>2027</version>
  <introduction><introSection type="instruction"><note>Zzintroword</note></introSection></introduction>
  <chapter>
    <name>1</name>
    <desc>Certain infectious and parasitic diseases (A00-B99)</desc>
    <section id="A00-A09">
      <desc>Intestinal infectious diseases (A00-A09)</desc>
      <diag>
        <name>A00</name>
        <desc>Cholera</desc>
        <includes><note>Zzincludesword</note></includes>
        <excludes1><note>Zzexcludedword (K52.9)</note></excludes1>
        <diag>
          <name>A00.0</name>
          <desc>Cholera due to Vibrio cholerae 01, biovar cholerae</desc>
          <inclusionTerm><note>Classical zzinclusionword</note></inclusionTerm>
          <inclusionTerm><note>pulmonary zzmycetoma (J4B)</note></inclusionTerm>
          <inclusionTerm><note>zzperitoneal disease (K65-K68, K6A) (S00.-)</note></inclusionTerm>
          <codeAlso><note>Zzcodealsoword</note></codeAlso>
        </diag>
      </diag>
    </section>
  </chapter>
</ICD10CM.tabular>
"""


def test_icd10cm_tabular_xml_yields_descriptions_and_inclusion_terms_only():
    from main import detect_icd10cm_release, iter_icd10cm_descriptions, load_icd10cm_words

    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "icd10cm-tabular_-2027.xml")
        _write(path, _ICD_TABULAR_SAMPLE)
        texts = list(iter_icd10cm_descriptions(path))
        assert "Cholera" in texts
        assert "Cholera due to Vibrio cholerae 01, biovar cholerae" in texts
        # Parenthesised code references are pointers, not vocabulary, including
        # the letter-in-third-place categories the code-shape rule cannot see.
        assert "Certain infectious and parasitic diseases" in texts, texts
        assert "pulmonary zzmycetoma" in texts and "zzperitoneal disease" in texts, texts
        assert "Classical zzinclusionword" in texts
        assert "Zzincludesword" in texts
        # Notes that point at other codes, and introduction prose, are not
        # vocabulary for the code they sit under.
        joined = " ".join(texts)
        for absent in ("Zzexcludedword", "Zzcodealsoword", "Zzintroword"):
            assert absent not in joined, texts
        words = load_icd10cm_words(path)
        assert {"Cholera", "Vibrio", "cholerae", "biovar", "zzinclusionword"} <= words, words
        # Code ranges and codes never become words.
        assert not any(w.startswith("A00") or w == "B99" for w in words), words
        assert not {"J4B", "K6A", "K65", "K68"} & {w.upper() for w in words}, words
        assert detect_icd10cm_release(path) == "2027"


def test_icd10cm_order_file_yields_long_descriptions():
    from main import detect_icd10cm_release, iter_icd10cm_descriptions

    def row(order, code, header, short, long):
        return f"{order:05d} {code:<7} {header} {short:<60} {long}\n"

    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "icd10cm-order-2027.txt")
        _write(
            path,
            row(1, "A00", 0, "Cholera", "Cholera")
            + row(2, "A000", 1, "Cholera due to Vibrio cholerae 01, biovar cholerae",
                  "Cholera due to Vibrio cholerae 01, biovar cholerae")
            + row(3, "S52011A", 1, "Torus fx upper end of right ulna, init",
                  "Torus fracture of upper end of right ulna, initial encounter for closed fracture"),
        )
        assert list(iter_icd10cm_descriptions(path)) == [
            "Cholera",
            "Cholera due to Vibrio cholerae 01, biovar cholerae",
            "Torus fracture of upper end of right ulna, initial encounter for closed fracture",
        ]
        assert detect_icd10cm_release(path) == "2027"


def test_icd10cm_source_must_be_a_recognised_non_empty_file():
    from main import iter_icd10cm_descriptions, load_icd10cm_words

    with tempfile.TemporaryDirectory() as tmp:
        other = os.path.join(tmp, "icd10cm.csv")
        _write(other, "A00,Cholera\n")
        try:
            list(iter_icd10cm_descriptions(other))
        except ValueError:
            pass
        else:
            raise AssertionError("an unrecognised file type must be an error")
        empty = os.path.join(tmp, "icd10cm-order-2027.txt")
        _write(empty, "not an order file\n")
        try:
            load_icd10cm_words(empty)
        except ValueError:
            pass
        else:
            raise AssertionError("a file with no descriptions must be an error")


def test_provenance_records_restriction_levels_and_icd_source():
    from main import provenance_comment

    lines = provenance_comment(
        entry_count=3,
        included_sab={"RXNORM"},
        generated_utc="2026-12-21T00:00:00Z",
        restriction_levels={"RXNORM": "0", "ICD10CM": "4"},
        icd10cm_source="/data/icd10cm-tabular_-2027.xml",
    )
    text = "\n".join(lines)
    assert "# UMLS source restriction levels (SRL, from MRSAB.RRF): RXNORM=0" in text, text
    assert "ICD10CM=4" not in text, text
    assert "# ICD-10-CM: CDC/NCHS FY2027 release (icd10cm-tabular_-2027.xml)" in text, text
    assert "not via UMLS" in text, text
    assert all(line.startswith("#") for line in lines), lines


def test_icd10cm_source_and_restriction_flags_parse():
    from main import _parse_args

    assert _parse_args([]).icd10cm_source is None
    assert _parse_args([]).allow_restricted_sources is False
    args = _parse_args(["--icd10cm-source", "x.xml", "--allow-restricted-sources"])
    assert args.icd10cm_source == "x.xml"
    assert args.allow_restricted_sources is True


def test_add_lowercase_headwords_twin_source_is_deterministic():
    # Second instance of the same bug class, found while auditing for it.
    # Two capitalised variants of one lower group (HBS + HbS, reachable via
    # --keep-case-variants) both map to the SAME twin key "hbs". The old code
    # did `added_flags[twin] = word` while iterating a set, so the twin inherited
    # the flags of whichever variant happened to be iterated last - seed
    # dependent. The fewest-capitals variant must win, matching
    # collapse_case_variants' casing convention.
    import subprocess
    import sys

    here = os.path.dirname(os.path.abspath(__file__))
    script = (
        "import sys, json; sys.path.insert(0, %r)\n"
        "import main\n"
        "_, flags = main.add_lowercase_headwords({'HBS', 'HbS'})\n"
        "print(json.dumps(sorted(flags.items())))\n" % here
    )
    seen = set()
    for seed in range(8):
        proc = subprocess.run(
            [sys.executable, "-c", script], capture_output=True, check=True,
            env=dict(os.environ, PYTHONHASHSEED=str(seed)), cwd=here,
        )
        seen.add(proc.stdout)
    assert len(seen) == 1, (
        f"add_lowercase_headwords twin attribution is seed-dependent: "
        f"{len(seen)} distinct results over 8 seeds: {sorted(seen)}"
    )
    # Compare without the line ending, which is \r\n on Windows.
    assert {out.strip() for out in seen} == {b'[["hbs", "HbS"]]'}, seen
