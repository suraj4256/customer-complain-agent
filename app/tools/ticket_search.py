from app.retrieval.vector_store import get_vector_store


class TicketSearchTool:
    """Past support tickets with similar symptoms and their resolutions."""

    document_types = ["support_ticket"]

    def search(self, query: str, customer_context: dict,
               top_k: int = 5) -> list[dict]:
        return get_vector_store().search_applicable_evidence(
            query=query,
            customer_context=customer_context,
            top_k=top_k,
            document_types=self.document_types,
        )
