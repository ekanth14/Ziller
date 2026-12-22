import { randomBytes } from 'node:crypto';
import { verifyOperatorCookie, allowSubmission, forgetSubmission, validateProposal, matchesOperatorPasscode, sameOrigin, readCookie, clientAddress, ProposalError } from '../lib/server/form-security.js';
import type { VercelRequest, VercelResponse } from '@vercel/node';
import { listProposals, saveProposal } from '../lib/server/proposals.js';

const MASTER_PASSCODE = process.env.COLLAB_DESK_PASSCODE || '';

function isAuthorized(req: VercelRequest): boolean {
  const headerCode = req.headers['x-desk-passcode'];
  if (matchesOperatorPasscode(headerCode, MASTER_PASSCODE)) {
    return true;
  }
  if (verifyOperatorCookie(readCookie(req.headers.cookie, 'zillers_collab_auth'), MASTER_PASSCODE)) {
    return true;
  }
  return false;
}

export default async function handler(req: VercelRequest, res: VercelResponse) {
  // Cross-origin credential sharing is deliberately not enabled.
  res.setHeader('Access-Control-Allow-Methods', 'GET, POST, OPTIONS');
  res.setHeader('Access-Control-Allow-Headers', 'Content-Type, Authorization, X-Desk-Passcode');

  if (req.method === 'OPTIONS') {
    return res.status(200).end();
  }

  // 1. POST: Public proposal submission (open to all visitors)
  if (req.method === 'POST') {
    if (!sameOrigin(req.headers.origin, req.headers.host)) return res.status(403).json({ error: 'Cross-origin request refused' });
    try {
      // Reading req.body throws when the JSON is malformed, so it stays inside the try.
      if (Buffer.byteLength(JSON.stringify(req.body ?? '')) > 16384) return res.status(413).json({ error: 'The proposal is too long.' });
      const data = typeof req.body === 'string' ? JSON.parse(req.body) : req.body || {};
      const { name, email, github, linkedin, website, track, message } = validateProposal(data);
      if (!track) throw new ProposalError('track', 'Please choose a focus track.');
      const client = clientAddress(req.headers, req.socket.remoteAddress);
      if (!allowSubmission(data, client)) {
        return res.status(429).json({ error: 'This proposal was already sent, or too many were sent at once. Please wait a few minutes and try again.' });
      }

      const collabId = `COL-${randomBytes(4).toString('hex').toUpperCase()}`;
      const record = {
        id: collabId,
        timestamp: new Date().toISOString(),
        name,
        email,
        github,
        linkedin,
        website,
        track,
        message,
        client_ip: client,
      };

      try {
        await saveProposal(record);
      } catch (error) {
        console.error('Proposal storage failed:', error instanceof Error ? error.message : 'unknown error');
        forgetSubmission(data, client);
        return res.status(503).json({ error: 'Your proposal could not be saved. Nothing was sent; please try again later.' });
      }

      return res.status(200).json({
        collab_id: collabId,
        message: 'Proposal saved.',
      });
    } catch (err) {
      if (err instanceof ProposalError) return res.status(400).json({ error: err.message, field: err.field });
      console.error('Proposal request failed');
      return res.status(400).json({ error: 'The proposal could not be read. Please check the form and try again.' });
    }
  }

  // 2. GET: Retrieve proposals with operator authentication.
  if (req.method === 'GET') {
    res.setHeader('Cache-Control', 'no-store');
    if (!isAuthorized(req)) {
      return res.status(401).json({
        error: 'Passcode required to view collaboration submissions',
        help: 'Provide the verified operator passcode via header X-Desk-Passcode or authenticate at /collaborations',
      });
    }

    try {
      const proposals = await listProposals();
      return res.status(200).json({ status: 'ok', total: proposals.length, proposals });
    } catch (error) {
      console.error('Proposal storage failed:', error instanceof Error ? error.message : 'unknown error');
      return res.status(503).json({ error: 'Proposal storage unavailable' });
    }
  }

  return res.status(405).json({ error: 'Method Not Allowed' });
}
