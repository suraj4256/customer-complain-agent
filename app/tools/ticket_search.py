from app.tools.base import EvidenceSearchTool


class TicketSearchTool(EvidenceSearchTool):
    """Past support tickets with similar symptoms and their resolutions."""

    document_types = ["support_ticket"]
