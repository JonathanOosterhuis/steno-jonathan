import * as React from 'react';
import { useVirtualizer } from '@tanstack/react-virtual';
import { Search as SearchIcon } from 'lucide-react';
import { Input } from '@/components/ui/input';
import { cn } from '@/lib/utils';
import { t } from '@/i18n';
import type { Meeting } from '@/lib/ipc';
import { LANGUAGES_WHISPER } from '@/routes/settings/languages';
import { useUserName } from '@/hooks/useSettings';
import { useMeeting } from '@/hooks/useMeetings';
import { parseTranscript, type Segment } from '@/lib/transcriptSegments';

/** Local-meeting wrapper — fetches the meeting JSON, then renders. Kept as
 *  the original API so existing callers don't change. */
export function TranscriptPanelContent({
  summaryFile,
}: {
  summaryFile: string;
  onClose?: () => void;
}) {
  const meeting = useMeeting(summaryFile);
  const { data: ownName } = useUserName();

  if (meeting.isLoading) {
    return <div className="px-4 py-3 text-sm text-muted-foreground">Loading…</div>;
  }
  if (!meeting.data) {
    return <div className="px-4 py-3 text-sm text-muted-foreground">No transcript available.</div>;
  }
  const m = meeting.data;
  const isDiarised = !!(m.is_diarised && m.diarised_text);
  const text = isDiarised ? (m.diarised_text ?? '') : (m.transcript ?? '');
  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <TranscriptLanguageInfo meeting={m} />
      <TranscriptBody text={text} isDiarised={isDiarised} ownName={ownName} imported={m.session_info.imported_transcript} />
    </div>
  );
}

/** Preserve provenance: notes language is not an audio-language detection.
 * Some engines echo a pinned language in detected_language; label that as reported. */
function TranscriptLanguageInfo({ meeting }: { meeting: Meeting }) {
  const info = meeting.session_info;
  const pinned = !!info.configured_language && info.configured_language !== 'auto';
  const languageName = (code: string | null | undefined, fallback: string) =>
    code ? (LANGUAGES_WHISPER.find((l) => l.value === code)?.label ?? code) : fallback;
  const rows = [
    [pinned ? t('transcript.reportedLanguage') : t('transcript.detectedLanguage'),
      languageName(info.detected_language, t('transcript.languageUnknown'))],
    [t('transcript.languageSetting'), languageName(info.configured_language, t('transcript.languageUnavailable'))],
    [t('transcript.notesLanguage'), languageName(info.output_language, t('transcript.languageUnavailable'))],
  ];
  return (
    <details className="max-h-[150px] shrink-0 overflow-y-auto border-b border-border px-4 py-2 text-xs" data-testid="transcript-language-info">
      <summary className="cursor-pointer leading-5">
        <span className="text-muted-foreground">{rows[0][0]}: </span>
        <span className="font-medium">{rows[0][1]}</span>
      </summary>
      <dl className="mt-2 space-y-1">
        {rows.slice(1).map(([label, value]) => (
          <div key={label} className="flex flex-wrap justify-between gap-x-3 gap-y-0.5">
            <dt className="text-muted-foreground">{label}</dt>
            <dd className="font-medium">{value}</dd>
          </div>
        ))}
      </dl>
      {(pinned || !info.detected_language) && (
        <p className="mt-2 leading-relaxed text-muted-foreground">
          {pinned ? t('transcript.selectedLanguageHint') : t('transcript.unknownLanguageHint')}
        </p>
      )}
      <p className="mt-2 leading-relaxed text-muted-foreground">
        {t('transcript.retryLanguageHint')}
      </p>
    </details>
  );
}

/** Org-meeting wrapper — transcript already in memory (came from the
 *  adapter's GET /meetings/{id} response). Diarisation is auto-detected
 *  from the presence of [You]/[Others] markers because the adapter
 *  doesn't currently round-trip an explicit flag (avoids another
 *  enterprise schema change). */
export function OrgTranscriptPanelContent({ transcript }: { transcript: string }) {
  if (!transcript.trim()) {
    return <div className="px-4 py-3 text-sm text-muted-foreground">No transcript available.</div>;
  }
  const isDiarised = /\[(?:You|Others)\]/.test(transcript);
  return <TranscriptBody text={transcript} isDiarised={isDiarised} />;
}


function normalizeSpeaker(name?: string) {
  return name?.normalize('NFKC').trim().toLocaleLowerCase();
}

function TranscriptBody({ text, isDiarised, ownName, imported }: {
  imported?: boolean;
  text: string;
  isDiarised: boolean;
  ownName?: string;
}) {
  const owner = normalizeSpeaker(ownName);
  const segments = React.useMemo(() => {
    if (!imported) return parseTranscript(text, isDiarised);
    // Imported files can mix named and anonymous lines. Keep bracketed text inside a turn.
    return text.split('\n').filter(Boolean).map((line): Segment => {
      const stamp = line.match(/^\[(\d+(?::\d{2}){1,2}(?:\.\d+)?)\]\s*/);
      const body = line.slice(stamp?.[0].length ?? 0);
      const label = body.match(/^\[([^\]]+)\]\s+/);
      return { timestamp: stamp?.[1], speaker: label?.[1] ?? 'Others', text: body.slice(label?.[0].length ?? 0) };
    });
  }, [text, isDiarised, imported]);
  const [query, setQuery] = React.useState('');

  // Precompute lowercased segment text once per segment list, not on every
  // keystroke. A 1-hour diarised meeting can produce 6,000+ segments;
  // re-lowercasing all of them per keystroke (~10 ms of pure string work)
  // adds visible lag to typing in the search box. With this memo each
  // keystroke just filters by `includes` — sub-millisecond.
  const segmentsLower = React.useMemo(
    () => segments.map((s) => s.text.toLowerCase()),
    [segments],
  );

  const filtered = React.useMemo(() => {
    if (!query.trim()) return segments;
    const needle = query.trim().toLowerCase();
    return segments.filter((_s, i) => segmentsLower[i].includes(needle));
  }, [segments, segmentsLower, query]);

  const parentRef = React.useRef<HTMLDivElement>(null);
  const rowVirtualizer = useVirtualizer({
    count: filtered.length,
    getScrollElement: () => parentRef.current,
    estimateSize: () => 80,
    overscan: 8,
  });

  if (segments.length === 0) {
    return (
      <div className="px-4 py-3 text-sm text-muted-foreground">No transcript available.</div>
    );
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex flex-shrink-0 items-center px-3 py-1.5">
        <Input
          variant="sunken"
          size="sm"
          iconStart={<SearchIcon className="size-3.5" />}
          placeholder="Search transcript"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          className="flex-1"
        />
      </div>

      <div ref={parentRef} className="min-h-0 flex-1 overflow-auto px-3 pb-3">
        <div style={{ height: rowVirtualizer.getTotalSize(), position: 'relative' }}>
          {rowVirtualizer.getVirtualItems().map((virtualRow) => {
            const segment = filtered[virtualRow.index];
            return (
              <div
                key={virtualRow.key}
                data-index={virtualRow.index}
                ref={rowVirtualizer.measureElement}
                style={{
                  position: 'absolute',
                  top: 0,
                  left: 0,
                  right: 0,
                  transform: `translateY(${virtualRow.start}px)`,
                }}
                className="py-1"
              >
                <TranscriptRow segment={segment} highlight={query} owner={owner} />
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}

function TranscriptRow({ segment, highlight, owner }: {
  segment: Segment;
  highlight: string;
  owner?: string;
}) {
  const isYou = segment.speaker === 'You' || segment.speaker == null
    || (!!owner && normalizeSpeaker(segment.speaker) === owner);
  // Every acoustic speaker label carries information because several
  // distinct speakers can share the grey/left lane. Keep only the channel-
  // level "Others" marker implicit; show both confirmed names and Speaker N.
  const speakerLabel = !isYou && segment.speaker !== 'Others' ? segment.speaker : null;
  return (
    <div className={cn('flex flex-col gap-0.5 px-1 py-0.5', isYou ? 'items-end' : 'items-start')}>
      {(segment.timestamp || speakerLabel) && (
        <span className="flex items-center gap-1.5 px-1.5 text-[10.5px] tabular-nums" style={{ color: 'var(--fg-2)' }}>
          {speakerLabel && <span className="font-medium">{speakerLabel}</span>}
          {segment.timestamp}
        </span>
      )}
      <div
        className={cn(
          'max-w-[78%] rounded-2xl px-3 py-1.5 text-sm leading-[1.5]',
          // Granola-style: olive/sage green for self, neutral grey for
          // others. Light/dark variants keep contrast in either theme.
          isYou
            ? 'bg-green-100 text-green-950 rounded-br-md dark:bg-green-900/40 dark:text-green-100'
            : 'bg-neutral-200/80 text-neutral-900 rounded-bl-md dark:bg-neutral-700/60 dark:text-neutral-100',
        )}
      >
        {renderHighlighted(segment.text, highlight)}
      </div>
    </div>
  );
}

function renderHighlighted(text: string, highlight: string): React.ReactNode {
  const needle = highlight.trim();
  if (!needle) return text;
  const lower = text.toLowerCase();
  const ln = needle.toLowerCase();
  const parts: React.ReactNode[] = [];
  let cursor = 0;
  let idx = lower.indexOf(ln, cursor);
  let key = 0;
  while (idx !== -1) {
    if (idx > cursor) parts.push(text.slice(cursor, idx));
    parts.push(
      <mark
        key={key++}
        className="rounded bg-yellow-200/60 px-0.5 text-foreground dark:bg-yellow-500/30"
      >
        {text.slice(idx, idx + needle.length)}
      </mark>,
    );
    cursor = idx + needle.length;
    idx = lower.indexOf(ln, cursor);
  }
  if (cursor < text.length) parts.push(text.slice(cursor));
  return parts;
}

