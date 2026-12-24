import type { CandidateProfile, JobSummary, StructuredResume } from './types';
import { normalizeTargetRole } from './targetRole';
import { uniqueValues } from './utils';

type CandidateBuilderInput = {
  targetRole: string;
  structuredResume: StructuredResume;
  resumeText: string;
  skills?: string[];
};

type ManualCandidateBuilderInput = {
  targetRole: string;
  summary: string;
  projectsText: string;
  resumeText: string;
  skills: string[];
};

function parseManualProjects(projectsText: string) {
  return uniqueValues(projectsText.split('\n'));
}

function structuredExperienceItems(structuredResume: StructuredResume) {
  return uniqueValues([
    ...(structuredResume.projects ?? []),
    ...(structuredResume.experience ?? []),
    ...(structuredResume.internships ?? []),
  ]);
}

export function buildCandidateProfile({
  targetRole,
  structuredResume,
  resumeText,
  skills,
}: CandidateBuilderInput): CandidateProfile {
  const mergedSkills = uniqueValues(skills?.length ? skills : structuredResume.skills);
  const summary = structuredResume.summary || resumeText.split(/\n+/).slice(0, 2).join(' ');

  return {
    name: '同学',
    targetRole: normalizeTargetRole(targetRole),
    education: structuredResume.education[0] ?? undefined,
    experienceLevel: structuredExperienceItems(structuredResume).length ? '有项目经验' : undefined,
    summary,
    skills: mergedSkills,
    projects: structuredExperienceItems(structuredResume),
  };
}

export function buildResumeText(extractedText: string, structuredResume: StructuredResume) {
  if (extractedText.trim()) {
    return extractedText;
  }

  return [
    structuredResume.headline,
    structuredResume.summary,
    ...(structuredResume.education ?? []),
    ...(structuredResume.projects ?? []),
    ...(structuredResume.experience ?? []),
    ...(structuredResume.internships ?? []),
  ]
    .filter(Boolean)
    .join('\n');
}

export function buildManualCandidateProfile({
  targetRole,
  summary,
  projectsText,
  resumeText,
  skills,
}: ManualCandidateBuilderInput): CandidateProfile {
  const projects = parseManualProjects(projectsText);
  const normalizedSummary = summary.trim() || resumeText.split(/\n+/).slice(0, 2).join(' ').trim();

  return {
    name: '同学',
    targetRole: normalizeTargetRole(targetRole),
    experienceLevel: projects.length ? '有项目经验' : undefined,
    summary: normalizedSummary,
    skills: uniqueValues(skills),
    projects,
  };
}

export function buildManualResumeText(summary: string, projectsText: string, resumeText: string) {
  if (resumeText.trim()) {
    return resumeText.trim();
  }

  return [summary.trim(), ...parseManualProjects(projectsText)].filter(Boolean).join('\n');
}

export function getRoleOptions(jobs: JobSummary[]) {
  return uniqueValues(jobs.map((job) => job.title)).sort((left, right) => left.localeCompare(right, 'zh-CN'));
}

export function getSkillOptions(jobs: JobSummary[], targetRole?: string) {
  const source = targetRole ? jobs.filter((job) => job.title === targetRole) : jobs;
  return uniqueValues(source.flatMap((job) => [...job.skills, ...job.tags])).sort((left, right) =>
    left.localeCompare(right, 'zh-CN'),
  );
}

export function getCompanyOptions(jobs: JobSummary[], targetRole?: string) {
  const source = targetRole ? jobs.filter((job) => job.title === targetRole) : jobs;
  return uniqueValues(source.map((job) => job.company)).sort((left, right) => left.localeCompare(right, 'zh-CN'));
}

function roleMatchesJob(targetRole: string, job: JobSummary): boolean {
  const needle = normalizeTargetRole(targetRole).trim().toLowerCase();
  if (!needle) {
    return true;
  }
  const haystack = `${job.title} ${job.jobType} ${job.tags.join(' ')} ${job.company}`.toLowerCase();
  if (haystack.includes(needle)) {
    return true;
  }
  return needle
    .split(/[\s/、,，]+/)
    .filter((token) => token.length >= 2)
    .some((token) => haystack.includes(token));
}

export function getJobOptions(jobs: JobSummary[], targetRole?: string) {
  const source = targetRole ? jobs.filter((job) => roleMatchesJob(targetRole, job)) : jobs;
  return source.map((job) => ({
    value: job.id,
    label: `${job.company} · ${job.title} · ${job.city}`,
  }));
}

export function findJobId(jobs: JobSummary[], targetRole: string, companyName?: string) {
  if (!targetRole) {
    return null;
  }

  const matchedJob = jobs.find((job) => job.title === targetRole && (!companyName || job.company === companyName));
  return matchedJob?.id ?? null;
}

export function combineResumeText(source: string, notes: string) {
  if (!source.trim()) return notes.trim();
  return notes.trim() ? source + '\n\n【用户补充】\n' + notes.trim() : source;
}
