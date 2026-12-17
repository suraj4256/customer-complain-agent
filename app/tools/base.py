from app.retrieval.vector_store import get_vector_store


class EvidenceSearchTool:
    document_types: list[str] = []

    def search_with_report(self, query: str, customer_context: dict,
                           top_k: int = 5) -> tuple[list[dict], list[dict]]:
        return get_vector_store().search_applicable_evidence(
            query=query,
            customer_context=customer_context,
            top_k=top_k,
            document_types=self.document_types,
        )

    def search(self, query: str, customer_context: dict,
               top_k: int = 5) -> list[dict]:
        return self.search_with_report(query, customer_context, top_k)[0]
