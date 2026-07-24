import os
import sys
from reportlab.lib.pagesizes import letter
from reportlab.lib import colors
from reportlab.lib.units import inch
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.platypus import (
    SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, PageBreak, KeepTogether, HRFlowable
)
from reportlab.pdfgen import canvas

class NumberedCanvas(canvas.Canvas):
    def __init__(self, *args, **kwargs):
        super(NumberedCanvas, self).__init__(*args, **kwargs)
        self._saved_page_states = []

    def showPage(self):
        self._saved_page_states.append(dict(self.__dict__))
        self._startPage()

    def save(self):
        num_pages = len(self._saved_page_states)
        for state in self._saved_page_states:
            self.__dict__.update(state)
            self.draw_header_footer(num_pages)
            super(NumberedCanvas, self).showPage()
        super(NumberedCanvas, self).save()

    def draw_header_footer(self, page_count):
        self.saveState()
        self.setFont("Helvetica", 9)
        self.setFillColor(colors.HexColor("#64748B"))
        
        # Header (Only on page 2 and later)
        if self._pageNumber > 1:
            self.drawString(54, letter[1] - 36, "Open Knowledge Format (OKF) vs. RAG — Comprehensive Guide")
            self.setStrokeColor(colors.HexColor("#E2E8F0"))
            self.setLineWidth(0.5)
            self.line(54, letter[1] - 42, letter[0] - 54, letter[1] - 42)
            
        # Footer (On all pages)
        self.setStrokeColor(colors.HexColor("#E2E8F0"))
        self.setLineWidth(0.5)
        self.line(54, 45, letter[0] - 54, 45)
        
        page_text = f"Page {self._pageNumber} of {page_count}"
        self.drawRightString(letter[0] - 54, 30, page_text)
        self.drawString(54, 30, "Technical Whitepaper & Decision Guide | July 2026")
        self.restoreState()

def create_pdf(output_path):
    doc = SimpleDocTemplate(
        output_path,
        pagesize=letter,
        rightMargin=54,
        leftMargin=54,
        topMargin=54,
        bottomMargin=54
    )
    
    styles = getSampleStyleSheet()
    
    # Custom Palette
    c_primary = colors.HexColor("#1E293B")     # Dark Slate
    c_secondary = colors.HexColor("#2563EB")   # Royal Blue
    c_accent = colors.HexColor("#0D9488")      # Teal
    c_text = colors.HexColor("#334155")        # Slate Text
    c_bg_light = colors.HexColor("#F8FAFC")    # Very Light Gray Blue
    c_border = colors.HexColor("#CBD5E1")      # Border Gray
    
    # Custom Typography Styles
    styles.add(ParagraphStyle(
        name='DocTitle',
        fontName='Helvetica-Bold',
        fontSize=24,
        leading=28,
        textColor=c_primary,
        spaceAfter=6
    ))
    styles.add(ParagraphStyle(
        name='DocSubtitle',
        fontName='Helvetica',
        fontSize=13,
        leading=16,
        textColor=c_secondary,
        spaceAfter=15
    ))
    styles.add(ParagraphStyle(
        name='MetaText',
        fontName='Helvetica-Oblique',
        fontSize=9,
        leading=12,
        textColor=colors.HexColor("#64748B"),
        spaceAfter=20
    ))
    styles.add(ParagraphStyle(
        name='SectionHeader',
        fontName='Helvetica-Bold',
        fontSize=16,
        leading=20,
        textColor=c_primary,
        spaceBefore=16,
        spaceAfter=8,
        keepWithNext=True
    ))
    styles.add(ParagraphStyle(
        name='SubSectionHeader',
        fontName='Helvetica-Bold',
        fontSize=12,
        leading=16,
        textColor=c_secondary,
        spaceBefore=12,
        spaceAfter=6,
        keepWithNext=True
    ))
    styles.add(ParagraphStyle(
        name='BodyCustom',
        fontName='Helvetica',
        fontSize=10,
        leading=14.5,
        textColor=c_text,
        spaceAfter=10
    ))
    styles.add(ParagraphStyle(
        name='BulletCustom',
        fontName='Helvetica',
        fontSize=10,
        leading=14,
        textColor=c_text,
        leftIndent=15,
        firstLineIndent=-10,
        spaceAfter=6
    ))
    styles.add(ParagraphStyle(
        name='CalloutText',
        fontName='Helvetica',
        fontSize=9.5,
        leading=14,
        textColor=colors.HexColor("#1e3a8a"),
        spaceAfter=0
    ))
    styles.add(ParagraphStyle(
        name='TableHeader',
        fontName='Helvetica-Bold',
        fontSize=9.5,
        leading=12,
        textColor=colors.white,
        alignment=0
    ))
    styles.add(ParagraphStyle(
        name='TableCell',
        fontName='Helvetica',
        fontSize=8.5,
        leading=11.5,
        textColor=c_text,
        alignment=0
    ))
    styles.add(ParagraphStyle(
        name='TableCellBold',
        fontName='Helvetica-Bold',
        fontSize=8.5,
        leading=11.5,
        textColor=c_primary,
        alignment=0
    ))

    story = []
    
    # Title & Header
    story.append(Paragraph("Open Knowledge Format (OKF) vs. RAG", styles['DocTitle']))
    story.append(Paragraph("Architectural Breakdown, Efficiency Analysis, and Strategic Decision Guide", styles['DocSubtitle']))
    story.append(Paragraph("Published: July 2026 &nbsp;|&nbsp; Target Audience: AI Architects, Engineers, and Technical Leaders", styles['MetaText']))
    story.append(HRFlowable(width="100%", thickness=2, color=c_secondary, spaceAfter=15))
    
    # Executive Summary Callout Box
    summary_text = (
        "<b>Executive Summary:</b> As Large Language Models (LLMs) transition from conversational assistants to autonomous production agents, the industry faces acute <b>context fragmentation</b>. While <b>Retrieval-Augmented Generation (RAG)</b> has served as the foundational paradigm for grounding AI in unstructured corpora via vector similarity, Google Cloud introduced the <b>Open Knowledge Format (OKF)</b> in June 2026 to standardize structured, deterministic knowledge navigation. This guide provides an exhaustive architectural comparison, performance breakdown, and decision matrix to help organizations optimize AI memory, reduce latency, and eliminate hallucinations."
    )
    summary_table = Table(
        [[Paragraph(summary_text, styles['CalloutText'])]],
        colWidths=[letter[0] - 108]
    )
    summary_table.setStyle(TableStyle([
        ('BACKGROUND', (0,0), (-1,-1), colors.HexColor("#EFF6FF")),
        ('BORDER', (0,0), (-1,-1), 1, colors.HexColor("#BFDBFE")),
        ('TOPPADDING', (0,0), (-1,-1), 12),
        ('BOTTOMPADDING', (0,0), (-1,-1), 12),
        ('LEFTPADDING', (0,0), (-1,-1), 14),
        ('RIGHTPADDING', (0,0), (-1,-1), 14),
    ]))
    story.append(summary_table)
    story.append(Spacer(1, 15))
    
    # Section 1: RAG Deep Dive
    story.append(Paragraph("1. Deep Dive: Retrieval-Augmented Generation (RAG)", styles['SectionHeader']))
    story.append(Paragraph(
        "RAG is a probabilistic retrieval framework designed to ground LLM responses by fetching relevant excerpts from external data stores dynamically during inference. It treats knowledge retrieval as a mathematical similarity problem across dense high-dimensional vector spaces.",
        styles['BodyCustom']
    ))
    story.append(Paragraph("Core Architecture & Workflow:", styles['SubSectionHeader']))
    story.append(Paragraph("• <b>Ingestion & Chunking:</b> Raw unstructured documents (PDFs, HTML, emails) are segmented into smaller text passages (e.g., 512–1024 tokens) using sliding window or semantic splitters.", styles['BulletCustom']))
    story.append(Paragraph("• <b>Vector Embedding:</b> An embedding model transforms text chunks into dense numerical vectors stored in a specialized Vector Database (e.g., Pinecone, Milvus, Weaviate).", styles['BulletCustom']))
    story.append(Paragraph("• <b>Probabilistic Retrieval:</b> At query time, the user prompt is embedded and compared against stored vectors via Approximate Nearest Neighbors (ANN) using cosine similarity or Euclidean distance to retrieve top-K candidate chunks.", styles['BulletCustom']))
    story.append(Paragraph("• <b>In-Context Generation:</b> The retrieved chunks are appended to the system prompt to provide grounding for the final LLM response generation.", styles['BulletCustom']))
    
    story.append(Paragraph("Key Limitations & Bottlenecks:", styles['SubSectionHeader']))
    story.append(Paragraph("• <b>Semantic Noise & Hallucinations:</b> Because retrieval is probabilistic based on vector closeness, high cosine similarity does not guarantee factual correctness. Semantic overlap often pulls noisy or contradictory passages.", styles['BulletCustom']))
    story.append(Paragraph("• <b>High Compute & Latency Overhead:</b> Real-time embedding generation and vector database lookups add substantial latency (often 150–400ms+) and operational compute costs.", styles['BulletCustom']))
    story.append(Paragraph("• <b>Context Window Bloat:</b> Retrieving raw chunks often injects redundant boilerplate and irrelevant context, inflating token costs and degrading model attention (the 'lost-in-the-middle' phenomenon).", styles['BulletCustom']))
    story.append(Paragraph("• <b>Synchronization Drift:</b> Updating authoritative business rules requires re-chunking and re-embedding, leading to synchronization lag between source truth and vector indices.", styles['BulletCustom']))
    story.append(Spacer(1, 10))
    
    # Section 2: OKF Deep Dive
    story.append(Paragraph("2. Deep Dive: Open Knowledge Format (OKF)", styles['SectionHeader']))
    story.append(Paragraph(
        "Introduced by Google Cloud in June 2026, the Open Knowledge Format (OKF) is an open, vendor-neutral specification that formalizes the 'LLM-wiki' pattern. Rather than relying on vector guessing, OKF establishes a structured, deterministic knowledge graph composed entirely of human- and machine-readable text files.",
        styles['BodyCustom']
    ))
    story.append(Paragraph("Core Architecture & Workflow:", styles['SubSectionHeader']))
    story.append(Paragraph("• <b>Markdown + YAML Frontmatter:</b> Knowledge is structured as a directory tree of standard `.md` files. Each file begins with standardized YAML metadata specifying unique entity IDs, schema types, tags, and canonical ownership.", styles['BulletCustom']))
    story.append(Paragraph("• <b>Deterministic File-Path Addressing:</b> Concepts (e.g., API schemas, metric definitions, operational runbooks) live at explicit file paths (`/metrics/arr_definition.md`), acting as authoritative, immutable URIs.", styles['BulletCustom']))
    story.append(Paragraph("• <b>Traversable Hyperlink Graph:</b> Instead of semantic search, concepts link explicitly to related nodes using standard Markdown links (`[Related Policy](../policies/refunds.md)`). AI agents navigate this graph deterministically step-by-step.", styles['BulletCustom']))
    story.append(Paragraph("• <b>Git-Native Versioning:</b> Knowledge bundles are managed inside Git repositories, enabling standard pull requests, code reviews, diff checks, and complete audit trails without proprietary database synchronization.", styles['BulletCustom']))
    
    story.append(Paragraph("Key Advantages over Traditional RAG:", styles['SubSectionHeader']))
    story.append(Paragraph("• <b>Zero-Embedding Latency:</b> Direct path lookup and graph traversal eliminate vector embedding delays, providing instant access to authoritative definitions.", styles['BulletCustom']))
    story.append(Paragraph("• <b>100% Factual Determinism:</b> Agents retrieve exact, curated canonical truth without semantic approximation errors or noisy nearest-neighbor candidates.", styles['BulletCustom']))
    story.append(Paragraph("• <b>Maximum Token Efficiency:</b> Pre-curated concept summaries deliver dense, high-signal information without surrounding document boilerplate.", styles['BulletCustom']))
    story.append(Spacer(1, 15))
    
    # Section 3: Comprehensive Comparison Table
    story.append(KeepTogether([
        Paragraph("3. Exhaustive Feature Comparison: RAG vs. OKF", styles['SectionHeader']),
        Spacer(1, 5),
        Table([
            [Paragraph("Dimension", styles['TableHeader']), Paragraph("RAG (Retrieval-Augmented Gen)", styles['TableHeader']), Paragraph("OKF (Open Knowledge Format)", styles['TableHeader'])],
            [Paragraph("Primary Paradigm", styles['TableCellBold']), Paragraph("Probabilistic vector similarity retrieval across chunked data.", styles['TableCell']), Paragraph("Deterministic graph navigation via structured file bundles.", styles['TableCell'])],
            [Paragraph("Data Storage Format", styles['TableCellBold']), Paragraph("Dense numerical vectors stored in specialized vector databases.", styles['TableCell']), Paragraph("Vendor-neutral Markdown files with structured YAML frontmatter.", styles['TableCell'])],
            [Paragraph("Retrieval Mechanism", styles['TableCellBold']), Paragraph("Cosine / Euclidean distance search via vector embeddings.", styles['TableCell']), Paragraph("Explicit file-path addressing and graph link traversal.", styles['TableCell'])],
            [Paragraph("Latency & Compute", styles['TableCellBold']), Paragraph("High overhead (embedding generation + ANN vector search).", styles['TableCell']), Paragraph("Near-zero overhead (direct filesystem or Git-based text fetch).", styles['TableCell'])],
            [Paragraph("Token Efficiency", styles['TableCellBold']), Paragraph("Moderate to Low (chunks include irrelevant boilerplate/noise).", styles['TableCell']), Paragraph("Extremely High (curated, dense concept summaries without noise).", styles['TableCell'])],
            [Paragraph("Hallucination Risk", styles['TableCellBold']), Paragraph("Moderate (semantic similarity often retrieves plausible but incorrect chunks).", styles['TableCell']), Paragraph("Near Zero (fetches canonical, authoritative truth directly).", styles['TableCell'])],
            [Paragraph("Maintenance & Audit", styles['TableCellBold']), Paragraph("Complex re-indexing pipelines; difficult to audit vector spaces.", styles['TableCell']), Paragraph("Native Git workflows (pull requests, commit history, diff audits).", styles['TableCell'])],
            [Paragraph("Ideal Target Data", styles['TableCellBold']), Paragraph("Vast, dynamic, unstructured corpora (emails, support tickets, PDFs).", styles['TableCell']), Paragraph("Curated, authoritative business logic (APIs, metrics, runbooks).", styles['TableCell'])]
        ], colWidths=[100, 195, 195], style=[
            ('BACKGROUND', (0,0), (-1,0), c_primary),
            ('ALIGN', (0,0), (-1,-1), 'LEFT'),
            ('VALIGN', (0,0), (-1,-1), 'TOP'),
            ('GRID', (0,0), (-1,-1), 0.5, c_border),
            ('BACKGROUND', (0,1), (-1,1), c_bg_light),
            ('BACKGROUND', (0,3), (-1,3), c_bg_light),
            ('BACKGROUND', (0,5), (-1,5), c_bg_light),
            ('BACKGROUND', (0,7), (-1,7), c_bg_light),
            ('TOPPADDING', (0,0), (-1,-1), 6),
            ('BOTTOMPADDING', (0,0), (-1,-1), 6),
            ('LEFTPADDING', (0,0), (-1,-1), 8),
            ('RIGHTPADDING', (0,0), (-1,-1), 8),
        ])
    ]))
    story.append(Spacer(1, 15))
    
    # Section 4: Efficiency Breakdown
    story.append(Paragraph("4. Detailed Efficiency Analysis: Which is More Efficient?", styles['SectionHeader']))
    story.append(Paragraph(
        "Efficiency cannot be measured by a single metric; it must be evaluated across compute performance, token consumption, operational costs, and engineering overhead.",
        styles['BodyCustom']
    ))
    
    story.append(Paragraph("A. Compute & Latency Efficiency &nbsp;→&nbsp; <font color='#0D9488'><b>Winner: OKF</b></font>", styles['SubSectionHeader']))
    story.append(Paragraph("In traditional RAG systems, every user query requires forwarding text through a dedicated embedding model (e.g., `text-embedding-3-large`) followed by vector database network hops and distance calculations. OKF eliminates this entire compute path. Because agents navigate directly to specific concept files or traverse explicit URLs/paths, query latency drops from hundreds of milliseconds to near instantaneous local or API reads.", styles['BodyCustom']))
    
    story.append(Paragraph("B. Token & Context Window Efficiency &nbsp;→&nbsp; <font color='#0D9488'><b>Winner: OKF</b></font>", styles['SubSectionHeader']))
    story.append(Paragraph("RAG relies on fixed-size chunks that inevitably capture irrelevant surrounding text or slice concepts in half. To compensate, engineers often retrieve 5–10 chunks, consuming 3,000–6,000 tokens per prompt. In contrast, OKF files are structured specifically for LLM ingestion—dense, concise, and focused. Retrieving an OKF node injects pure, high-density knowledge into the context window, reducing token usage by up to 60–80% for factual queries.", styles['BodyCustom']))
    
    story.append(Paragraph("C. Infrastructure & Operational Cost &nbsp;→&nbsp; <font color='#0D9488'><b>Winner: OKF</b></font>", styles['SubSectionHeader']))
    story.append(Paragraph("Running production RAG requires maintaining high-memory vector databases, vector indexing pipelines, and continuous data ingestion workers. OKF bundles are simple text files hosted inside existing Git repositories, object storage buckets, or standard file servers, requiring zero specialized vector infrastructure.", styles['BodyCustom']))
    
    story.append(Paragraph("D. Setup & Ingestion Engineering &nbsp;→&nbsp; <font color='#2563EB'><b>Winner: RAG</b></font>", styles['SubSectionHeader']))
    story.append(Paragraph("Where RAG shines is ingestion speed. If an organization needs to make 10,000 historical PDF reports or years of Slack archives searchable by tomorrow, RAG can ingest and chunk them automatically in hours. OKF requires deliberate human or automated curation to synthesize raw documents into structured Markdown bundles. Therefore, RAG is far more efficient for rapid, zero-curation ingestion of unstructured long-tail data.", styles['BodyCustom']))
    story.append(Spacer(1, 10))
    
    # Section 5: Strategic Decision Guide
    story.append(Paragraph("5. Strategic Decision Guide: When to Use What?", styles['SectionHeader']))
    story.append(Paragraph(
        "Selecting between OKF and RAG requires analyzing the nature of your underlying data and the tolerance for error in your AI application.",
        styles['BodyCustom']
    ))
    
    story.append(Paragraph("When to Deploy OKF (Open Knowledge Format):", styles['SubSectionHeader']))
    story.append(Paragraph("• <b>Canonical Business Logic & Definitions:</b> Core organizational metrics (e.g., how Annual Recurring Revenue or Churn is calculated across departments).", styles['BulletCustom']))
    story.append(Paragraph("• <b>API Contracts & Technical Specifications:</b> OpenAPI/Swagger endpoints, database schemas, and microservice integration rules where exact syntax is critical.", styles['BulletCustom']))
    story.append(Paragraph("• <b>Mission-Critical Operational Runbooks:</b> Incident response steps, security protocols, and compliance procedures where a hallucination could cause catastrophic failure.", styles['BulletCustom']))
    story.append(Paragraph("• <b>Multi-Agent Navigation Systems:</b> When autonomous agent swarms need to traverse explicit dependencies and structured tool definitions reliably.", styles['BulletCustom']))
    
    story.append(Paragraph("When to Deploy RAG (Retrieval-Augmented Generation):", styles['SubSectionHeader']))
    story.append(Paragraph("• <b>Large-Scale Unstructured Archives:</b> Millions of customer support tickets, email threads, chat logs, and legacy PDF documents.", styles['BulletCustom']))
    story.append(Paragraph("• <b>Exploratory & Open-Ended Research:</b> Broad semantic queries where the user is looking for general themes, patterns, or discovery across diverse sources (`Find mentions of customer dissatisfaction regarding shipping`).", styles['BulletCustom']))
    story.append(Paragraph("• <b>Dynamic & Real-Time Data Streams:</b> Fast-changing news feeds, real-time transaction logs, or social media mentions where formal curation is impossible.", styles['BulletCustom']))
    story.append(Spacer(1, 15))
    
    # Section 6: Hybrid Architecture
    story.append(KeepTogether([
        Paragraph("6. Production Best Practice: The Hybrid Architecture", styles['SectionHeader']),
        Paragraph(
            "In modern enterprise architectures, AI leaders do not treat OKF and RAG as mutually exclusive competitors. Instead, best-in-class agentic systems combine them into a unified <b>Hybrid Knowledge Stack</b> that pairs the precision of OKF with the reach of RAG.",
            styles['BodyCustom']
        ),
        Spacer(1, 5),
        Table([
            [Paragraph("<b>Query Intake & Intelligent Routing Layer</b><br/><font color='#64748B'>Agent evaluates query intent and exactness requirements before retrieval</font>", styles['TableCell'])]
        ], colWidths=[letter[0] - 108], style=[
            ('BACKGROUND', (0,0), (-1,-1), colors.HexColor("#F1F5F9")),
            ('BORDER', (0,0), (-1,-1), 1, colors.HexColor("#94A3B8")),
            ('ALIGN', (0,0), (-1,-1), 'CENTER'),
            ('TOPPADDING', (0,0), (-1,-1), 8),
            ('BOTTOMPADDING', (0,0), (-1,-1), 8),
        ]),
        Spacer(1, 6),
        Table([
            [
                Paragraph("<b>Path A: Canonical Query</b><br/>User asks about official metrics, APIs, policies, or system runbooks.<br/><br/><b>Action:</b> Router directs query to <b>OKF Knowledge Graph</b> for exact deterministic traversal.", styles['TableCell']),
                Paragraph("<b>Path B: Exploratory Query</b><br/>User asks broad, historical, or unstructured discovery questions.<br/><br/><b>Action:</b> Router directs query to <b>RAG Vector Index</b> for semantic top-K similarity search.", styles['TableCell'])
            ]
        ], colWidths=[(letter[0] - 116)/2, (letter[0] - 116)/2], style=[
            ('BACKGROUND', (0,0), (0,0), colors.HexColor("#ECFDF5")),
            ('BORDER', (0,0), (0,0), 1, colors.HexColor("#6EE7B7")),
            ('BACKGROUND', (1,0), (1,0), colors.HexColor("#EFF6FF")),
            ('BORDER', (1,0), (1,0), 1, colors.HexColor("#93C5FD")),
            ('TOPPADDING', (0,0), (-1,-1), 10),
            ('BOTTOMPADDING', (0,0), (-1,-1), 10),
            ('LEFTPADDING', (0,0), (-1,-1), 10),
            ('RIGHTPADDING', (0,0), (-1,-1), 10),
        ]),
        Spacer(1, 10),
        Paragraph("<b>Summary Recommendation:</b> Build your core foundation with OKF for all 'known-knowns' and high-value canonical knowledge. Layer RAG on top as a broad catch-all engine for unstructured discovery. This hybrid stack achieves maximum accuracy, minimal latency, and optimal cost efficiency.", styles['BodyCustom'])
    ]))

    doc.build(story, canvasmaker=NumberedCanvas)
    print(f"PDF successfully created at: {output_path}")

if __name__ == '__main__':
    # Save to user workspace and also copy to artifact folder if provided
    workspace_path = os.path.join(r"d:\New folder", "OKF_vs_RAG_Comprehensive_Guide.pdf")
    create_pdf(workspace_path)
    
    # Also save to artifact directory if possible
    artifact_dir = r"C:\Users\yadav\.gemini\antigravity-ide\brain\0e330e2a-2583-40ef-87ca-2e23e81c651a"
    if os.path.exists(artifact_dir):
        artifact_path = os.path.join(artifact_dir, "OKF_vs_RAG_Comprehensive_Guide.pdf")
        create_pdf(artifact_path)
        print(f"Artifact PDF also created at: {artifact_path}")
