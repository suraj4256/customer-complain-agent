from app.tools.base import EvidenceSearchTool


class DefectSearchTool(EvidenceSearchTool):
    """Confirmed product defects, including workarounds and planned fixes."""

    document_types = ["known_defect"]
