from app.retrieval.vector_store import get_vector_store


class DocumentSearchTool:
    """Product documentation and release notes."""

    document_types = ["product_documentation", "release_note"]

    def search(self, query: str, customer_context: dict,
               top_k: int = 5) -> list[dict]:
        return get_vector_store().search_applicable_evidence(
            query=query,
            customer_context=customer_context,
            top_k=top_k,
            document_types=self.document_types,
        )
