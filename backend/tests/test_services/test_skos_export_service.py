"""Tests for SKOS Export Service."""

from datetime import datetime
from uuid import uuid4

import pytest
from rdflib import Graph, URIRef
from rdflib.namespace import DCTERMS, OWL, RDF, RDFS, SKOS, XSD
from sqlalchemy.ext.asyncio import AsyncSession

from taxonomy_builder.models.concept import Concept
from taxonomy_builder.models.concept_broader import ConceptBroader
from taxonomy_builder.models.concept_related import ConceptRelated
from taxonomy_builder.models.concept_scheme import ConceptScheme
from taxonomy_builder.models.project import Project
from taxonomy_builder.models.published_version import PublishedVersion
from taxonomy_builder.schemas.snapshot import (
    SnapshotClass,
    SnapshotConcept,
    SnapshotProjectMetadata,
    SnapshotProperty,
    SnapshotRestriction,
    SnapshotScheme,
    SnapshotVocabulary,
)
from taxonomy_builder.services.skos_export_service import SchemeNotFoundError, SKOSExportService


@pytest.fixture
async def scheme(db_session: AsyncSession, project: Project) -> ConceptScheme:
    """Create a concept scheme for testing."""
    scheme = ConceptScheme(
        project_id=project.id,
        title="Test Taxonomy",
        description="A test taxonomy",
        scope_note="Use for test concepts only",
        uri="http://example.org/taxonomy",
    )
    db_session.add(scheme)
    await db_session.flush()
    await db_session.refresh(scheme)
    return scheme


@pytest.fixture
def export_service(db_session: AsyncSession) -> SKOSExportService:
    """Create export service instance."""
    return SKOSExportService(db_session)


# Empty scheme tests


@pytest.mark.asyncio
async def test_export_empty_scheme(
    export_service: SKOSExportService, scheme: ConceptScheme
) -> None:
    """Test exporting a scheme with no concepts."""
    result = await export_service.export_scheme(scheme.id, "ttl")

    # Parse the result as RDF
    g = Graph()
    g.parse(data=result, format="turtle")

    # Should have ConceptScheme
    scheme_uri = next(g.subjects(RDF.type, SKOS.ConceptScheme))
    assert str(scheme_uri) == "http://example.org/taxonomy"

    # Should have title
    title = g.value(scheme_uri, DCTERMS.title)
    assert str(title) == "Test Taxonomy"

    # Should have no concepts
    concepts = list(g.subjects(RDF.type, SKOS.Concept))
    assert len(concepts) == 0


@pytest.mark.asyncio
async def test_export_scheme_metadata(
    export_service: SKOSExportService, scheme: ConceptScheme
) -> None:
    """Test that scheme metadata is exported correctly."""
    result = await export_service.export_scheme(scheme.id, "ttl")

    g = Graph()
    g.parse(data=result, format="turtle")

    scheme_uri = next(g.subjects(RDF.type, SKOS.ConceptScheme))

    # Check all metadata fields
    assert str(g.value(scheme_uri, DCTERMS.title)) == "Test Taxonomy"
    assert str(g.value(scheme_uri, DCTERMS.description)) == "A test taxonomy"
    assert str(g.value(scheme_uri, SKOS.scopeNote)) == "Use for test concepts only"


# Single concept tests


@pytest.mark.asyncio
async def test_export_single_concept(
    db_session: AsyncSession, export_service: SKOSExportService, scheme: ConceptScheme
) -> None:
    """Test exporting a scheme with a single concept."""
    concept = Concept(
        scheme_id=scheme.id,
        pref_label="Animals",
        identifier="animals",
        definition="Living organisms that are not plants",
        scope_note="Use for general animal topics",
    )
    db_session.add(concept)
    await db_session.flush()

    result = await export_service.export_scheme(scheme.id, "ttl")

    g = Graph()
    g.parse(data=result, format="turtle")

    # Should have one concept
    concepts = list(g.subjects(RDF.type, SKOS.Concept))
    assert len(concepts) == 1

    concept_uri = concepts[0]
    assert str(concept_uri) == "http://example.org/taxonomy/animals"

    # Check concept properties
    assert str(g.value(concept_uri, SKOS.prefLabel)) == "Animals"
    assert str(g.value(concept_uri, SKOS.definition)) == "Living organisms that are not plants"
    assert str(g.value(concept_uri, SKOS.scopeNote)) == "Use for general animal topics"

    # Check inScheme relationship
    in_scheme = g.value(concept_uri, SKOS.inScheme)
    assert str(in_scheme) == "http://example.org/taxonomy"

    # Check hasTopConcept (concept with no broader is a top concept)
    scheme_uri = next(g.subjects(RDF.type, SKOS.ConceptScheme))
    top_concepts = list(g.objects(scheme_uri, SKOS.hasTopConcept))
    assert len(top_concepts) == 1
    assert str(top_concepts[0]) == "http://example.org/taxonomy/animals"


# Hierarchy tests


@pytest.mark.asyncio
async def test_export_with_hierarchy(
    db_session: AsyncSession, export_service: SKOSExportService, scheme: ConceptScheme
) -> None:
    """Test exporting a scheme with broader/narrower relationships."""
    # Create parent concept
    animals = Concept(
        scheme_id=scheme.id,
        pref_label="Animals",
        identifier="animals",
    )
    db_session.add(animals)
    await db_session.flush()

    # Create child concept
    mammals = Concept(
        scheme_id=scheme.id,
        pref_label="Mammals",
        identifier="mammals",
    )
    db_session.add(mammals)
    await db_session.flush()

    # Create broader relationship
    rel = ConceptBroader(concept_id=mammals.id, broader_concept_id=animals.id)
    db_session.add(rel)
    await db_session.flush()

    result = await export_service.export_scheme(scheme.id, "ttl")

    g = Graph()
    g.parse(data=result, format="turtle")

    animals_uri = next(
        uri for uri in g.subjects(RDF.type, SKOS.Concept) if "animals" in str(uri)
    )
    mammals_uri = next(
        uri for uri in g.subjects(RDF.type, SKOS.Concept) if "mammals" in str(uri)
    )

    # Check broader relationship
    broader = g.value(mammals_uri, SKOS.broader)
    assert str(broader) == str(animals_uri)

    # Check narrower relationship (inverse)
    narrower = list(g.objects(animals_uri, SKOS.narrower))
    assert len(narrower) == 1
    assert str(narrower[0]) == str(mammals_uri)

    # Only animals should be a top concept
    scheme_uri = next(g.subjects(RDF.type, SKOS.ConceptScheme))
    top_concepts = list(g.objects(scheme_uri, SKOS.hasTopConcept))
    assert len(top_concepts) == 1
    assert str(top_concepts[0]) == str(animals_uri)


@pytest.mark.asyncio
async def test_export_polyhierarchy(
    db_session: AsyncSession, export_service: SKOSExportService, scheme: ConceptScheme
) -> None:
    """Test exporting a concept with multiple broader concepts."""
    # Create two parent concepts
    mammals = Concept(scheme_id=scheme.id, pref_label="Mammals", identifier="mammals")
    pets = Concept(scheme_id=scheme.id, pref_label="Pets", identifier="pets")
    db_session.add_all([mammals, pets])
    await db_session.flush()

    # Create child with two parents
    dogs = Concept(scheme_id=scheme.id, pref_label="Dogs", identifier="dogs")
    db_session.add(dogs)
    await db_session.flush()

    # Create broader relationships
    rel1 = ConceptBroader(concept_id=dogs.id, broader_concept_id=mammals.id)
    rel2 = ConceptBroader(concept_id=dogs.id, broader_concept_id=pets.id)
    db_session.add_all([rel1, rel2])
    await db_session.flush()

    result = await export_service.export_scheme(scheme.id, "ttl")

    g = Graph()
    g.parse(data=result, format="turtle")

    dogs_uri = next(
        uri for uri in g.subjects(RDF.type, SKOS.Concept) if "dogs" in str(uri)
    )

    # Dogs should have two broader concepts
    broader_list = list(g.objects(dogs_uri, SKOS.broader))
    assert len(broader_list) == 2


# Format tests


@pytest.mark.asyncio
async def test_export_turtle_format(
    export_service: SKOSExportService, scheme: ConceptScheme
) -> None:
    """Test export in Turtle format."""
    result = await export_service.export_scheme(scheme.id, "ttl")

    # Should be valid Turtle
    g = Graph()
    g.parse(data=result, format="turtle")
    assert len(g) > 0

    # Should contain @prefix declarations
    assert "@prefix" in result


@pytest.mark.asyncio
async def test_export_rdf_xml_format(
    export_service: SKOSExportService, scheme: ConceptScheme
) -> None:
    """Test export in RDF/XML format."""
    result = await export_service.export_scheme(scheme.id, "xml")

    # Should be valid RDF/XML
    g = Graph()
    g.parse(data=result, format="xml")
    assert len(g) > 0

    # Should be XML
    assert result.strip().startswith("<?xml") or result.strip().startswith("<rdf:RDF")


@pytest.mark.asyncio
async def test_export_jsonld_format(
    export_service: SKOSExportService, scheme: ConceptScheme
) -> None:
    """Test export in JSON-LD format."""
    result = await export_service.export_scheme(scheme.id, "json-ld")

    # Should be valid JSON-LD
    g = Graph()
    g.parse(data=result, format="json-ld")
    assert len(g) > 0

    # Should be JSON
    import json

    parsed = json.loads(result)
    assert isinstance(parsed, (dict, list))


# Error tests


@pytest.mark.asyncio
async def test_export_scheme_not_found(export_service: SKOSExportService) -> None:
    """Test exporting a non-existent scheme raises error."""
    with pytest.raises(SchemeNotFoundError):
        await export_service.export_scheme(uuid4(), "ttl")


# Edge cases


@pytest.mark.asyncio
async def test_export_concept_uri_uses_identifier(
    db_session: AsyncSession, export_service: SKOSExportService, scheme: ConceptScheme
) -> None:
    """Test exporting a concept uses its identifier in the URI."""
    concept = Concept(
        scheme_id=scheme.id,
        pref_label="Unnamed Concept",
        identifier="unnamed-concept",
    )
    db_session.add(concept)
    await db_session.flush()
    await db_session.refresh(concept)

    result = await export_service.export_scheme(scheme.id, "ttl")

    g = Graph()
    g.parse(data=result, format="turtle")

    concepts = list(g.subjects(RDF.type, SKOS.Concept))
    assert len(concepts) == 1

    # URI should use the identifier
    concept_uri = str(concepts[0])
    assert concept_uri == "http://example.org/taxonomy/unnamed-concept"


@pytest.mark.asyncio
async def test_export_scheme_without_uri(
    db_session: AsyncSession, project: Project
) -> None:
    """Test exporting a scheme without a URI generates a default."""
    scheme = ConceptScheme(
        project_id=project.id,
        title="No URI Scheme",
        # No URI set
    )
    db_session.add(scheme)
    await db_session.flush()
    await db_session.refresh(scheme)

    service = SKOSExportService(db_session)
    result = await service.export_scheme(scheme.id, "ttl")

    g = Graph()
    g.parse(data=result, format="turtle")

    scheme_uri = next(g.subjects(RDF.type, SKOS.ConceptScheme))
    # Should have a generated URI
    assert str(scheme_uri).startswith("http://")
    assert str(scheme.id) in str(scheme_uri)


# Alt labels tests


@pytest.mark.asyncio
async def test_export_concept_with_alt_labels(
    db_session: AsyncSession, export_service: SKOSExportService, scheme: ConceptScheme
) -> None:
    """Test that alt labels are exported as skos:altLabel."""
    concept = Concept(
        scheme_id=scheme.id,
        pref_label="Dogs",
        identifier="dogs",
        alt_labels=["Canines", "Domestic dogs", "Canis familiaris"],
    )
    db_session.add(concept)
    await db_session.flush()

    result = await export_service.export_scheme(scheme.id, "ttl")

    g = Graph()
    g.parse(data=result, format="turtle")

    concept_uri = next(
        uri for uri in g.subjects(RDF.type, SKOS.Concept) if "dogs" in str(uri)
    )

    # Should have exactly 3 alt labels
    alt_labels = list(g.objects(concept_uri, SKOS.altLabel))
    assert len(alt_labels) == 3

    alt_label_values = {str(label) for label in alt_labels}
    assert alt_label_values == {"Canines", "Domestic dogs", "Canis familiaris"}


@pytest.mark.asyncio
async def test_export_concept_without_alt_labels(
    db_session: AsyncSession, export_service: SKOSExportService, scheme: ConceptScheme
) -> None:
    """Test that concept without alt labels exports correctly."""
    concept = Concept(
        scheme_id=scheme.id,
        pref_label="Animals",
        identifier="animals",
        # No alt_labels
    )
    db_session.add(concept)
    await db_session.flush()

    result = await export_service.export_scheme(scheme.id, "ttl")

    g = Graph()
    g.parse(data=result, format="turtle")

    concept_uri = next(
        uri for uri in g.subjects(RDF.type, SKOS.Concept) if "animals" in str(uri)
    )

    # Should have no alt labels
    alt_labels = list(g.objects(concept_uri, SKOS.altLabel))
    assert len(alt_labels) == 0


@pytest.mark.asyncio
async def test_export_multiple_concepts_with_alt_labels(
    db_session: AsyncSession, export_service: SKOSExportService, scheme: ConceptScheme
) -> None:
    """Test exporting multiple concepts with different alt labels."""
    concept1 = Concept(
        scheme_id=scheme.id,
        pref_label="Dogs",
        identifier="dogs",
        alt_labels=["Canines"],
    )
    concept2 = Concept(
        scheme_id=scheme.id,
        pref_label="Cats",
        identifier="cats",
        alt_labels=["Felines", "Kitties"],
    )
    db_session.add_all([concept1, concept2])
    await db_session.flush()

    result = await export_service.export_scheme(scheme.id, "ttl")

    g = Graph()
    g.parse(data=result, format="turtle")

    # Check dogs
    dogs_uri = next(
        uri for uri in g.subjects(RDF.type, SKOS.Concept) if "dogs" in str(uri)
    )
    dogs_alt = list(g.objects(dogs_uri, SKOS.altLabel))
    assert len(dogs_alt) == 1
    assert str(dogs_alt[0]) == "Canines"

    # Check cats
    cats_uri = next(
        uri for uri in g.subjects(RDF.type, SKOS.Concept) if "cats" in str(uri)
    )
    cats_alt = list(g.objects(cats_uri, SKOS.altLabel))
    assert len(cats_alt) == 2
    cats_alt_values = {str(label) for label in cats_alt}
    assert cats_alt_values == {"Felines", "Kitties"}


# Related relationship tests


@pytest.mark.asyncio
async def test_export_includes_related_relationship(
    db_session: AsyncSession, export_service: SKOSExportService, scheme: ConceptScheme
) -> None:
    """Test that related relationships are exported as skos:related."""
    dogs = Concept(scheme_id=scheme.id, pref_label="Dogs", identifier="dogs")
    cats = Concept(scheme_id=scheme.id, pref_label="Cats", identifier="cats")
    db_session.add_all([dogs, cats])
    await db_session.flush()

    # Create related relationship (ordered: smaller ID first)
    id1, id2 = (dogs.id, cats.id) if dogs.id < cats.id else (cats.id, dogs.id)
    rel = ConceptRelated(concept_id=id1, related_concept_id=id2)
    db_session.add(rel)
    await db_session.flush()

    result = await export_service.export_scheme(scheme.id, "ttl")

    g = Graph()
    g.parse(data=result, format="turtle")

    # Find dogs concept
    dogs_uri = next(
        uri for uri in g.subjects(RDF.type, SKOS.Concept) if "dogs" in str(uri)
    )

    # Dogs should have a related relationship
    related_list = list(g.objects(dogs_uri, SKOS.related))
    assert len(related_list) == 1
    assert "cats" in str(related_list[0])


@pytest.mark.asyncio
async def test_export_related_is_symmetric(
    db_session: AsyncSession, export_service: SKOSExportService, scheme: ConceptScheme
) -> None:
    """Test that related relationships are exported from both directions."""
    dogs = Concept(scheme_id=scheme.id, pref_label="Dogs", identifier="dogs")
    cats = Concept(scheme_id=scheme.id, pref_label="Cats", identifier="cats")
    db_session.add_all([dogs, cats])
    await db_session.flush()

    # Create related relationship (ordered: smaller ID first)
    id1, id2 = (dogs.id, cats.id) if dogs.id < cats.id else (cats.id, dogs.id)
    rel = ConceptRelated(concept_id=id1, related_concept_id=id2)
    db_session.add(rel)
    await db_session.flush()

    result = await export_service.export_scheme(scheme.id, "ttl")

    g = Graph()
    g.parse(data=result, format="turtle")

    dogs_uri = next(
        uri for uri in g.subjects(RDF.type, SKOS.Concept) if "dogs" in str(uri)
    )
    cats_uri = next(
        uri for uri in g.subjects(RDF.type, SKOS.Concept) if "cats" in str(uri)
    )

    # Dogs should show related to cats
    dogs_related = list(g.objects(dogs_uri, SKOS.related))
    assert len(dogs_related) == 1
    assert str(dogs_related[0]) == str(cats_uri)

    # Cats should show related to dogs (symmetric)
    cats_related = list(g.objects(cats_uri, SKOS.related))
    assert len(cats_related) == 1
    assert str(cats_related[0]) == str(dogs_uri)


# Published version export tests


@pytest.fixture
def snapshot(project: Project, scheme: ConceptScheme) -> SnapshotVocabulary:
    """Build a SnapshotVocabulary from existing DB fixtures for test use."""
    animal_id = uuid4()
    mammal_id = uuid4()

    return SnapshotVocabulary(
        project=SnapshotProjectMetadata(
            id=project.id,
            name=project.name,
            description=project.description,
            namespace="http://example.org/namespace"
        ),
        concept_schemes=[
            SnapshotScheme(
                id=scheme.id,
                title=scheme.title,
                description=scheme.description,
                scope_note=scheme.scope_note,
                uri=scheme.uri,
                concepts=[
                    SnapshotConcept(
                        id=animal_id,
                        pref_label="Animals",
                        identifier="animals",
                        uri=f"{scheme.uri}/animals",
                        definition="Living organisms",
                        scope_note="Use for general animal topics",
                        alt_labels=["Fauna", "Beasts"],
                    ),
                    SnapshotConcept(
                        id=mammal_id,
                        pref_label="Mammals",
                        identifier="mammals",
                        uri=f"{scheme.uri}/mammals",
                        broader_ids=[animal_id],
                    ),
                ],
            )
        ],
        properties=[
            SnapshotProperty(
                id=uuid4(),
                identifier="studyType",
                label="Study Type",
                uri="http://example.org/ontology/studyType",
                description="The type of study",
                domain_class_uris=["http://example.org/ontology/Study"],
                property_type="object",
                range_scheme_id=scheme.id,
                range_scheme_uri=scheme.uri,
                cardinality="single",
                required=True,
            ),
            SnapshotProperty(
                id=uuid4(),
                identifier="sampleSize",
                label="Sample Size",
                uri="http://example.org/ontology/sampleSize",
                domain_class_uris=["http://example.org/ontology/Study"],
                property_type="datatype",
                range_datatype="xsd:integer",
                cardinality="single",
                required=False,
            ),
            SnapshotProperty(
                id=uuid4(),
                identifier="primaryOutcome",
                label="Primary Outcome",
                uri="http://example.org/ontology/primaryOutcome",
                domain_class_uris=["http://example.org/ontology/Study"],
                property_type="object",
                range_class="http://example.org/ontology/Outcome",
                cardinality="single",
                required=False,
            ),
        ],
        classes=[
            SnapshotClass(
                id=uuid4(),
                identifier="Study",
                label="Study",
                uri="http://example.org/ontology/Study",
                description="A research study",
                scope_note="Use for individual studies",
            ),
            SnapshotClass(
                id=uuid4(),
                identifier="Outcome",
                label="Outcome",
                uri="http://example.org/ontology/Outcome",
            ),
        ],
    )


@pytest.fixture
async def published_version(
    db_session: AsyncSession, project: Project, snapshot: SnapshotVocabulary
) -> PublishedVersion:
    """Create a published version with the default snapshot."""
    published = PublishedVersion(
        project_id=project.id,
        version="1.0",
        title="v1.0",
        snapshot=snapshot.model_dump(mode="json"),
        published_at=datetime.now()
    )
    db_session.add(published)
    await db_session.flush()
    await db_session.refresh(published)
    return published


@pytest.mark.asyncio
async def test_export_published_version_basic(
    export_service: SKOSExportService,
    published_version: PublishedVersion,
) -> None:
    """Test exporting a published version produces valid SKOS RDF."""
    result = await export_service.export_published_version(published_version, "turtle")

    g = Graph()
    g.parse(data=result, format="turtle")

    # Should contain the scheme
    scheme_uri = next(g.subjects(RDF.type, SKOS.ConceptScheme))
    assert str(scheme_uri) == "http://example.org/taxonomy"
    assert str(g.value(scheme_uri, DCTERMS.title)) == "Test Taxonomy"

    # Should contain both concepts
    concepts = list(g.subjects(RDF.type, SKOS.Concept))
    assert len(concepts) == 2

    # Animals should be a top concept
    top_concepts = list(g.objects(scheme_uri, SKOS.hasTopConcept))
    assert len(top_concepts) == 1
    assert "animals" in str(top_concepts[0])

    # Mammals should have broader -> Animals
    mammals_uri = next(u for u in concepts if "mammals" in str(u))
    broader = g.value(mammals_uri, SKOS.broader)
    assert "animals" in str(broader)

    # Animals should have narrower -> Mammals
    animals_uri = next(u for u in concepts if "animals" in str(u))
    assert list(g.objects(animals_uri, SKOS.narrower)) == [mammals_uri]

    # Alt labels stay on the concept that has them
    alt_labels = {str(label) for label in g.objects(animals_uri, SKOS.altLabel)}
    assert alt_labels == {"Fauna", "Beasts"}
    assert list(g.objects(mammals_uri, SKOS.altLabel)) == []


@pytest.mark.asyncio
async def test_export_published_version_notes_and_in_scheme(
    export_service: SKOSExportService,
    published_version: PublishedVersion,
) -> None:
    """Test that scheme and concept notes are exported and every concept is in its scheme."""
    result = await export_service.export_published_version(published_version, "turtle")

    g = Graph()
    g.parse(data=result, format="turtle")

    scheme_uri = next(g.subjects(RDF.type, SKOS.ConceptScheme))
    assert str(g.value(scheme_uri, DCTERMS.description)) == "A test taxonomy"
    assert str(g.value(scheme_uri, SKOS.scopeNote)) == "Use for test concepts only"

    concepts = list(g.subjects(RDF.type, SKOS.Concept))
    animals_uri = next(u for u in concepts if "animals" in str(u))
    assert str(g.value(animals_uri, SKOS.definition)) == "Living organisms"
    assert str(g.value(animals_uri, SKOS.scopeNote)) == "Use for general animal topics"
    assert all(g.value(c, SKOS.inScheme) == scheme_uri for c in concepts)


@pytest.mark.asyncio
async def test_export_published_version_xml(
    export_service: SKOSExportService,
    published_version: PublishedVersion,
) -> None:
    """Test that export_published_version serializes as RDF/XML."""
    result = await export_service.export_published_version(published_version, "xml")

    g = Graph()
    g.parse(data=result, format="xml")
    assert len(list(g.subjects(RDF.type, SKOS.Concept))) == 2


@pytest.mark.asyncio
async def test_export_published_version_jsonld(
    export_service: SKOSExportService,
    published_version: PublishedVersion,
) -> None:
    """Test that export_published_version serializes as JSON-LD."""
    import json

    result = await export_service.export_published_version(published_version, "json-ld")

    g = Graph()
    g.parse(data=result, format="json-ld")
    assert len(list(g.subjects(RDF.type, SKOS.Concept))) == 2

    parsed = json.loads(result)
    assert isinstance(parsed, (dict, list))


@pytest.mark.asyncio
async def test_export_published_version_multiple_schemes(
    db_session: AsyncSession,
    export_service: SKOSExportService,
    snapshot: SnapshotVocabulary,
) -> None:
    """Test exporting a published version with multiple concept schemes."""
    additional_scheme = SnapshotScheme(
        id=uuid4(),
        title="Second Scheme",
        uri="http://example.org/second",
        concepts=[
            SnapshotConcept(
                id=uuid4(),
                pref_label="Beta",
                identifier="beta",
                uri="http://example.org/second/beta",
            ),
        ],
    )

    snapshot.concept_schemes.append(additional_scheme)

    published = PublishedVersion(
        project_id=snapshot.project.id,
        version="2.0",
        title="v2.0",
        snapshot=snapshot.model_dump(mode="json"),
        published_at=datetime.now()
    )
    db_session.add(published)
    await db_session.flush()
    await db_session.refresh(published)

    result = await export_service.export_published_version(published, "turtle")

    g = Graph()
    g.parse(data=result, format="turtle")

    # Should have two concept schemes
    schemes = list(g.subjects(RDF.type, SKOS.ConceptScheme))
    assert len(schemes) == 2

    # Should have two concepts total
    concepts = list(g.subjects(RDF.type, SKOS.Concept))
    assert len(concepts) == 3


@pytest.mark.asyncio
async def test_export_published_version_polyhierarchy(
    export_service: SKOSExportService,
    snapshot: SnapshotVocabulary,
) -> None:
    """Test that a concept with two broader concepts links to both and is not a top concept."""
    scheme = snapshot.concept_schemes[0]
    _, mammals = scheme.concepts
    pets = SnapshotConcept(
        id=uuid4(), pref_label="Pets", identifier="pets", uri=f"{scheme.uri}/pets"
    )
    dogs = SnapshotConcept(
        id=uuid4(),
        pref_label="Dogs",
        identifier="dogs",
        uri=f"{scheme.uri}/dogs",
        broader_ids=[mammals.id, pets.id],
    )
    scheme.concepts += [pets, dogs]
    published = PublishedVersion(snapshot=snapshot.model_dump(mode="json"))

    result = await export_service.export_published_version(published, "turtle")

    g = Graph()
    g.parse(data=result, format="turtle")

    dogs_uri, pets_uri = URIRef(dogs.uri), URIRef(pets.uri)
    assert set(g.objects(dogs_uri, SKOS.broader)) == {URIRef(mammals.uri), pets_uri}
    assert (pets_uri, SKOS.narrower, dogs_uri) in g
    assert dogs_uri not in set(g.objects(URIRef(scheme.uri), SKOS.hasTopConcept))


@pytest.mark.asyncio
async def test_export_published_version_related(
    export_service: SKOSExportService,
    snapshot: SnapshotVocabulary,
) -> None:
    """Test that each related_ids entry is exported as skos:related."""
    scheme = snapshot.concept_schemes[0]
    animals, _ = scheme.concepts
    plants = SnapshotConcept(
        id=uuid4(),
        pref_label="Plants",
        identifier="plants",
        uri=f"{scheme.uri}/plants",
        related_ids=[animals.id],
    )
    animals.related_ids = [plants.id]
    scheme.concepts.append(plants)
    published = PublishedVersion(snapshot=snapshot.model_dump(mode="json"))

    result = await export_service.export_published_version(published, "turtle")

    g = Graph()
    g.parse(data=result, format="turtle")

    animals_uri, plants_uri = URIRef(animals.uri), URIRef(plants.uri)
    assert list(g.objects(animals_uri, SKOS.related)) == [plants_uri]
    assert list(g.objects(plants_uri, SKOS.related)) == [animals_uri]


# Class export tests


@pytest.mark.asyncio
async def test_export_published_version_includes_classes(
    export_service: SKOSExportService,
    published_version: PublishedVersion,
) -> None:
    """Test that OWL classes from the snapshot are included in the export."""
    result = await export_service.export_published_version(published_version, "turtle")

    g = Graph()
    g.parse(data=result, format="turtle")

    # Should contain both classes
    classes = list(g.subjects(RDF.type, OWL.Class))
    assert len(classes) == 2

    class_uris = {str(c) for c in classes}
    assert "http://example.org/ontology/Study" in class_uris
    assert "http://example.org/ontology/Outcome" in class_uris


@pytest.mark.asyncio
async def test_export_published_version_class_metadata(
    export_service: SKOSExportService,
    published_version: PublishedVersion,
) -> None:
    """Test that class metadata (label, description, scope note) is exported."""
    result = await export_service.export_published_version(published_version, "turtle")

    g = Graph()
    g.parse(data=result, format="turtle")

    study_uri = next(
        uri for uri in g.subjects(RDF.type, OWL.Class) if "Study" in str(uri)
    )

    # Should have label
    assert str(g.value(study_uri, RDFS.label)) == "Study"

    # Should have description
    assert str(g.value(study_uri, DCTERMS.description)) == "A research study"

    # Should have scope note
    assert str(g.value(study_uri, SKOS.scopeNote)) == "Use for individual studies"


@pytest.mark.asyncio
async def test_export_published_version_class_without_optional_fields(
    export_service: SKOSExportService,
    published_version: PublishedVersion,
) -> None:
    """Test that classes without description/scope_note export cleanly."""
    result = await export_service.export_published_version(published_version, "turtle")

    g = Graph()
    g.parse(data=result, format="turtle")

    outcome_uri = next(
        uri for uri in g.subjects(RDF.type, OWL.Class) if "Outcome" in str(uri)
    )

    # Should have label
    assert str(g.value(outcome_uri, RDFS.label)) == "Outcome"

    # Should not have description or scope note
    assert g.value(outcome_uri, DCTERMS.description) is None
    assert g.value(outcome_uri, SKOS.scopeNote) is None


@pytest.mark.asyncio
async def test_export_class_superclass_uris(
    export_service: SKOSExportService,
    db_session: AsyncSession,
    project: Project,
) -> None:
    """Test that rdfs:subClassOf triples are emitted for each superclass_uri."""
    from datetime import datetime

    from taxonomy_builder.models.published_version import PublishedVersion
    from taxonomy_builder.schemas.snapshot import SnapshotProjectMetadata, SnapshotScheme

    snap = SnapshotVocabulary.model_construct(
        project=SnapshotProjectMetadata.model_construct(
            id=project.id,
            name="Test",
            namespace="http://example.org/",
        ),
        concept_schemes=[
            SnapshotScheme.model_construct(
                id=uuid4(),
                title="S",
                uri="http://example.org/s",
                concepts=[
                    SnapshotConcept.model_construct(
                        id=uuid4(),
                        pref_label="C",
                        identifier="c",
                        uri="http://example.org/s/c",
                        alt_labels=[],
                        broader_ids=[],
                        related_ids=[],
                        concept_type_uris=[],
                    )
                ],
            )
        ],
        properties=[],
        classes=[
            SnapshotClass(
                id=uuid4(),
                identifier="Finding",
                label="Finding",
                uri="http://example.org/Finding",
            ),
            SnapshotClass(
                id=uuid4(),
                identifier="QuantitativeFinding",
                label="Quantitative Finding",
                uri="http://example.org/QuantitativeFinding",
                superclass_uris=["http://example.org/Finding"],
            ),
        ],
    )
    pv = PublishedVersion(
        project_id=project.id,
        version="1.0",
        title="v1.0",
        snapshot=snap.model_dump(mode="json"),
        published_at=datetime.now(),
    )
    db_session.add(pv)
    await db_session.flush()

    result = await export_service.export_published_version(pv, "turtle")

    g = Graph()
    g.parse(data=result, format="turtle")

    from rdflib import URIRef

    subclass_triples = list(
        g.triples((URIRef("http://example.org/QuantitativeFinding"), RDFS.subClassOf, None))
    )
    assert len(subclass_triples) == 1
    assert str(subclass_triples[0][2]) == "http://example.org/Finding"

    # Finding has no superclasses, so no subClassOf triple
    finding_subclass = list(
        g.triples((URIRef("http://example.org/Finding"), RDFS.subClassOf, None))
    )
    assert len(finding_subclass) == 0


# Property export tests


@pytest.mark.asyncio
async def test_export_published_version_includes_properties(
    export_service: SKOSExportService,
    published_version: PublishedVersion,
) -> None:
    """Test that OWL properties from the snapshot are included in the export."""
    result = await export_service.export_published_version(published_version, "turtle")

    g = Graph()
    g.parse(data=result, format="turtle")

    # Should contain the object properties (studyType + primaryOutcome)
    obj_props = list(g.subjects(RDF.type, OWL.ObjectProperty))
    assert len(obj_props) == 2
    obj_prop_strs = {str(p) for p in obj_props}
    assert any("studyType" in s for s in obj_prop_strs)
    assert any("primaryOutcome" in s for s in obj_prop_strs)

    # Should contain the datatype property
    dt_props = list(g.subjects(RDF.type, OWL.DatatypeProperty))
    assert len(dt_props) == 1
    assert "sampleSize" in str(dt_props[0])


@pytest.mark.asyncio
async def test_export_published_version_object_property_metadata(
    export_service: SKOSExportService,
    published_version: PublishedVersion,
) -> None:
    """Test that object property metadata (label, description, domain, range) is exported."""
    result = await export_service.export_published_version(published_version, "turtle")

    g = Graph()
    g.parse(data=result, format="turtle")

    prop_uri = next(
        uri for uri in g.subjects(RDF.type, OWL.ObjectProperty) if "studyType" in str(uri)
    )

    # Should have label
    assert str(g.value(prop_uri, RDFS.label)) == "Study Type"

    # Should have description
    assert str(g.value(prop_uri, DCTERMS.description)) == "The type of study"

    # Should have domain pointing to the class URI
    assert str(g.value(prop_uri, RDFS.domain)) == "http://example.org/ontology/Study"

    # Should have range pointing to the concept scheme
    assert str(g.value(prop_uri, RDFS.range)) == "http://example.org/taxonomy"


@pytest.mark.asyncio
async def test_export_published_version_datatype_property(
    export_service: SKOSExportService,
    published_version: PublishedVersion,
) -> None:
    """Test that datatype properties are exported with correct type and range."""
    result = await export_service.export_published_version(published_version, "turtle")

    g = Graph()
    g.parse(data=result, format="turtle")

    prop_uri = next(
        uri for uri in g.subjects(RDF.type, OWL.DatatypeProperty) if "sampleSize" in str(uri)
    )

    # Should have label
    assert str(g.value(prop_uri, RDFS.label)) == "Sample Size"

    # Should have domain pointing to the class URI
    assert str(g.value(prop_uri, RDFS.domain)) == "http://example.org/ontology/Study"

    # Should have range as XSD datatype
    assert g.value(prop_uri, RDFS.range) == XSD.integer

    # Should not have description (not set)
    assert g.value(prop_uri, DCTERMS.description) is None


# --- Multi-domain export tests (#110) ---


def _make_published_snapshot(
    project: Project,
    properties: list[SnapshotProperty],
    classes: list[SnapshotClass] | None = None,
    namespace: str = "http://example.org/",
) -> SnapshotVocabulary:
    """Helper: build a minimal SnapshotVocabulary with given properties."""
    return SnapshotVocabulary.model_construct(
        project=SnapshotProjectMetadata.model_construct(
            id=project.id,
            name="Test",
            namespace=namespace,
        ),
        concept_schemes=[
            SnapshotScheme.model_construct(
                id=uuid4(),
                title="S",
                uri="http://example.org/s",
                concepts=[
                    SnapshotConcept.model_construct(
                        id=uuid4(),
                        pref_label="C",
                        identifier="c",
                        uri="http://example.org/s/c",
                        alt_labels=[],
                        broader_ids=[],
                        related_ids=[],
                        concept_type_uris=[],
                    )
                ],
            )
        ],
        properties=properties,
        classes=classes or [],
    )


@pytest.mark.asyncio
async def test_export_single_domain_plain_triple(
    db_session: AsyncSession,
    export_service: SKOSExportService,
    project: Project,
) -> None:
    """Single-domain property emits plain rdfs:domain <URI> triple."""
    from rdflib import URIRef

    snap = _make_published_snapshot(project, [
        SnapshotProperty.model_construct(
            id=uuid4(),
            identifier="title",
            label="Title",
            uri="http://example.org/title",
            domain_class_uris=["http://example.org/Finding"],
            range_datatype="xsd:string",
            cardinality="single",
            required=False,
        ),
    ])
    pv = PublishedVersion(
        project_id=project.id, version="1.0", title="v1.0",
        snapshot=snap.model_dump(mode="json"),
        published_at=datetime.now(),
    )
    db_session.add(pv)
    await db_session.flush()

    result = await export_service.export_published_version(pv, "turtle")
    g = Graph()
    g.parse(data=result, format="turtle")

    prop_uri = URIRef("http://example.org/title")
    domain = g.value(prop_uri, RDFS.domain)
    # Should be a plain URIRef, not a blank node
    assert isinstance(domain, URIRef)
    assert str(domain) == "http://example.org/Finding"


@pytest.mark.asyncio
async def test_export_multi_domain_union(
    db_session: AsyncSession,
    export_service: SKOSExportService,
    project: Project,
) -> None:
    """Multi-domain property emits owl:unionOf RDF Collection."""
    from rdflib import BNode, URIRef

    snap = _make_published_snapshot(project, [
        SnapshotProperty.model_construct(
            id=uuid4(),
            identifier="supportingText",
            label="Supporting Text",
            uri="http://example.org/supportingText",
            domain_class_uris=[
                "http://example.org/CodingAnnotation",
                "http://example.org/Finding",
                "http://example.org/Study",
            ],
            range_datatype="xsd:string",
            cardinality="single",
            required=False,
        ),
    ])
    pv = PublishedVersion(
        project_id=project.id, version="1.0", title="v1.0",
        snapshot=snap.model_dump(mode="json"),
        published_at=datetime.now(),
    )
    db_session.add(pv)
    await db_session.flush()

    result = await export_service.export_published_version(pv, "turtle")
    g = Graph()
    g.parse(data=result, format="turtle")

    prop_uri = URIRef("http://example.org/supportingText")
    domain = g.value(prop_uri, RDFS.domain)

    # Domain should be a blank node with owl:unionOf
    assert isinstance(domain, BNode)
    assert (domain, RDF.type, OWL.Class) in g

    # Extract union members via rdf:first/rdf:rest chain
    union_list = g.value(domain, OWL.unionOf)
    assert union_list is not None

    members: list[str] = []
    node = union_list
    while node is not None and node != RDF.nil:
        first = g.value(node, RDF.first)
        if isinstance(first, URIRef):
            members.append(str(first))
        node = g.value(node, RDF.rest)

    assert sorted(members) == [
        "http://example.org/CodingAnnotation",
        "http://example.org/Finding",
        "http://example.org/Study",
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("cardinality", "expect_triple"),
    [("multiple", True), ("single", False)],
)
async def test_export_property_cardinality_emits_allow_multiple(
    db_session: AsyncSession,
    export_service: SKOSExportService,
    project: Project,
    cardinality: str,
    expect_triple: bool,
) -> None:
    """Multiple-cardinality emits an allowMultiple triple; single emits none."""
    from rdflib import Literal, URIRef

    snap = _make_published_snapshot(
        project,
        [
            SnapshotProperty.model_construct(
                id=uuid4(),
                identifier="hasAppliedConcept",
                label="Has Applied Concept",
                uri="http://example.org/hasAppliedConcept",
                domain_class_uris=["http://example.org/Finding"],
                range_datatype="xsd:string",
                property_type="datatype",
                cardinality=cardinality,
                required=False,
            ),
        ],
    )
    pv = PublishedVersion(
        project_id=project.id,
        version="1.0",
        title="v1.0",
        snapshot=snap.model_dump(mode="json"),
        published_at=datetime.now(),
    )
    db_session.add(pv)
    await db_session.flush()

    result = await export_service.export_published_version(pv, "turtle")
    g = Graph()
    g.parse(data=result, format="turtle")

    prop_uri = URIRef("http://example.org/hasAppliedConcept")
    # Predicate is derived from the property's own namespace (here equal to the project namespace)
    allow_multiple = URIRef("http://example.org/allowMultiple")

    assert ((prop_uri, allow_multiple, Literal(True)) in g) is expect_triple
    if not expect_triple:
        # No allowMultiple annotation in any namespace when single
        assert not any(str(p).endswith("allowMultiple") for p in g.predicates(prop_uri))


@pytest.mark.asyncio
async def test_export_cardinality_predicate_uses_property_namespace(
    db_session: AsyncSession,
    export_service: SKOSExportService,
    project: Project,
) -> None:
    """allowMultiple lives in the property's own namespace, not the project's."""
    from rdflib import Literal, URIRef

    snap = _make_published_snapshot(
        project,
        [
            SnapshotProperty.model_construct(
                id=uuid4(),
                identifier="hasFinding",
                label="Has Finding",
                uri="http://example.org/evrepo/hasFinding",
                domain_class_uris=["http://example.org/evrepo/Finding"],
                range_datatype="xsd:string",
                property_type="datatype",
                cardinality="multiple",
                required=False,
            ),
        ],
        namespace="http://example.org/esea/",
    )
    pv = PublishedVersion(
        project_id=project.id,
        version="1.0",
        title="v1.0",
        snapshot=snap.model_dump(mode="json"),
        published_at=datetime.now(),
    )
    db_session.add(pv)
    await db_session.flush()

    result = await export_service.export_published_version(pv, "turtle")
    g = Graph()
    g.parse(data=result, format="turtle")

    prop_uri = URIRef("http://example.org/evrepo/hasFinding")
    # Predicate is derived from the property's namespace (evrepo), not the project's (esea)
    assert (prop_uri, URIRef("http://example.org/evrepo/allowMultiple"), Literal(True)) in g
    assert (prop_uri, URIRef("http://example.org/esea/allowMultiple"), Literal(True)) not in g


@pytest.mark.asyncio
async def test_export_cardinality_predicate_external_hash_namespace(
    db_session: AsyncSession,
    export_service: SKOSExportService,
    project: Project,
) -> None:
    """An external '#'-namespace property yields '<ns>#allowMultiple', not '<ns>#/allowMultiple'."""
    from rdflib import Literal, URIRef

    snap = _make_published_snapshot(
        project,
        [
            SnapshotProperty.model_construct(
                id=uuid4(),
                identifier="studyDesign",
                label="Study Design",
                uri="http://example.org/external#studyDesign",
                domain_class_uris=["http://example.org/external#Study"],
                range_datatype="xsd:string",
                property_type="datatype",
                cardinality="multiple",
                required=False,
            ),
        ],
        namespace="http://example.org/esea/",
    )
    pv = PublishedVersion(
        project_id=project.id,
        version="1.0",
        title="v1.0",
        snapshot=snap.model_dump(mode="json"),
        published_at=datetime.now(),
    )
    db_session.add(pv)
    await db_session.flush()

    result = await export_service.export_published_version(pv, "turtle")
    g = Graph()
    g.parse(data=result, format="turtle")

    prop_uri = URIRef("http://example.org/external#studyDesign")
    assert (prop_uri, URIRef("http://example.org/external#allowMultiple"), Literal(True)) in g
    assert (
        prop_uri,
        URIRef("http://example.org/external#/allowMultiple"),
        Literal(True),
    ) not in g


@pytest.mark.asyncio
async def test_export_cardinality_predicate_separatorless_uri(
    db_session: AsyncSession,
    export_service: SKOSExportService,
    project: Project,
) -> None:
    """A property URI with no '/' or '#' falls back to '<uri>/allowMultiple'."""
    from rdflib import Literal, URIRef

    snap = _make_published_snapshot(
        project,
        [
            SnapshotProperty.model_construct(
                id=uuid4(),
                identifier="studyDesign",
                label="Study Design",
                uri="urn:studyDesign",
                domain_class_uris=["urn:Study"],
                range_datatype="xsd:string",
                property_type="datatype",
                cardinality="multiple",
                required=False,
            ),
        ],
    )
    pv = PublishedVersion(
        project_id=project.id,
        version="1.0",
        title="v1.0",
        snapshot=snap.model_dump(mode="json"),
        published_at=datetime.now(),
    )
    db_session.add(pv)
    await db_session.flush()

    result = await export_service.export_published_version(pv, "turtle")
    g = Graph()
    g.parse(data=result, format="turtle")

    prop_uri = URIRef("urn:studyDesign")
    assert (prop_uri, URIRef("urn:studyDesign/allowMultiple"), Literal(True)) in g


@pytest.mark.asyncio
async def test_export_range_class_emits_triple(
    db_session: AsyncSession,
    export_service: SKOSExportService,
    project: Project,
) -> None:
    """Property with range_class emits rdfs:range and owl:ObjectProperty."""
    from rdflib import URIRef

    snap = _make_published_snapshot(project, [
        SnapshotProperty.model_construct(
            id=uuid4(),
            identifier="primaryOutcome",
            label="Primary Outcome",
            uri="http://example.org/primaryOutcome",
            domain_class_uris=["http://example.org/Study"],
            range_class="http://example.org/Outcome",
            cardinality="single",
            required=False,
        ),
    ])
    pv = PublishedVersion(
        project_id=project.id, version="1.0", title="v1.0",
        snapshot=snap.model_dump(mode="json"),
        published_at=datetime.now(),
    )
    db_session.add(pv)
    await db_session.flush()

    result = await export_service.export_published_version(pv, "turtle")
    g = Graph()
    g.parse(data=result, format="turtle")

    prop_uri = URIRef("http://example.org/primaryOutcome")
    # Should be typed as ObjectProperty
    assert (prop_uri, RDF.type, OWL.ObjectProperty) in g
    # Should have rdfs:range pointing to the class
    assert str(g.value(prop_uri, RDFS.range)) == "http://example.org/Outcome"


@pytest.mark.asyncio
async def test_export_rdf_property_with_range(
    db_session: AsyncSession,
    export_service: SKOSExportService,
    project: Project,
) -> None:
    """rdf:Property with rdfs:range exports as rdf:Property, not DatatypeProperty."""
    from rdflib import URIRef

    snap = _make_published_snapshot(project, [
        SnapshotProperty.model_construct(
            id=uuid4(),
            identifier="supportingText",
            label="Supporting Text",
            uri="http://example.org/supportingText",
            domain_class_uris=["http://example.org/Finding"],
            property_type="rdf",
            range_datatype="xsd:string",
            cardinality="single",
            required=False,
        ),
    ])
    pv = PublishedVersion(
        project_id=project.id, version="1.0", title="v1.0",
        snapshot=snap.model_dump(mode="json"),
        published_at=datetime.now(),
    )
    db_session.add(pv)
    await db_session.flush()

    result = await export_service.export_published_version(pv, "turtle")
    g = Graph()
    g.parse(data=result, format="turtle")

    prop_uri = URIRef("http://example.org/supportingText")
    # Must be rdf:Property, NOT owl:DatatypeProperty
    assert (prop_uri, RDF.type, RDF.Property) in g
    assert (prop_uri, RDF.type, OWL.DatatypeProperty) not in g
    # Range should still be emitted
    assert g.value(prop_uri, RDFS.range) == XSD.string


# --- Restriction and concept dual-typing export tests (#144) ---


@pytest.mark.asyncio
async def test_export_restriction_blank_nodes(
    db_session: AsyncSession,
    export_service: SKOSExportService,
    project: Project,
) -> None:
    """Restrictions should produce rdfs:subClassOf blank node with owl:Restriction."""
    from rdflib import BNode, URIRef

    snap = _make_published_snapshot(
        project,
        properties=[],
        classes=[
            SnapshotClass.model_construct(
                id=uuid4(),
                identifier="CodingAnnotation",
                label="CodingAnnotation",
                uri="http://example.org/CodingAnnotation",
                superclass_uris=[],
                restrictions=[],
            ),
            SnapshotClass.model_construct(
                id=uuid4(),
                identifier="StringAnnotation",
                label="String Annotation",
                uri="http://example.org/StringAnnotation",
                superclass_uris=["http://example.org/CodingAnnotation"],
                restrictions=[SnapshotRestriction(
                    on_property_uri="http://example.org/codedValue",
                    restriction_type="allValuesFrom",
                    value_uri="http://www.w3.org/2001/XMLSchema#string",
                )],
            ),
        ],
    )
    pv = PublishedVersion(
        project_id=project.id, version="1.0", title="v1.0",
        snapshot=snap.model_dump(mode="json"),
        published_at=datetime.now(),
    )
    db_session.add(pv)
    await db_session.flush()

    result = await export_service.export_published_version(pv, "turtle")
    g = Graph()
    g.parse(data=result, format="turtle")

    class_uri = URIRef("http://example.org/StringAnnotation")
    subclass_objects = list(g.objects(class_uri, RDFS.subClassOf))

    # Should have 2 subClassOf: one URIRef (CodingAnnotation) + one BNode (restriction)
    uriref_supers = [o for o in subclass_objects if isinstance(o, URIRef)]
    bnodes = [o for o in subclass_objects if isinstance(o, BNode)]
    assert len(uriref_supers) == 1
    assert str(uriref_supers[0]) == "http://example.org/CodingAnnotation"
    assert len(bnodes) == 1

    bnode = bnodes[0]
    assert (bnode, RDF.type, OWL.Restriction) in g
    assert (bnode, OWL.onProperty, URIRef("http://example.org/codedValue")) in g
    assert (bnode, OWL.allValuesFrom, URIRef("http://www.w3.org/2001/XMLSchema#string")) in g


@pytest.mark.asyncio
async def test_export_concept_dual_typing(
    db_session: AsyncSession,
    export_service: SKOSExportService,
    project: Project,
) -> None:
    """Concepts with concept_type_uris should get additional rdf:type triples."""
    from rdflib import URIRef

    concept_id = uuid4()
    snap = SnapshotVocabulary.model_construct(
        project=SnapshotProjectMetadata.model_construct(
            id=project.id,
            name="Test",
            namespace="http://example.org/",
        ),
        concept_schemes=[
            SnapshotScheme.model_construct(
                id=uuid4(),
                title="Education Levels",
                uri="http://example.org/EducationLevelScheme",
                concepts=[
                    SnapshotConcept.model_construct(
                        id=concept_id,
                        pref_label="Primary",
                        identifier="Primary",
                        uri="http://example.org/Primary",
                        alt_labels=[],
                        broader_ids=[],
                        related_ids=[],
                        concept_type_uris=["http://example.org/EducationLevelConcept"],
                    ),
                ],
            )
        ],
        properties=[],
        classes=[],
    )
    pv = PublishedVersion(
        project_id=project.id, version="1.0", title="v1.0",
        snapshot=snap.model_dump(mode="json"),
        published_at=datetime.now(),
    )
    db_session.add(pv)
    await db_session.flush()

    result = await export_service.export_published_version(pv, "turtle")
    g = Graph()
    g.parse(data=result, format="turtle")

    concept_uri = URIRef("http://example.org/Primary")
    types = set(g.objects(concept_uri, RDF.type))
    assert SKOS.Concept in types
    assert URIRef("http://example.org/EducationLevelConcept") in types
