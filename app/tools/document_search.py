from app.tools.base import EvidenceSearchTool


class DocumentSearchTool(EvidenceSearchTool):
    """Product documentation and release notes."""

    document_types = ["product_documentation", "release_note"]
