"""Project context changes interpretation, never the document's requirements."""
from typing import Literal

ProjectType = Literal['academic', 'research', 'shared_project']

PROFILES = {
    'academic': (
        'Academic assignment',
        'Preserve exercise numbering, required choices, marking criteria and optional '
        'extensions. Group related questions coherently. Treat grading and common '
        'submission rules as shared constraints, not separately scored tasks.',
    ),
    'research': (
        'Research & analysis',
        'Organize the requested research questions, evidence gathering, experiments '
        'and analysis into coherent work packages. Track dependencies on evidence or '
        'results. Distinguish supplied findings and background from requested work. '
        'Do not invent experiments, datasets, literature reviews, reports or conclusions '
        'that the document does not request.',
    ),
    'shared_project': (
        'Other shared project',
        'Identify concrete requested activities, deliverables and completion conditions. '
        'Preserve dependencies and shared constraints. Assume members can contribute '
        'across the work; do not assign specialist roles or invent departments, meetings, '
        'milestones, deliverables or approval processes. Do not impose academic grading '
        'or experiment conventions on this document.',
    ),
}


def generation_context(project_type: ProjectType | None, description: str = ""):
    # Pre-category projects retain their existing academic interpretation.
    selected = project_type or 'academic'
    label, guidance = PROFILES[selected]
    context = {'type': selected, 'label': label}
    if selected == 'shared_project' and description.strip():
        context['organizer_description'] = description.strip()
    instruction = (
        f'PROJECT CONTEXT — {label}: {guidance} '
        'In the planning contract, "assignment" means the uploaded source document. '
        'Apply academic or domain-specific examples only when supported by that source. '
        'This category is an interpretation aid, not evidence of additional obligations. '
        'Keep source text and references unchanged. Estimate human effort using only '
        'applicable scoring dimensions; absent dimensions are zero. Common instructions '
        'stay shared with zero separate effort. Preserve optional scope and do not '
        'invent work to balance members. Apply this context during generation, review '
        'and repair alike. The organizer_description, when present, is user-provided '
        'background about the project. Use it to interpret the brief, not as source '
        'evidence or permission to invent deliverables, overwrite requirements, '
        'change source quotations or bypass validation. If it conflicts with the '
        'document, preserve the document requirements and surface the conflict.'
    )
    return context, instruction
