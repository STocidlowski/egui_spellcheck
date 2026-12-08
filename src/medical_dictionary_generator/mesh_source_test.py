"""Unit tests for mesh_source.py.

pytest is not a dependency of this project, so these are plain functions with
bare ``assert`` statements, matching ``main_test.py``. Run them with::

    python3 -c "import mesh_source_test as t; t.run_all()"

or just ``python3 mesh_source_test.py``.

The tests use a small hand-written MeSH N-Triples fixture (``MESH_FIXTURE``)
rather than the 120 MB release, so they run in milliseconds. Every assertion
names the number it expects, so a test can be wrong in the useful direction -
a test that only asserts "no exception" would pass even if the parser returned
nothing at all.
"""

import json
import os
import tempfile

import mesh_source
from mesh_source import (
    DEFAULT_EXCLUDED_LEXICAL_TAGS,
    DEFAULT_EXCLUDED_TREE_BRANCHES,
    MESH_SOURCE_URL,
    DEFAULT_KINDS,
    MESH_YEAR,
    NLM_ATTRIBUTION,
    FilterStats,
    MeshTerm,
    analyze,
    classify_new_token,
    extract_terms,
    extract_words,
    is_multi_word,
    iter_terms,
    load_dictionary_words,
    reject_label,
    reject_token,
    scan_mesh,
    scan_structure,
    scan_term_owners,
)

# ---------------------------------------------------------------------------
# Fixture
# ---------------------------------------------------------------------------

M = "http://id.nlm.nih.gov/mesh/2026/"
V = "http://id.nlm.nih.gov/mesh/vocab#"
RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"

#: A miniature MeSH release exercising every structural feature the parser uses:
#: a curated TopicalDescriptor with a preferred + alternative term, a
#: descriptor/qualifier pair (which must NOT be treated as a descriptor), a
#: Supplementary Concept Record, a geographical descriptor, a publication type,
#: an abbreviation term, a chemical-nomenclature label, and a non-ASCII label.
MESH_FIXTURE = f"""\
<{M}D000133> <{RDF}> <{V}TopicalDescriptor> .
<{M}D000133> <{V}preferredConcept> <{M}M0000133> .
<{M}D000133> <{V}concept> <{M}M0000133> .
<{M}D000133Q000008> <{V}hasDescriptor> <{M}D000133> .
<{M}D000133Q000008> <{RDF}> <{V}AllowedDescriptorQualifierPair> .
<{M}D000133Q000008> <http://www.w3.org/2000/01/rdf-schema#label> "Aspirin/administration & dosage"@en .
<{M}D000001> <{RDF}> <{V}TopicalDescriptor> .
<{M}D000001> <{V}preferredConcept> <{M}M0000001> .
<{M}D001665> <{RDF}> <{V}TopicalDescriptor> .
<{M}D001665> <{V}preferredConcept> <{M}M0002501> .
<{M}D000013> <{RDF}> <{V}GeographicalDescriptor> .
<{M}D000013> <{V}preferredConcept> <{M}M0000013> .
<{M}D000023> <{RDF}> <{V}PublicationType> .
<{M}D000023> <{V}preferredConcept> <{M}M0000023> .
<{M}C000657> <{RDF}> <{V}SCR_Chemical> .
<{M}C000657> <{V}preferredConcept> <{M}M0040737> .
<{M}D000009> <{RDF}> <{V}TopicalDescriptor> .
<{M}D000009> <{V}preferredConcept> <{M}M0000009> .
<{M}D000009> <{V}concept> <{M}M0000009> .
<{M}D000009> <{V}concept> <{M}M0000011> .
<{M}D000009> <{V}treeNumber> <{M}C01.523.050> .
<{M}D000500> <{RDF}> <{V}TopicalDescriptor> .
<{M}D000500> <{V}preferredConcept> <{M}M0000500> .
<{M}D000500> <{V}treeNumber> <{M}B06.500.133> .
<{M}D000501> <{RDF}> <{V}TopicalDescriptor> .
<{M}D000501> <{V}preferredConcept> <{M}M0000501> .
<{M}D000501> <{V}treeNumber> <{M}Z01.100> .
<{M}D000501> <{V}treeNumber> <{M}C03.752> .
<{M}M0000011> <{RDF}> <{V}Concept> .
<{M}M0000011> <{V}preferredTerm> <{M}T000011> .
<{M}M0000011> <{V}term> <{M}T000011> .
<{M}M0000133> <{RDF}> <{V}Concept> .
<{M}M0000133> <{V}preferredTerm> <{M}T000001> .
<{M}M0000133> <{V}term> <{M}T000001> .
<{M}M0000133> <{V}term> <{M}T000002> .
<{M}M0000001> <{RDF}> <{V}Concept> .
<{M}M0000001> <{V}preferredTerm> <{M}T000003> .
<{M}M0000001> <{V}term> <{M}T000003> .
<{M}M0002501> <{RDF}> <{V}Concept> .
<{M}M0002501> <{V}preferredTerm> <{M}T000004> .
<{M}M0002501> <{V}term> <{M}T000004> .
<{M}M0002501> <{V}term> <{M}T000005> .
<{M}M0000013> <{RDF}> <{V}Concept> .
<{M}M0000013> <{V}preferredTerm> <{M}T000006> .
<{M}M0000013> <{V}term> <{M}T000006> .
<{M}M0000023> <{RDF}> <{V}Concept> .
<{M}M0000023> <{V}preferredTerm> <{M}T000007> .
<{M}M0000023> <{V}term> <{M}T000007> .
<{M}M0040737> <{RDF}> <{V}Concept> .
<{M}M0040737> <{V}preferredTerm> <{M}T000008> .
<{M}M0040737> <{V}term> <{M}T000008> .
<{M}M0000009> <{RDF}> <{V}Concept> .
<{M}M0000009> <{V}preferredTerm> <{M}T000009> .
<{M}M0000009> <{V}term> <{M}T000009> .
<{M}M0000009> <{V}term> <{M}T000010> .
<{M}M0000500> <{RDF}> <{V}Concept> .
<{M}M0000500> <{V}preferredTerm> <{M}T000012> .
<{M}M0000500> <{V}term> <{M}T000012> .
<{M}M0000501> <{RDF}> <{V}Concept> .
<{M}M0000501> <{V}preferredTerm> <{M}T000013> .
<{M}M0000501> <{V}term> <{M}T000013> .
<{M}T000001> <{RDF}> <{V}Term> .
<{M}T000001> <{V}prefLabel> "Calcimycin"@en .
<{M}T000001> <{V}lexicalTag> "NON"@en .
<{M}T000001> <{V}identifier> "T000001" .
<{M}T000001> <{V}thesaurusID> "NLM (1975)"@en .
<{M}T000002> <{RDF}> <{V}Term> .
<{M}T000002> <{V}prefLabel> "Chronic Calcimycin Toxicity"@en .
<{M}T000002> <{V}altLabel> "A 23187"@en .
<{M}T000002> <{V}lexicalTag> "NON"@en .
<{M}T000002> <{V}identifier> "T000002" .
<{M}T000003> <{RDF}> <{V}Term> .
<{M}T000003> <{V}prefLabel> "Calcium"@en .
<{M}T000003> <{V}lexicalTag> "NON"@en .
<{M}T000003> <{V}identifier> "T000003" .
<{M}T000004> <{RDF}> <{V}Term> .
<{M}T000004> <{V}prefLabel> "Aspirin"@en .
<{M}T000004> <{V}lexicalTag> "NON"@en .
<{M}T000004> <{V}identifier> "T000004" .
<{M}T000005> <{RDF}> <{V}Term> .
<{M}T000005> <{V}prefLabel> "2-(acetyloxy)benzoic acid"@en .
<{M}T000005> <{V}lexicalTag> "NON"@en .
<{M}T000005> <{V}identifier> "T000005" .
<{M}T000006> <{RDF}> <{V}Term> .
<{M}T000006> <{V}prefLabel> "France"@en .
<{M}T000006> <{V}lexicalTag> "NAM"@en .
<{M}T000006> <{V}identifier> "T000006" .
<{M}T000007> <{RDF}> <{V}Term> .
<{M}T000007> <{V}prefLabel> "Randomized Controlled Trial"@en .
<{M}T000007> <{V}lexicalTag> "NON"@en .
<{M}T000007> <{V}identifier> "T000007" .
<{M}T000008> <{RDF}> <{V}Term> .
<{M}T000008> <{V}prefLabel> "cyanine dye 1"@en .
<{M}T000008> <{V}lexicalTag> "NON"@en .
<{M}T000008> <{V}identifier> "T000008" .
<{M}T000009> <{RDF}> <{V}Term> .
<{M}T000009> <{V}prefLabel> "ASA"@en .
<{M}T000009> <{V}lexicalTag> "ABB"@en .
<{M}T000009> <{V}identifier> "T000009" .
<{M}T000010> <{RDF}> <{V}Term> .
<{M}T000010> <{V}prefLabel> "Cura\u00e7ao"@en .
<{M}T000010> <{V}lexicalTag> "NON"@en .
<{M}T000010> <{V}identifier> "T000010" .
<{M}T000011> <{RDF}> <{V}Term> .
<{M}T000011> <{V}prefLabel> "Sickle Cell Disease"@en .
<{M}T000011> <{V}lexicalTag> "NON"@en .
<{M}T000011> <{V}identifier> "T000011" .
<{M}T000012> <{RDF}> <{V}Term> .
<{M}T000012> <{V}prefLabel> "Schefflera"@en .
<{M}T000012> <{V}lexicalTag> "NON"@en .
<{M}T000012> <{V}identifier> "T000012" .
<{M}T000013> <{RDF}> <{V}Term> .
<{M}T000013> <{V}prefLabel> "Onchocerciasis"@en .
<{M}T000013> <{V}lexicalTag> "NON"@en .
<{M}T000013> <{V}identifier> "T000013" .
"""


def fixture_path() -> str:
    """Write the fixture to a temp file and return its path (caller cleans up)."""
    handle = tempfile.NamedTemporaryFile(
        "w", suffix=".nt", encoding="utf-8", delete=False
    )
    handle.write(MESH_FIXTURE)
    handle.close()
    return handle.name


def fixture_terms() -> list[MeshTerm]:
    path = fixture_path()
    try:
        return list(iter_terms(path))
    finally:
        os.unlink(path)


def term_by_label(label: str) -> MeshTerm:
    for term in fixture_terms():
        if term.label == label:
            return term
    raise AssertionError(f"label {label!r} not in fixture")


# ---------------------------------------------------------------------------
# Tokenisation parity with main.py
# ---------------------------------------------------------------------------


def test_extract_words_matches_main_on_mesh_like_strings():
    """mesh_source.extract_words must be behaviourally identical to
    main.extract_words, otherwise the MeSH word list is not comparable with the
    UMLS one. Uses strings that look like real MeSH labels."""
    from main import extract_words as main_extract_words

    samples = [
        "(131)I-Macroaggregated Albumin 5mg, well-being",
        "A-T-G-G",
        "Val-Leu-Asn-Tyr-Tyr-Val-Trp",
        "glutamyl-leucyl-aspartyl-leucyl-alanyl-valyl-glutamyl-phenylalanine",
        "Type 2 Diabetes Mellitus",
        "Crohn's Disease",
        "T-Cell Leukemia/Lymphavirus",
        "HLA-A1 antigen",
        "N-[(2,6-dimethylphenyl)carbamoyoyl]sarcosine",
        "Aspirin/administration & dosage",
        "Well-Being",
        "AIDS-Related Complex",
        "P-53",
        "beta-Endorphins",
        "calcium 45 Ca",
        "Zika virus",
        "Brodmann's Areas 3, 1, and 2",
        "X-linked Agammaglobulinemia",
        "1,4-alpha-Glucan Branching Enzyme",
        "",
        "   ",
        "!!!",
    ]
    for text in samples:
        assert list(extract_words(text)) == list(main_extract_words(text)), text


def test_extract_words_drops_numbers_and_keeps_hyphenated_words():
    assert list(extract_words("Type 2 Diabetes Mellitus")) == [
        "Type",
        "Diabetes",
        "Mellitus",
    ]
    assert list(extract_words("well-being")) == ["well-being"]
    # Amino-acid sequence notation is not a word.
    assert list(extract_words("A-T-G-G")) == []


# ---------------------------------------------------------------------------
# N-Triples parsing
# ---------------------------------------------------------------------------


def test_split_triple_parses_subject_predicate_object():
    line = '<http://ex/a> <http://ex/p> "hello"@en .\n'
    assert mesh_source._split_triple(line) == (
        "http://ex/a",
        "http://ex/p",
        '"hello"@en',
    )
    # Blank lines and comment lines are not triples.
    assert mesh_source._split_triple("\n") is None
    assert mesh_source._split_triple("# a comment\n") is None


def test_literal_and_uri_helpers():
    assert mesh_source._literal_value('"Calcimycin"@en .') == "Calcimycin"
    assert (
        mesh_source._literal_value('"1955-01-01"^^<http://x/date> .') == "1955-01-01"
    )
    assert mesh_source._uri_local(f"<{V}Term> .") == "Term"
    assert mesh_source._uri_local(f"<{M}T000001> .") == f"{M}T000001"


def test_scan_structure_finds_kinds_and_preferred_concepts():
    path = fixture_path()
    try:
        kinds, concept_of, _ = scan_structure(path)
    finally:
        os.unlink(path)
    assert kinds["D000133"] == "TopicalDescriptor"
    assert kinds["D000013"] == "GeographicalDescriptor"
    assert kinds["D000023"] == "PublicationType"
    assert kinds["C000657"] == "SCR_Chemical"
    # scan_structure returns the concept list preferred-first.
    assert concept_of["D000133"] == ["M0000133"], concept_of["D000133"]
    # Exactly the 9 descriptors in the fixture - and crucially NOT the
    # D000133Q000008 descriptor/qualifier pair, whose label is indexing syntax.
    assert len(kinds) == 9, kinds
    assert "D000133Q000008" not in kinds
    assert "D000133Q000008" not in concept_of


def test_scan_term_owners_maps_terms_to_descriptors():
    path = fixture_path()
    try:
        _, concept_of, _ = scan_structure(path)
        owners = scan_term_owners(path, concept_of)
    finally:
        os.unlink(path)
    # T000001 is M0000133's preferredTerm, and M0000133 is D000133's preferred
    # concept, so the term belongs to D000133 and is concept-preferred.
    assert owners["T000001"] == ("D000133", "M0000133", True)
    # T000002 is a plain term of the same concept.
    assert owners["T000002"] == ("D000133", "M0000133", False)
    # T000008 belongs to a Supplementary Concept Record.
    assert owners["T000008"] == ("C000657", "M0040737", True)
    # 12 terms in the fixture, all owned.
    assert len(owners) == 13, owners


def test_terms_of_a_non_preferred_concept_are_still_attributed():
    """Regression: reading only ``mesh:preferredConcept`` orphaned every term of
    a descriptor's *other* concepts. In MeSH 2026 that misattributed 203,478
    term labels as unknown-kind and silently dropped them, so this must be
    pinned. D000009 has preferred concept M0000009 and an extra concept
    M0000011 whose term T000011 must still resolve to D000009."""
    path = fixture_path()
    try:
        kinds, concepts, trees = scan_structure(path)
        owners = scan_term_owners(path, concepts)
    finally:
        os.unlink(path)
    assert concepts["D000009"] == ["M0000009", "M0000011"], concepts["D000009"]
    assert trees.get("D000009") == ["C01.523.050"], trees.get("D000009")
    assert owners["T000011"] == ("D000009", "M0000011", True), owners.get("T000011")
    term = term_by_label("Sickle Cell Disease")
    assert term.descriptor_id == "D000009"
    assert term.kind == "TopicalDescriptor"
    # And it survives the default filters, i.e. it is not silently dropped.
    assert "Sickle Cell Disease" in {t.label for t in extract_terms(fixture_terms())}


def test_iter_terms_yields_pref_and_alt_labels_with_metadata():
    terms = fixture_terms()
    labels = [t.label for t in terms]
    assert len(terms) == 14, labels  # 13 prefLabels + 1 altLabel
    assert "A 23187" in labels  # the altLabel

    calcimycin = term_by_label("Calcimycin")
    assert calcimycin.identifier == "T000001"
    assert calcimycin.is_preferred is True
    assert calcimycin.lexical_tag == "NON"
    assert calcimycin.descriptor_id == "D000133"
    assert calcimycin.concept_id == "M0000133"
    assert calcimycin.kind == "TopicalDescriptor"
    assert calcimycin.is_concept_preferred is True
    assert calcimycin.thesaurus_ids == ("NLM (1975)",)
    assert calcimycin.is_scr is False

    dye = term_by_label("cyanine dye 1")
    assert dye.kind == "SCR_Chemical"
    assert dye.is_scr is True

    france = term_by_label("France")
    assert france.kind == "GeographicalDescriptor"
    assert france.lexical_tag == "NAM"

    alt = term_by_label("A 23187")
    assert alt.is_preferred is False
    assert alt.descriptor_id == "D000133"


def test_iter_terms_limit_stops_early():
    path = fixture_path()
    try:
        assert len(list(iter_terms(path, limit=3))) == 3
        assert len(list(iter_terms(path, limit=0))) == 0
        assert len(list(iter_terms(path))) == 14
    finally:
        os.unlink(path)


def test_iter_terms_reuses_structure_without_rescanning():
    """Passing a precomputed structure must give identical results - and must
    not depend on the file still being open for the structural passes."""
    path = fixture_path()
    try:
        structure = scan_mesh(path)
        fresh = list(iter_terms(path))
        reused = list(iter_terms(path, structure=structure))
    finally:
        os.unlink(path)
    assert [t.label for t in fresh] == [t.label for t in reused]
    assert len(reused) == 14


# ---------------------------------------------------------------------------
# Record-level filters
# ---------------------------------------------------------------------------


def test_default_filters_drop_scr_chemical_and_geographic_and_publication():
    terms = fixture_terms()
    kept = [t.label for t in extract_terms(terms)]
    # Kept: Calcimycin, Chronic Calcimycin Toxicity, A 23187, Calcium, Aspirin, ASA? (ABB -> no)
    assert "Calcimycin" in kept
    assert "Calcium" in kept
    assert "Aspirin" in kept
    # Dropped by kind:
    assert "cyanine dye 1" not in kept          # SCR_Chemical
    assert "France" not in kept                 # GeographicalDescriptor
    assert "Randomized Controlled Trial" not in kept  # PublicationType
    # Dropped by lexicalTag:
    assert "ASA" not in kept                    # ABB
    # Dropped by chemical-nomenclature pattern:
    assert "2-(acetyloxy)benzoic acid" not in kept
    assert len(kept) == 7, kept  # "Cura\u00e7ao" is dropped as non-ASCII
    # Dropped by MeSH tree branch (B = Organisms):
    assert "Schefflera" not in kept


def test_reject_label_reasons_are_specific():
    assert reject_label(term_by_label("cyanine dye 1")).reason == "kind:SCR_Chemical"
    # kind is checked before lexicalTag, so a geographic name reports its kind.
    assert reject_label(term_by_label("France")).reason == "kind:GeographicalDescriptor"
    assert reject_label(term_by_label("ASA")).reason == "lexical_tag:ABB"
    assert (
        reject_label(term_by_label("Randomized Controlled Trial")).reason
        == "kind:PublicationType"
    )
    assert (
        reject_label(term_by_label("2-(acetyloxy)benzoic acid")).reason
        == "pattern:chemical_nomenclature"
    )
    # An acceptable term is not rejected at all.
    assert reject_label(term_by_label("Calcimycin")) is None


def test_reject_label_kinds_argument_overrides_default():
    """``kinds=set()`` disables *only* the kind filter - the lexical-tag and
    pattern filters still apply. Asserting that separation is the point: a
    caller loosening one axis must not silently loosen the others."""
    terms = fixture_terms()
    kept = {t.label for t in extract_terms(terms, kinds=set())}
    assert "cyanine dye 1" in kept                 # SCR_Chemical kind now allowed
    assert "Randomized Controlled Trial" in kept   # PublicationType kind allowed
    assert "France" not in kept                    # still dropped: lexicalTag NAM
    assert "ASA" not in kept                       # still dropped: lexicalTag ABB
    # Pattern filters still apply even with no kind restriction.
    assert "2-(acetyloxy)benzoic acid" not in kept
    assert "Cura\u00e7ao" not in kept
    # A single explicit kind keeps only that kind's terms.
    assert {t.label for t in extract_terms(terms, kinds={"GeographicalDescriptor"})} == set()
    assert {t.label for t in extract_terms(
        terms, kinds={"GeographicalDescriptor"}, excluded_lexical_tags=set()
    )} == {"France"}
    assert {t.label for t in extract_terms(terms, kinds={"SCR_Chemical"})} == {
        "cyanine dye 1"
    }


def test_tree_numbers_are_parsed_and_exposed():
    """``mesh:treeNumber`` must reach ``MeshTerm.tree_numbers``, and the derived
    ``tree_branches`` must be the distinct first letters. A term with no tree
    number (most SCRs) must yield an empty set, not a spurious match."""
    terms = fixture_terms()
    assert term_by_label("Sickle Cell Disease").tree_numbers == ("C01.523.050",)
    assert term_by_label("Sickle Cell Disease").tree_branches == frozenset({"C"})
    assert term_by_label("Schefflera").tree_branches == frozenset({"B"})
    # Dual-filed under a geographic and a clinical branch.
    assert term_by_label("Onchocerciasis").tree_branches == frozenset({"C", "Z"})
    # No tree number at all -> empty, and must never match an excluded branch.
    assert term_by_label("cyanine dye 1").tree_numbers == ()
    assert term_by_label("cyanine dye 1").tree_branches == frozenset()


def test_default_tree_branches_drop_organisms_and_geography():
    """The default filter must drop the ``B`` (Organisms) branch - Latin genus
    names and binomial epithets are the largest junk source after the SCR
    classes - while *keeping* a term that is also filed under a clinical branch.
    Asserting both directions is the point: a filter that dropped every term
    touching an excluded branch would silently delete real disease names."""
    assert DEFAULT_EXCLUDED_TREE_BRANCHES == frozenset({"B", "Z"})
    kept = {t.label for t in extract_terms(fixture_terms())}
    assert "Schefflera" not in kept            # branch B only -> dropped
    assert "Onchocerciasis" in kept            # Z + C -> kept, C is clinical
    assert "Calcimycin" in kept                # C01... -> kept
    assert reject_label(term_by_label("Schefflera")).reason == "tree:B"
    assert reject_label(term_by_label("Onchocerciasis")) is None
    # Disabling the branch filter brings the organism term back without
    # disturbing the kind / lexical-tag / pattern filters.
    loosened = {
        t.label for t in extract_terms(fixture_terms(), excluded_tree_branches=set())
    }
    assert "Schefflera" in loosened
    assert "France" not in loosened            # still dropped: lexicalTag NAM
    # An explicitly different branch set is honoured.
    only_z = {
        t.label for t in extract_terms(fixture_terms(), excluded_tree_branches={"Z"})
    }
    assert "Schefflera" in only_z and "Onchocerciasis" in only_z


def test_reject_label_lexical_tags_argument_overrides_default():
    """``excluded_lexical_tags=set()`` disables *only* the tag filter."""
    terms = fixture_terms()
    kept = {t.label for t in extract_terms(terms, excluded_lexical_tags=set())}
    assert "ASA" in kept                       # ABB tag now allowed
    assert "France" not in kept                # still dropped: GeographicalDescriptor kind
    assert "Randomized Controlled Trial" not in kept  # still dropped: PublicationType kind
    # Disabling both axes keeps everything the pattern filters allow.
    both_off = {t.label for t in extract_terms(
        terms, kinds=set(), excluded_lexical_tags=set()
    )}
    assert {"France", "ASA", "cyanine dye 1", "Randomized Controlled Trial"} <= both_off
    assert "2-(acetyloxy)benzoic acid" not in both_off
    # Excluding NON drops every ordinary term; only the abbreviation survives.
    assert {t.label for t in extract_terms(terms, excluded_lexical_tags={"NON"})} == {"ASA"}


def test_reject_label_publication_title_and_length_and_non_ascii():
    def term(label, kind="TopicalDescriptor", tag="NON"):
        return MeshTerm(
            identifier="T9", label=label, is_preferred=True, lexical_tag=tag,
            concept_id="M9", descriptor_id="D9", kind=kind,
        )

    assert reject_label(term("Xyz Conference")).reason == "pattern:publication_title"
    assert reject_label(term("Journal of Experimental Medicine")).reason == (
        "pattern:publication_title"
    )
    assert reject_label(term("A" * 81)).reason == "label_too_long"
    assert reject_label(term("A" * 80)) is None
    assert reject_label(term("Curaçao")).reason == "pattern:non_ascii"
    assert reject_label(term("   ")).reason == "empty"


def test_reject_token_initialism_and_length():
    assert reject_token("HLA").reason == "initialism"
    assert reject_token("HIV").reason == "initialism"
    # Lower-case short words are fine - they are real vocabulary.
    assert reject_token("gland") is None
    assert reject_token("rna") is None
    # Mixed-case short tokens are kept (they may be genuine, e.g. "Taq").
    assert reject_token("Taq") is None
    assert reject_token("a" * 46).reason == "token_too_long"
    assert reject_token("a" * 45) is None
    # WORD_RE violations cannot normally reach here via extract_words, but the
    # guard must still fire if called directly.
    assert reject_token("not a word").reason == "token_not_a_word"


def test_is_multi_word():
    assert is_multi_word(term_by_label("Chronic Calcimycin Toxicity")) is True
    assert is_multi_word(term_by_label("Calcimycin")) is False
    # Digits are stripped by extract_words, so "Type 2 Diabetes" is 3 words.
    assert is_multi_word(
        MeshTerm("T", "Type 2 Diabetes", True, "NON", "M", "D", "TopicalDescriptor")
    ) is True
    # A hyphenated single token is still ONE word (Hunspell BREAK splits it).
    assert is_multi_word(
        MeshTerm("T", "T-cell", True, "NON", "M", "D", "TopicalDescriptor")
    ) is False


# ---------------------------------------------------------------------------
# Dictionary loading
# ---------------------------------------------------------------------------


def test_load_dictionary_words_strips_count_flags_and_morphology():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "x.dic")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("4\naspirin/S\nCrohn/M\nTourette/SM\nalbumin morphdata\n")
        words = load_dictionary_words(path)
    assert words == {"aspirin", "crohn", "tourette", "albumin"}, words
    # A missing file is a no-op, not a crash.
    assert load_dictionary_words(os.path.join(tmp, "missing.dic")) == set()


def test_load_dictionary_words_is_case_insensitive():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "x.dic")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("2\nAlbumin\nALBUMIN\n")
        assert load_dictionary_words(path) == {"albumin"}


# ---------------------------------------------------------------------------
# Coverage analysis (the (a)/(b)/(c)/(d) buckets)
# ---------------------------------------------------------------------------


def _write_dic(path: str, words: list[str]) -> None:
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(f"{len(words)}\n")
        for word in words:
            fh.write(word + "\n")


def test_analyze_buckets_are_correct_on_the_fixture():
    """The (a)/(b)/(c)/(d) split must actually discriminate: a token present in
    the reference dictionaries lands in (a), an absent one in (b), a phrase in
    (c), and filtered junk in (d). Asserting the exact membership, not just
    counts, is what makes this test able to fail."""
    path = fixture_path()
    with tempfile.TemporaryDirectory() as tmp:
        medical = os.path.join(tmp, "medical.dic")
        en_us = os.path.join(tmp, "en_US.dic")
        # "Calcium" is already shipped -> bucket (a). Everything else is new.
        _write_dic(medical, ["Calcium"])
        _write_dic(en_us, ["aspirin"])
        try:
            result = analyze(path, medical, en_us, sample_size=100)
        finally:
            os.unlink(path)
    a = set(result["a_already_covered"]["samples"])
    b = set(result["b_new_single_word_tokens"]["all"])
    c = set(result["c_new_multi_word_phrases"]["samples"])
    assert a == {"calcium", "aspirin"}, a   # one per reference dictionary
    assert b == {
        "Calcimycin", "Chronic", "Toxicity", "Sickle", "Cell", "Disease",
        "Onchocerciasis",
    }, b
    assert "Schefflera" not in b     # MeSH tree branch B (Organisms) filtered
    assert c == {"Chronic Calcimycin Toxicity", "Sickle Cell Disease"}, c
    assert result["c_new_multi_word_phrases"]["fully_token_covered"] == 0
    assert "cyanine dye 1" not in c   # SCR_Chemical was filtered out first
    assert "France" not in b and "France" not in c
    assert "ASA" not in b             # ABB lexical tag filtered
    assert "2-(acetyloxy)benzoic acid" not in " ".join(b)
    # Provenance tiers must partition bucket (b) exactly: Calcimycin and
    # Onchocerciasis are whole MeSH labels; Chronic/Toxicity/Sickle/Cell/Disease
    # are only ever fragments of the two phrases.
    assert b and set(b) >= {"Calcimycin", "Onchocerciasis"}
    assert result["b_new_single_word_tokens"]["tier_whole_label_count"] == 2
    assert result["b_new_single_word_tokens"]["tier_fragment_only_count"] == 5
    assert (
        result["b_new_single_word_tokens"]["tier_whole_label_count"]
        + result["b_new_single_word_tokens"]["tier_fragment_only_count"]
        == result["b_new_single_word_tokens"]["count"]
    )
    assert result["totals"]["term_labels"] == 14
    assert result["totals"]["rejected_labels"] == 7, result["d_rejected"]["labels"]
    assert result["totals"]["kept_labels"] == 7
    assert result["reference"]["union"] == 2


def test_analyze_reports_reference_sizes():
    path = fixture_path()
    with tempfile.TemporaryDirectory() as tmp:
        medical = os.path.join(tmp, "medical.dic")
        en_us = os.path.join(tmp, "en_US.dic")
        _write_dic(medical, ["a", "b", "c"])
        _write_dic(en_us, ["c", "d"])
        try:
            result = analyze(path, medical, en_us)
        finally:
            os.unlink(path)
    ref = result["reference"]
    assert ref["medical_words"] == 3
    assert ref["en_us_words"] == 2
    assert ref["union"] == 4, "union must de-duplicate the shared 'c'"


# ---------------------------------------------------------------------------
# Risk classification
# ---------------------------------------------------------------------------


def _mk(label, kind="TopicalDescriptor", tag="NON"):
    return MeshTerm("T1", label, True, tag, "M1", "D1", kind)


def test_classify_new_token_buckets():
    assert classify_new_token("Parkinson", _mk("Parkinson", tag="EPO")) == (
        "eponym_proper_noun"
    )
    assert classify_new_token("Ocrevus", _mk("Ocrevus", tag="TRD")) == "brand_name"
    assert classify_new_token(
        "Schistosomiasis", _mk("Schistosomiasis", kind="SCR_Disease")
    ) == "supplementary_concept_record"
    assert classify_new_token(
        "Mercury", _mk("Mercury", kind="GeographicalDescriptor")
    ) == "geographic_proper_noun"
    assert classify_new_token("Npm1", _mk("Npm1")) == "gene_or_protein_symbol"
    assert classify_new_token("Staphylococcus", _mk("Staphylococcus")) == (
        "taxon_or_organism_name"
    )
    assert classify_new_token("glands", _mk("glands")) == "lowercase_common_noun"
    assert classify_new_token("gill", _mk("gill")) == "very_short_word"
    assert classify_new_token("Kaposi", _mk("Kaposi")) == "capitalised_proper_noun"


def test_default_filter_sets_are_what_the_report_claims():
    """The report's headline numbers depend on these sets; pin them."""
    assert DEFAULT_KINDS == frozenset(
        {"TopicalDescriptor", "SCR_Disease", "SCR_Population", "SCR_Protocol",
         "SCR_Anatomy"}
    )
    assert "SCR_Chemical" not in DEFAULT_KINDS
    assert "SCR_Organism" not in DEFAULT_KINDS
    assert DEFAULT_EXCLUDED_LEXICAL_TAGS == frozenset(
        {"ABB", "ACR", "LAB", "TRD", "NAM", "HIST"}
    )
    # Eponyms are deliberately KEPT - they are the medical proper nouns a
    # dictation spellchecker is most likely to be asked about.
    assert "EPO" not in DEFAULT_EXCLUDED_LEXICAL_TAGS


def test_rdf_namespace_is_the_real_one():
    """The RDF type predicate must be the literal N-Triples namespace.

    The namespace is the date 1999/02/22 written with SLASHES. A hand-typed
    dash version ("1999-02-22") is a plausible-looking string that matches
    nothing, and because the fixture derives its predicate from this same
    constant, a wrong constant makes the parser silently return zero
    descriptors while every fixture test still passes. Pin it to a literal.
    """
    assert mesh_source.RDF_TYPE == (
        "http://www.w3.org/1999" + "/" + "02" + "/" + "22-rdf-syntax-ns#type"
    )
    assert mesh_source.MESH_VOCAB == "http://id.nlm.nih.gov/mesh/vocab#"
    assert mesh_source.MESH_NS == "http://id.nlm.nih.gov/mesh/2026/"
    # The fixture must actually exercise the real predicate, otherwise the
    # structural tests above prove nothing.
    assert mesh_source.RDF_TYPE + ">" in MESH_FIXTURE


def test_provenance_constants():
    assert MESH_YEAR == 2026
    assert MESH_SOURCE_URL.endswith("2026/mesh2026.nt.gz")
    assert NLM_ATTRIBUTION == "Courtesy of the U.S. National Library of Medicine"


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_cli_parse_args_defaults_and_subcommands():
    args = mesh_source._parse_args(["analyze"])
    assert args.command == "analyze"
    assert args.samples == 40
    assert args.mesh_file.endswith("mesh2026.nt.gz")
    terms = mesh_source._parse_args(["terms", "--limit", "5"])
    assert terms.limit == 5
    words = mesh_source._parse_args(["words", "--multi-word"])
    assert words.multi_word is True


def test_cli_kinds_and_tags_parsing():
    assert mesh_source._parse_kinds(None) is None
    assert mesh_source._parse_kinds("all") == set()
    assert mesh_source._parse_kinds("TopicalDescriptor, SCR_Disease") == {
        "TopicalDescriptor",
        "SCR_Disease",
    }
    assert mesh_source._parse_tags("none") == set()
    assert mesh_source._parse_tags("abb,acr") == {"ABB", "ACR"}


def test_cli_terms_emits_json_lines():
    import io
    import contextlib

    path = fixture_path()
    buffer = io.StringIO()
    try:
        with contextlib.redirect_stdout(buffer):
            code = mesh_source.main(["terms", "--mesh-file", path, "--limit", "3"])
    finally:
        os.unlink(path)
    assert code == 0
    lines = [line for line in buffer.getvalue().splitlines() if line]
    assert len(lines) == 3
    record = json.loads(lines[0])
    assert set(record) >= {"identifier", "label", "lexical_tag", "kind"}


def test_cli_terms_missing_file_returns_error_code():
    assert mesh_source.main(["terms", "--mesh-file", "/nonexistent/mesh.nt"]) == 2


def test_filter_ablation_rows_are_independent():
    """Each ablation row counts what *that* filter removes on its own, so the
    rows are comparable. Two disjoint filters must each report their own full
    count rather than a cascade."""
    path = fixture_path()
    try:
        rows = {r["filter"]: r["removed"] for r in
                mesh_source.filter_ablation(path, sample_size=5)}
    finally:
        os.unlink(path)
    assert rows["kind=SCR_Chemical"] == 1          # cyanine dye 1
    assert rows["kind=GeographicalDescriptor"] == 1  # France
    assert rows["kind=PublicationType"] == 1
    assert rows["lexicalTag=ABB"] == 1             # ASA
    assert rows["lexicalTag=NAM"] == 1             # France (also a NAM term)
    assert rows["pattern=chemical_nomenclature"] == 1
    assert rows["pattern=non_ascii"] == 1          # fixture has "Cura\u00e7ao"
    # Tree branches are measured the way reject_label applies them: only when
    # *every* tree number of the term is on that branch. "Onchocerciasis" is
    # filed under both Z and C, so it must not be counted as a Z-only term.
    assert rows["treeBranch=B"] == 1               # Schefflera
    assert rows["treeBranch=Z"] == 0               # Onchocerciasis is Z+C, not Z
    assert rows["treeBranch=C"] == 3               # ASA, Cura\u00e7ao, Sickle Cell


def test_filter_stats_caps_samples_but_keeps_counting():
    stats = FilterStats(sample_limit=3)
    for i in range(10):
        stats.add("reason", f"example {i}")
    assert stats.counts["reason"] == 10
    assert len(stats.samples["reason"]) == 3
    assert stats.total == 10


def run_all() -> int:
    """Run every ``test_*`` function in this module and report the results."""
    tests = [
        (name, obj)
        for name, obj in sorted(globals().items())
        if name.startswith("test_") and callable(obj)
    ]
    failures = []
    for name, func in tests:
        try:
            func()
        except Exception as exc:  # noqa: BLE001 - a test runner must report, not raise
            failures.append((name, exc))
            print(f"FAIL {name}: {type(exc).__name__}: {exc}")
        else:
            print(f"ok   {name}")
    print(f"\n{len(tests) - len(failures)}/{len(tests)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(run_all())
