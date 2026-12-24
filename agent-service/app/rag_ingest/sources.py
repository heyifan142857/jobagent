from __future__ import annotations

from .common import IngestSpec, PreparedSource
from .github_sources import GitHubRepoSource, prepare_github_repo_source
from .huggingface_sources import DATASET_URL, load_interview_question_documents, prepare_interview_questions_source
from .markdown_loader import MarkdownSourceConfig, make_markdown_loader


def markdown_repo_spec(
    *,
    collection: str,
    description: str,
    topics: tuple[str, ...],
    source: str,
    repo: str,
    default_ref: str,
    license: str = "",
    include: tuple[str, ...] = (),
    exclude: tuple[str, ...] = (),
) -> IngestSpec:
    source_url = f"https://github.com/{repo}"
    return IngestSpec(
        collection=collection,
        description=description,
        topics=topics,
        source=source,
        source_type="github",
        source_url=source_url,
        license=license,
        default_ref=default_ref,
        prepare_source=prepare_github_repo_source(GitHubRepoSource(repo=repo, default_ref=default_ref)),
        load_documents=make_markdown_loader(
            MarkdownSourceConfig(
                collection=collection,
                source=source,
                source_url=source_url,
                include=include,
                exclude=exclude,
                topics=topics,
            )
        ),
    )


JAVAGUIDE = markdown_repo_spec(
    collection="javaguide",
    description="Java interview and backend engineering guide from JavaGuide.",
    topics=("Java", "backend", "interview", "database", "distributed systems", "system design"),
    source="Snailclimb/JavaGuide",
    repo="Snailclimb/JavaGuide",
    default_ref="main",
    license="Apache-2.0",
    include=(
        "README.md",
        "docs/ai/",
        "docs/ai-coding/",
        "docs/cs-basics/",
        "docs/database/",
        "docs/distributed-system/",
        "docs/high-availability/",
        "docs/high-performance/",
        "docs/interview-preparation/",
        "docs/java/",
        "docs/system-design/",
        "docs/tools/",
    ),
)


INTERVIEW_INTERNAL_REFERENCE = markdown_repo_spec(
    collection="interview_internal_reference",
    description="Chinese technical interview questions and answers from 0voice.",
    topics=("interview", "algorithms", "database", "Redis", "MongoDB", "system design"),
    source="0voice/interview_internal_reference",
    repo="0voice/interview_internal_reference",
    default_ref="master",
)


CODING_INTERVIEW_UNIVERSITY = markdown_repo_spec(
    collection="coding_interview_university",
    description="Computer science study plan for software engineering interviews.",
    topics=("computer science", "algorithms", "data structures", "interview", "study plan"),
    source="jwasham/coding-interview-university",
    repo="jwasham/coding-interview-university",
    default_ref="main",
    license="CC-BY-SA-4.0",
    include=(
        "README.md",
        "programming-language-resources.md",
        "translations/README-cn.md",
        "translations/README-tw.md",
        "translations/how-to.md",
    ),
)


CS_NOTES = markdown_repo_spec(
    collection="cs_notes",
    description="CS-Notes technical interview knowledge base, algorithms, Java, network, database, and OS notes.",
    topics=("CS basics", "Java", "algorithms", "network", "database", "operating system"),
    source="CyC2018/CS-Notes",
    repo="CyC2018/CS-Notes",
    default_ref="master",
    include=(
        "README.md",
        "docs/README.md",
        "notes/",
    ),
)


INTERVIEW_QUESTIONS = IngestSpec(
    collection="interview_questions",
    description="Structured interview question and answer dataset from Hugging Face.",
    topics=("interview", "questions", "Java", "difficulty levels"),
    source="juasdexter/interview_questions",
    source_type="huggingface_dataset",
    source_url="https://huggingface.co/datasets/juasdexter/interview_questions",
    license="Apache-2.0",
    default_ref="main",
    prepare_source=lambda args, tmp_dir, settings: PreparedSource(
        prepare_interview_questions_source(args, tmp_dir, settings),
        source_version=str(args.source_version or args.ref or "main"),
    ),
    load_documents=load_interview_question_documents,
    extra_metadata={"dataset_file": DATASET_URL},
)
