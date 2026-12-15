"""JSON-LD @context generation service."""

import logging
from operator import attrgetter

from taxonomy_builder.config import settings
from taxonomy_builder.schemas.snapshot import SnapshotVocabulary
from taxonomy_builder.schemas.validators import uri_local_name

logger = logging.getLogger(__name__)


class ContextGenerationService:
    """Service for generating JSON-LD @context documents from vocabulary snapshots.

    The generated context enables consumers to expand compact URIs
    (e.g. ``esea:C00008``) and unprefixed terms (e.g. ``Investigation``)
    back to their full URIs.
    """

    def generate(self, snapshot: SnapshotVocabulary) -> dict:
        """Build a JSON-LD @context from a vocabulary snapshot."""
        project_namespace = snapshot.project.normalized_namespace
        prefixes = dict(snapshot.project.namespace_prefixes)

        # Build reverse lookup: namespace URL → prefix name (longest namespace
        # first so that more-specific namespaces match before shorter ones).
        namespace_to_prefix: dict[str, str] = dict(
            sorted(
                ((namespace, prefix) for prefix, namespace in prefixes.items()),
                key=lambda item: len(item[0]),
                reverse=True,
            )
        )

        context: dict[str, object] = {}

        # 1. @vocab — unprefixed terms resolve to the project namespace
        context["@vocab"] = project_namespace

        # 2. Namespace prefix mappings
        # Skip empty-string keys: Turtle allows `@prefix : <ns>` which
        # produces an empty prefix after import — invalid as a JSON-LD term.
        for prefix, namespace in sorted(prefixes.items()):
            if prefix:
                context[prefix] = namespace

        # Reserve prefix names so local names can't overwrite them.
        used_terms: dict[str, str] = {prefix: prefix for prefix in prefixes}

        def claim_unprefixed_term(local_name: str, uri: str) -> bool:
            if not uri.startswith((project_namespace, settings.evrepo_namespace)):
                return False
            if used_terms.setdefault(local_name, uri) == uri:
                return True
            logger.warning(
                "Context term collision: %s not given unprefixed term %r", uri, local_name
            )
            return False

        # 3. Class term mappings, oldest (UUIDv7) first so it keeps a shared local name
        for snapshot_class in sorted(snapshot.classes, key=attrgetter("id")):
            local_name = uri_local_name(snapshot_class.uri)
            if not local_name:
                continue
            compact = self._compact_uri(snapshot_class.uri, namespace_to_prefix)
            if claim_unprefixed_term(local_name, snapshot_class.uri):
                context[local_name] = compact
            else:
                # Not by full URI: a full-URI key whose value is a CURIE sends
                # rdflib's JSON-LD parser into infinite recursion.
                context[compact] = compact

        # 4. Property term mappings
        for prop in sorted(snapshot.properties, key=attrgetter("id")):
            local_name = uri_local_name(prop.uri)
            if not local_name:
                continue

            compact = self._compact_uri(prop.uri, namespace_to_prefix)
            annotations: dict[str, str] = {}

            if prop.property_type == "object" or (
                prop.range_scheme_id is not None or prop.range_class is not None
            ):
                annotations["@type"] = "@id"
            elif prop.range_datatype:
                annotations["@type"] = prop.range_datatype

            if prop.cardinality == "multiple":
                annotations["@container"] = "@set"

            curie_entry = {"@id": compact, **annotations} if annotations else compact

            if not claim_unprefixed_term(local_name, prop.uri):
                context[compact] = curie_entry
            elif snapshot.project.in_namespace(prop.uri):
                # @vocab supplies the @id.
                if annotations:
                    context[local_name] = annotations
            else:
                context[local_name] = curie_entry
                if annotations:
                    # A CURIE key only picks up @type/@container from its own entry.
                    context[compact] = curie_entry

        # 5. Named individual aliases (e.g., CodingStatus values)
        for individual in snapshot.named_individuals:
            local_name = uri_local_name(individual.uri)
            if local_name and claim_unprefixed_term(local_name, individual.uri):
                context[local_name] = self._compact_uri(individual.uri, namespace_to_prefix)

        return {"@context": context}

    @staticmethod
    def _compact_uri(uri: str, namespace_to_prefix: dict[str, str]) -> str:
        """Compact a URI using known prefix mappings, or return the full URI."""
        for namespace, prefix in namespace_to_prefix.items():
            if uri.startswith(namespace):
                return f"{prefix}:{uri[len(namespace) :]}"
        return uri
