from functools import lru_cache

from pinecone import EmbedQuery, Pinecone

from app.config import settings
from app.retrieval.filters import is_applicable


RETURNED_FIELDS = [
    "title",
    "chunk_text",
    "document_type",
    "source_id",
    "product",
    "version",
    "region",
    "environment",
    "feature_flag",
    "status",
    "published_at",
    "severity",
]


class PineconeVectorStore:

    def __init__(self):
        self._index = None

    @property
    def index(self):
        # Connect on first use so importing the agent doesn't need the network.
        if self._index is None:
            client = Pinecone(api_key=settings.PINECONE_API_KEY)
            self._index = client.Index(host=settings.PINECONE_HOST)
        return self._index

    def semantic_search(
        self,
        query: str,
        top_k: int = 5,
        document_types: list[str] | None = None,
    ) -> list[dict]:

        search_args = {
            "namespace": settings.PINECONE_NAMESPACE,
            "top_k": top_k,
            "score_by": [EmbedQuery(field="chunk_text", query=query)],
            "include_fields": RETURNED_FIELDS,
        }

        # Filter by type inside Pinecone. Filtering afterwards let tickets
        # and defects crowd documentation out of the top results.
        if document_types:
            search_args["filter"] = {
                "document_type": {"$in": document_types}
            }

        response = self.index.documents.search(**search_args)

        results = []
        for match in response.matches:
            item = {"id": match.id, "score": match.score}
            for field in RETURNED_FIELDS:
                item[field] = match.get(field)
            results.append(item)

        return results

    def search_applicable_evidence(
        self,
        query: str,
        customer_context: dict,
        top_k: int = 10,
        document_types: list[str] | None = None,
    ) -> list[dict]:
        # Similar text isn't enough: the evidence also has to match the
        # customer's region, environment, version and feature flags.
        candidates = self.semantic_search(
            query=query,
            top_k=top_k,
            document_types=document_types,
        )

        return [
            evidence for evidence in candidates
            if is_applicable(evidence, customer_context)
        ]


@lru_cache(maxsize=1)
def get_vector_store() -> PineconeVectorStore:
    return PineconeVectorStore()


if __name__ == "__main__":
    customer = {
        "region": "UK",
        "environment": "production",
        "products": ["Northstar Checkout"],
        "api_versions": {"Northstar Checkout": "3.8.2"},
        "feature_flags": ["gift_card_v2"],
    }

    results = get_vector_store().search_applicable_evidence(
        query="Checkout returns HTTP 500 when applying discounts",
        customer_context=customer,
    )

    for result in results:
        print(result["source_id"], round(result["score"], 3), result["title"])
