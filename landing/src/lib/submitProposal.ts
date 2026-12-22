export interface Proposal {
  name: string;
  email: string;
  github: string;
  linkedin?: string;
  website?: string;
  track: string;
  message: string;
}

export type SubmitResult = { ok: true; id: string } | { ok: false; error: string; field?: string };

const NOT_SENT = 'Your proposal was not sent. Please check your connection and try again.';

/** Sends a proposal. It succeeds only when the server confirms it was saved, so nobody is told a lost proposal arrived. */
export async function submitProposal(proposal: Proposal): Promise<SubmitResult> {
  try {
    const response = await fetch('/api/collaborate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(proposal),
    });
    const data = await response.json();
    if (response.ok && data.collab_id) return { ok: true, id: data.collab_id };
    return { ok: false, error: data.error || NOT_SENT, field: data.field };
  } catch {
    return { ok: false, error: NOT_SENT };
  }
}
