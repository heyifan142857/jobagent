import { type CitationSource } from '@/lib/types';
import { cn } from '@/lib/utils';

import { type HTMLAttributes, type ReactNode } from 'react';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { ExternalLink } from 'lucide-react';

function CitationMarker({ sourceId, sources }: { sourceId: number; sources: CitationSource[] }) {
  const source = sources.find((s) => s.id === sourceId);
  if (!source) {
    return <sup>[{sourceId}]</sup>;
  }
  const location = source.url || [source.collection, source.section].filter(Boolean).join(' / ') || source.kind || '';

  return (
    <sup className="citation-marker group relative inline-block">
      {source.url ? (
        <a
          href={source.url}
          target="_blank"
          rel="noreferrer"
          className="citation-link"
          onClick={(e) => {
            e.preventDefault();
            if (source.url) {
              window.open(source.url, '_blank', 'noopener,noreferrer');
            }
          }}
        >
          [{sourceId}]
        </a>
      ) : (
        <span className="citation-link">[{sourceId}]</span>
      )}
      <span className="citation-tooltip">
        <span className="citation-tooltip-title">{source.title}</span>
        {location ? <span className="citation-tooltip-url">{location}</span> : null}
        {source.snippet && <span className="citation-tooltip-snippet">{source.snippet}</span>}
      </span>
    </sup>
  );
}

export function AssistantMarkdown({
  content,
  sources,
  streaming = false,
}: {
  content: string;
  sources?: CitationSource[] | null;
  streaming?: boolean;
}) {
  const sourceItems = normalizeCitationSources(sources ?? []);
  const hasSources = sourceItems.length > 0;
  const renderedContent = hasSources ? normalizeCitationTokens(content, sourceItems) : content;
  const hasLinkedCitation = sourceItems.some(
    (source) => source.url && renderedContent.includes(`[${source.id}](#citation-${source.id})`),
  );
  const showSourceList = hasSources && !hasLinkedCitation;
  const markdownComponents = {
    a: ({ href, title, children }: { href?: string; title?: string; children?: ReactNode }) => {
      const citationId = parseCitationHref(href);
      if (citationId != null) {
        return <CitationMarker sourceId={citationId} sources={sourceItems} />;
      }
      return (
        <a href={href} title={title} target="_blank" rel="noreferrer" className="break-words [overflow-wrap:anywhere]">
          {children}
        </a>
      );
    },
    ...(hasSources
      ? {
          sup: ({ children, ...props }: HTMLAttributes<HTMLElement>) => {
            const text = extractReactText(children);
            const match = text.match(/^\[\^(\d+)\]$/);
            if (match) {
              return <CitationMarker sourceId={parseInt(match[1], 10)} sources={sourceItems} />;
            }
            return <sup {...props}>{children}</sup>;
          },
        }
      : {}),
  };

  return (
    <div
      className={cn(
        'chat-markdown min-w-0 max-w-full overflow-hidden break-words [overflow-wrap:anywhere]',
        streaming && 'is-streaming',
      )}
    >
      <Markdown remarkPlugins={[remarkGfm]} components={markdownComponents}>
        {renderedContent}
      </Markdown>
      {showSourceList ? <CitationSourcesList sources={sourceItems} /> : null}
    </div>
  );
}

function normalizeCitationSources(sources: CitationSource[]) {
  const used = new Set<number>();
  let nextId = 1;
  return sources.map((source) => {
    const rawId = Number(source.id);
    let id = Number.isFinite(rawId) && rawId > 0 ? rawId : 0;
    if (!id || used.has(id)) {
      while (used.has(nextId)) nextId += 1;
      id = nextId;
    }
    used.add(id);
    return {
      ...source,
      id,
      title: source.title || source.url || source.collection || source.kind || `来源 ${id}`,
    };
  });
}

function normalizeCitationTokens(content: string, sources: CitationSource[]) {
  const validIds = new Set(sources.map((source) => Number(source.id)).filter(Number.isFinite));
  const toCitationLink = (raw: string) => {
    const id = Number(raw);
    return validIds.has(id) ? `[${id}](#citation-${id})` : '';
  };

  return content
    .replace(/\[\[\^(\d+)\]\]\(<[^>]+>\)/g, (_match, id: string) => toCitationLink(id))
    .replace(/\[\^(\d+)\]/g, (_match, id: string) => toCitationLink(id))
    .replace(/(^|[^\]!])\[(\d+)\](?!\()/g, (_match, prefix: string, id: string) => `${prefix}${toCitationLink(id)}`);
}

function parseCitationHref(href?: string) {
  const match = href?.match(/^#citation-(\d+)$/);
  return match ? Number(match[1]) : null;
}

function sourceKey(source: CitationSource, index: number) {
  const parts = [
    source.id,
    source.kind,
    source.url,
    source.collection,
    source.documentId,
    source.chunkId,
    source.title,
    index,
  ]
    .map((item) => String(item ?? '').trim())
    .filter(Boolean);
  return parts.length ? parts.join('|') : `source-${index}`;
}

function CitationSourcesList({ sources }: { sources: CitationSource[] }) {
  return (
    <div className="mt-3 min-w-0 max-w-full overflow-hidden border-t border-slate-100 pt-3">
      <p className="text-xs font-semibold text-slate-500">参考来源</p>
      <div className="mt-2 space-y-2">
        {sources.map((source, index) => {
          const location =
            source.url ||
            [source.collection, source.section].filter(Boolean).join(' / ') ||
            source.kind ||
            'local source';
          const className =
            'flex min-w-0 max-w-full items-start gap-2 overflow-hidden rounded-lg border border-slate-100 bg-slate-50 px-2.5 py-2 text-xs text-slate-700 transition hover:border-brand-200 hover:bg-brand-50';
          const body = (
            <>
              <span className="mt-0.5 shrink-0 rounded bg-white px-1.5 py-0.5 font-semibold text-brand-700">
                {source.id}
              </span>
              <span className="min-w-0 flex-1">
                <span className="block truncate font-medium text-slate-900">{source.title || location}</span>
                <span className="mt-0.5 block truncate text-[11px] text-slate-500">{location}</span>
                {source.snippet && (
                  <span className="mt-1 line-clamp-2 block text-[11px] leading-4 text-slate-500">{source.snippet}</span>
                )}
              </span>
              {source.url ? <ExternalLink className="mt-0.5 size-3.5 shrink-0 text-slate-400" /> : null}
            </>
          );
          return source.url ? (
            <a key={sourceKey(source, index)} href={source.url} target="_blank" rel="noreferrer" className={className}>
              {body}
            </a>
          ) : (
            <div key={sourceKey(source, index)} className={className}>
              {body}
            </div>
          );
        })}
      </div>
    </div>
  );
}

/** Safely extract plain text from React children (used for citation marker detection). */
function extractReactText(children: React.ReactNode): string {
  if (typeof children === 'string') return children;
  if (typeof children === 'number') return String(children);
  if (Array.isArray(children)) return children.map(extractReactText).join('');
  if (children && typeof children === 'object' && 'props' in children) {
    const element = children as { props?: { children?: React.ReactNode } };
    return extractReactText(element.props?.children);
  }
  return '';
}
