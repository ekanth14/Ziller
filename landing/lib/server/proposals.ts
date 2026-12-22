import { get, list, put } from '@vercel/blob';

/**
 * Proposals are kept in a private Vercel Blob store, one JSON file each.
 * Connecting the store to the Vercel project is the whole setup: the library finds its own credentials.
 * https://vercel.com/docs/vercel-blob/private-storage
 */
export interface Proposal {
  id: string;
  timestamp: string;
  name: string;
  email: string;
  github: string;
  linkedin: string;
  website: string;
  track: string;
  message: string;
  client_ip: string;
}

const FOLDER = 'proposals/';
const READS_AT_ONCE = 10;

/** The library retries a failing request for minutes. An abort stops it, so a visitor gets an answer in seconds. */
function within(milliseconds: number): AbortSignal {
  const controller = new AbortController();
  setTimeout(() => controller.abort(), milliseconds).unref();
  return controller.signal;
}

export async function saveProposal(proposal: Proposal): Promise<void> {
  const name = `${proposal.timestamp.replace(/[:.]/g, '-')}_${proposal.id}.json`;
  await put(FOLDER + name, JSON.stringify(proposal), {
    access: 'private',
    contentType: 'application/json',
    abortSignal: within(5_000),
  });
}

/** Every proposal, newest first. Throws if any cannot be read, so the desk never shows a partial list as complete. */
export async function listProposals(): Promise<Proposal[]> {
  const abortSignal = within(20_000);
  const urls: string[] = [];
  let cursor: string | undefined;
  do {
    const page = await list({ prefix: FOLDER, cursor, abortSignal });
    urls.push(...page.blobs.map((file) => file.url));
    cursor = page.hasMore ? page.cursor : undefined;
  } while (cursor);

  const proposals: Proposal[] = [];
  for (let i = 0; i < urls.length; i += READS_AT_ONCE) {
    const files = await Promise.all(urls.slice(i, i + READS_AT_ONCE).map((url) => get(url, { access: 'private', abortSignal })));
    for (const file of files) {
      // Null means it was deleted after the listing.
      if (file?.stream) proposals.push(await new Response(file.stream).json());
    }
  }
  return proposals.sort((a, b) => b.timestamp.localeCompare(a.timestamp));
}
