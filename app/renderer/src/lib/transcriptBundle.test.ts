import { describe, expect, test } from 'vitest';
import type { Meeting } from '@/lib/ipc';
import { buildTranscriptBundle } from '@/lib/transcriptBundle';

function meeting(overrides: Partial<Meeting> & { diarised_text?: string }): Meeting {
  return {
    session_info: {
      name: 'Project sync',
      duration_seconds: 45,
      processed_at: '2026-01-15T12:00:00.000Z',
    },
    summary: '',
    is_diarised: true,
    transcript: '',
    ...overrides,
  } as Meeting;
}

describe('buildTranscriptBundle conversation view', () => {
  test('non-diarised transcripts stay a single Transcript section', () => {
    const bundle = buildTranscriptBundle(
      meeting({
        is_diarised: false,
        diarised_text: '',
        transcript: 'Alice: we ship Friday.\nBob: I will prep the release notes.',
        participants: ['Alice', 'Bob'],
      }),
    );
    expect(bundle).toContain('# Project sync');
    expect(bundle).toContain('Participants: Alice, Bob');
    expect(bundle).toContain(
      '## Transcript\nAlice: we ship Friday.\nBob: I will prep the release notes.',
    );
    expect(bundle).not.toContain('## Timestamped transcript');
  });

  test.each([true, false])('copies unlabelled text once when is_diarised is %s', (is_diarised) => {
    const text = 'We agreed to ship on Friday.';
    const bundle = buildTranscriptBundle(meeting({ is_diarised, diarised_text: '', transcript: text }));
    expect(bundle.slice(bundle.indexOf('## Transcript'))).toBe('## Transcript\n' + text);
    expect(bundle.split(text)).toHaveLength(2);
  });

  test.each([
    '[00:00] [You] First turn.\n[00:01] [Speaker 2] Second turn.',
    '[00:10] [You] Before pause.\n[00:01] [Alice] After resume.',
    '[You] Older fragment without a timestamp.',
    'Imported preface.\n[00:00] [Alice]\nText on the next line.',
  ])('includes the complete source transcript exactly once', (body) => {
    const bundle = buildTranscriptBundle(meeting({ diarised_text: body, transcript: 'Flat alternative.' }));
    expect(bundle.slice(bundle.indexOf('## Transcript'))).toBe('## Transcript\n' + body);
    expect(bundle).not.toContain('Flat alternative.');
  });
});
