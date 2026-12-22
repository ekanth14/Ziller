import React, { useCallback, useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import {
  ExternalLink,
  Github,
  Linkedin,
  Globe,
  Mail,
  User,
  Code2,
  CheckCircle2,
  ArrowRight,
  Sparkles,
  ShieldCheck,
  Layers,
  Cpu,
  AlertCircle,
  Copy,
  Check,
  Send,
} from 'lucide-react';
import { submitProposal } from '../lib/submitProposal';

interface CollaborateFormData {
  fullName: string;
  email: string;
  github: string;
  linkedin: string;
  website: string;
  track: string;
  message: string;
  termsAccepted: boolean;
}

type FormErrors = Partial<Record<keyof CollaborateFormData, string>>;

// The API names one field differently from the form.
const SERVER_FIELDS: Record<string, keyof CollaborateFormData> = {
  name: 'fullName', email: 'email', github: 'github', linkedin: 'linkedin', website: 'website', track: 'track', message: 'message',
};

const INITIAL_FORM: CollaborateFormData = {
  fullName: '',
  email: '',
  github: '',
  linkedin: '',
  website: '',
  track: 'Quantitative Strategy Research',
  message: '',
  termsAccepted: false,
};

const COLLAB_TRACKS = [
  {
    id: 'Quantitative Strategy Research',
    title: 'Quantitative Strategy Research',
    desc: 'SMC order-flow, FVG statistical discovery, statistical arbitrage, and cross-asset crypto modeling.',
  },
  {
    id: 'Laya AI & Multi-Agent Deliberation',
    title: 'Laya AI & Deliberation Architecture',
    desc: 'Local multi-agent reasoning, DSPy optimization, consensus voting, and deterministic decision trees.',
  },
  {
    id: 'Execution & Low-Latency SOR',
    title: 'Execution Infrastructure & SOR',
    desc: 'Smart order routing, WebSocket microservices, sub-millisecond tick ingest, and memory-mapped buffers.',
  },
  {
    id: 'Risk Engineering & 5-Gate Governance',
    title: 'Risk Governance & Safeguards',
    desc: 'Deterministic pre-trade controls, drawdown gates, DSR validation, and emergency kill switches.',
  },
  {
    id: 'Institutional Frontend & Data Viz',
    title: 'Institutional UI & Visualization',
    desc: 'High-performance WebGL / Canvas order book rendering, custom charting, and low-latency metrics.',
  },
];

export const Collaborate: React.FC<{ isStandalone?: boolean }> = ({ isStandalone = false }) => {
  const Heading = isStandalone ? 'h1' : 'h2';
  const [formData, setFormData] = useState<CollaborateFormData>(INITIAL_FORM);
  const [errors, setErrors] = useState<FormErrors>({});
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [submittedData, setSubmittedData] = useState<{
    id: string;
    timestamp: string;
    email: string;
    github: string;
  } | null>(null);
  const [copiedId, setCopiedId] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  // The confirmation replaces the form after an animation. Focus it when it appears, for keyboard and screen-reader users.
  const successHeading = useCallback((heading: HTMLHeadingElement | null) => heading?.focus(), []);

  const showErrors = (errs: FormErrors) => {
    setErrors(errs);
    const first = Object.keys(errs)[0];
    if (first) document.getElementById(`collab-${first}`)?.focus();
  };

  const fieldProps = (key: keyof CollaborateFormData) => ({
    id: `collab-${key}`,
    'aria-invalid': Boolean(errors[key]),
    'aria-describedby': errors[key] ? `collab-${key}-error` : undefined,
  });

  const validate = (): boolean => {
    const errs: FormErrors = {};

    if (!formData.fullName.trim()) {
      errs.fullName = 'Full name or professional moniker is required.';
    }

    if (!formData.email.trim()) {
      errs.email = 'Email address is required.';
    } else if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(formData.email.trim())) {
      errs.email = 'Please provide a valid email address.';
    }

    if (!formData.github.trim()) {
      errs.github = 'GitHub profile link or username is required.';
    }

    if (!formData.linkedin.trim()) {
      errs.linkedin = 'LinkedIn profile link or username is required.';
    }

    if (formData.message.trim().length < 10) {
      errs.message = 'Please describe your proposal in at least 10 characters.';
    }

    if (!formData.termsAccepted) {
      errs.termsAccepted = 'Please acknowledge the research collaboration principles.';
    }

    showErrors(errs);
    return Object.keys(errs).length === 0;
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!validate()) return;

    setIsSubmitting(true);
    setFormError(null);

    const website = formData.website.trim();
    const result = await submitProposal({
      name: formData.fullName.trim(),
      email: formData.email.trim(),
      github: formData.github.trim(),
      linkedin: formData.linkedin.trim(),
      website: website && !/^https?:/i.test(website) ? `https://${website}` : website,
      track: formData.track,
      message: formData.message.trim(),
    });
    setIsSubmitting(false);

    if (!result.ok) {
      const field = result.field ? SERVER_FIELDS[result.field] : undefined;
      if (field && field !== 'track') showErrors({ [field]: result.error });
      else setFormError(result.error);
      return;
    }

    setSubmittedData({
      id: result.id,
      timestamp: new Date().toISOString(),
      email: formData.email.trim(),
      github: formData.github.trim(),
    });
  };

  const handleCopyId = () => {
    if (!submittedData) return;
    navigator.clipboard.writeText(submittedData.id);
    setCopiedId(true);
    setTimeout(() => setCopiedId(false), 2500);
  };

  const resetForm = () => {
    setSubmittedData(null);
    setFormData(INITIAL_FORM);
    setErrors({});
    setFormError(null);
  };

  return (
    <section
      id="collaborate"
      className={`relative w-full bg-[#050505] text-[#F4F4F5] ${
        isStandalone ? 'pt-28 pb-24 px-4 sm:px-6 md:px-8' : 'py-28 px-4 sm:px-6 md:px-8 border-t border-[#38383C]'
      }`}
    >
      {/* Background illumination & grid accent */}
      <div className="absolute inset-0 pointer-events-none overflow-hidden">
        <div className="absolute top-1/4 left-1/2 -translate-x-1/2 w-[700px] h-[350px] bg-gradient-to-b from-[#38383C]/10 to-transparent blur-3xl rounded-full" />
      </div>

      <div className="relative max-w-6xl mx-auto">
        {/* Section Header */}
        <div className="text-center max-w-3xl mx-auto mb-16 space-y-4">
          <div className="inline-flex items-center gap-2 px-3 py-1 rounded-full border border-[#4D4D51] bg-[#151515] text-[11px] font-mono tracking-wider uppercase text-[#D8D8DC]">
            <Code2 className="w-3 h-3 text-[#D8D8DC]" />
            <span>Open Quantitative Engineering</span>
          </div>

          <Heading className="text-3xl sm:text-5xl md:text-6xl font-semibold tracking-[-0.03em] text-metallic leading-tight">
            Collaborate and build together.
          </Heading>

          <p className="text-sm sm:text-base text-[#A2A2A8] font-light leading-relaxed">
            ZILLERS is engineered in the open under{' '}
            <a
              href="https://ziennexus.app/"
              target="_blank"
              rel="noopener noreferrer"
              className="text-white font-semibold hover:text-[#D8D8DC] transition-colors"
              title="Visit Zien Organisation (ziennexus.app)"
            >
              Zien Organisation
            </a>
            . We partner with quantitative researchers, machine learning specialists, systems architects, and traders to advance autonomous market research, explainable AI deliberation, and deterministic risk governance.
          </p>
        </div>

        {/* Two-Column Grid: Form & Research Values */}
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-10 items-start">
          {/* Left Column: Form / Success Card (7 cols) */}
          <div className="lg:col-span-7">
            <div className="relative rounded-3xl border border-[#4D4D51] bg-[#090909]/90 backdrop-blur-xl p-6 sm:p-10 shadow-2xl shadow-black/80 overflow-hidden">
              <AnimatePresence mode="wait">
                {submittedData ? (
                  /* Success Confirmation Screen */
                  <motion.div
                    key="success"
                    initial={{ opacity: 0, y: 12 }}
                    animate={{ opacity: 1, y: 0 }}
                    exit={{ opacity: 0, y: -12 }}
                    transition={{ duration: 0.3 }}
                    className="space-y-8"
                  >
                    <div className="flex items-center gap-3">
                      <div className="w-10 h-10 rounded-full bg-[#151515] border border-[#4D4D51] flex items-center justify-center text-emerald-400">
                        <CheckCircle2 className="w-5 h-5 text-[#F4F4F5]" />
                      </div>
                      <div>
                        <h3 ref={successHeading} tabIndex={-1} className="text-lg font-semibold text-[#F4F4F5] tracking-tight focus:outline-none">
                          Proposal received
                        </h3>
                        <p className="text-xs font-mono text-[#A2A2A8]">
                          Saved with the{' '}
                          <a
                            href="https://ziennexus.app/"
                            target="_blank"
                            rel="noopener noreferrer"
                            className="text-[#D8D8DC] font-semibold hover:text-white transition-colors"
                            title="Visit Zien Organisation (ziennexus.app)"
                          >
                            Zien Organisation
                          </a>{' '}
                          research desk
                        </p>
                      </div>
                    </div>

                    {/* Receipt Dossier Box */}
                    <div className="rounded-2xl border border-[#38383C] bg-[#151515] p-5 space-y-4 font-mono text-xs">
                      <div className="flex justify-between items-center pb-3 border-b border-[#222224]">
                        <span className="text-[#A2A2A8]">Submission Reference</span>
                        <div className="flex items-center gap-2">
                          <span className="text-[#F4F4F5] font-bold">{submittedData.id}</span>
                          <button
                            type="button"
                            onClick={handleCopyId}
                            className="text-[#A2A2A8] hover:text-[#F4F4F5] p-1 transition-colors"
                            title="Copy ID"
                            aria-label="Copy reference"
                          >
                            {copiedId ? <Check className="w-3.5 h-3.5 text-emerald-400" /> : <Copy className="w-3.5 h-3.5" />}
                          </button>
                        </div>
                      </div>

                      <div className="flex justify-between items-center text-[11px]">
                        <span className="text-[#A2A2A8]">Primary Contact</span>
                        <span className="text-[#D8D8DC]">{submittedData.email}</span>
                      </div>

                      <div className="flex justify-between items-center text-[11px]">
                        <span className="text-[#A2A2A8]">GitHub Profile</span>
                        <span className="text-[#F4F4F5] break-all text-right">{submittedData.github}</span>
                      </div>

                      <div className="flex justify-between items-center text-[11px]">
                        <span className="text-[#A2A2A8]">Timestamp (UTC)</span>
                        <span className="text-[#A2A2A8]">{new Date(submittedData.timestamp).toUTCString()}</span>
                      </div>
                    </div>

                    <div className="rounded-2xl border border-[#222224] bg-[#050505] p-4 text-xs text-[#A2A2A8] leading-relaxed space-y-2">
                      <p className="font-semibold text-[#D8D8DC]">What happens next</p>
                      <p>
                        We read every proposal and look at your GitHub work. If it is a fit, we will write to you at the
                        address above. Keep the reference in case you need to follow up.
                      </p>
                    </div>

                    <div className="flex justify-center">
                      <button
                        type="button"
                        onClick={resetForm}
                        className="w-full sm:w-auto px-8 text-xs font-mono uppercase tracking-wider py-3 rounded-full border border-[#38383C] bg-[#090909] text-[#A2A2A8] hover:text-white hover:border-[#4D4D51] transition-all"
                      >
                        Submit Another Proposal
                      </button>
                    </div>
                  </motion.div>
                ) : (
                  /* Input Form */
                  <form onSubmit={handleSubmit} noValidate className="space-y-6">
                    <div className="border-b border-[#222224] pb-4 mb-2">
                      <h3 className="text-xl font-semibold text-[#F4F4F5] tracking-tight">
                        Collaborator Credentials
                      </h3>
                      <p className="text-xs text-[#A2A2A8] font-light mt-1">
                        Connect your development profiles to start building quantitative modules together.
                      </p>
                    </div>

                    {/* Full Name */}
                    <div className="space-y-1.5">
                      <label htmlFor="collab-fullName" className="block text-xs font-mono uppercase tracking-wider text-[#A2A2A8]">
                        Full Name / Moniker <span className="text-rose-400">*</span>
                      </label>
                      <div className="relative">
                        <div className="absolute inset-y-0 left-0 pl-3.5 flex items-center pointer-events-none text-[#A2A2A8]">
                          <User className="w-4 h-4" />
                        </div>
                        <input
                          type="text"
                          {...fieldProps('fullName')}
                          autoComplete="name"
                          value={formData.fullName}
                          onChange={(e) => setFormData({ ...formData, fullName: e.target.value })}
                          placeholder="e.g. Alex Vance or quant_trader_42"
                          className="w-full bg-[#151515] border border-[#38383C] focus:border-[#F4F4F5] rounded-xl pl-10 pr-4 py-2.5 text-base sm:text-xs text-[#F4F4F5] placeholder:text-[#A2A2A8]/50 focus:outline-none transition-colors"
                        />
                      </div>
                      {errors.fullName && (
                        <p id="collab-fullName-error" role="alert" className="text-[11px] text-rose-400 flex items-center gap-1 font-mono">
                          <AlertCircle className="w-3 h-3" /> {errors.fullName}
                        </p>
                      )}
                    </div>

                    {/* Email ID */}
                    <div className="space-y-1.5">
                      <label htmlFor="collab-email" className="block text-xs font-mono uppercase tracking-wider text-[#A2A2A8]">
                        Email Address <span className="text-rose-400">*</span>
                      </label>
                      <div className="relative">
                        <div className="absolute inset-y-0 left-0 pl-3.5 flex items-center pointer-events-none text-[#A2A2A8]">
                          <Mail className="w-4 h-4" />
                        </div>
                        <input
                          type="email"
                          {...fieldProps('email')}
                          autoComplete="email"
                          value={formData.email}
                          onChange={(e) => setFormData({ ...formData, email: e.target.value })}
                          placeholder="e.g. alex@institution.edu or alex@quant.io"
                          className="w-full bg-[#151515] border border-[#38383C] focus:border-[#F4F4F5] rounded-xl pl-10 pr-4 py-2.5 text-base sm:text-xs text-[#F4F4F5] placeholder:text-[#A2A2A8]/50 focus:outline-none transition-colors"
                        />
                      </div>
                      {errors.email && (
                        <p id="collab-email-error" role="alert" className="text-[11px] text-rose-400 flex items-center gap-1 font-mono">
                          <AlertCircle className="w-3 h-3" /> {errors.email}
                        </p>
                      )}
                    </div>

                    {/* GitHub & LinkedIn in 2 cols */}
                    <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
                      {/* GitHub Profile */}
                      <div className="space-y-1.5">
                        <label htmlFor="collab-github" className="block text-xs font-mono uppercase tracking-wider text-[#A2A2A8]">
                          GitHub Profile <span className="text-rose-400">*</span>
                        </label>
                        <div className="relative">
                          <div className="absolute inset-y-0 left-0 pl-3.5 flex items-center pointer-events-none text-[#A2A2A8]">
                            <Github className="w-4 h-4" />
                          </div>
                          <input
                            type="text"
                            {...fieldProps('github')}
                          value={formData.github}
                            onChange={(e) => setFormData({ ...formData, github: e.target.value })}
                            placeholder="github.com/username or @handle"
                            className="w-full bg-[#151515] border border-[#38383C] focus:border-[#F4F4F5] rounded-xl pl-10 pr-4 py-2.5 text-base sm:text-xs text-[#F4F4F5] placeholder:text-[#A2A2A8]/50 focus:outline-none transition-colors"
                          />
                        </div>
                        {errors.github && (
                          <p id="collab-github-error" role="alert" className="text-[11px] text-rose-400 flex items-center gap-1 font-mono">
                            <AlertCircle className="w-3 h-3" /> {errors.github}
                          </p>
                        )}
                      </div>

                      {/* LinkedIn Profile */}
                      <div className="space-y-1.5">
                        <label htmlFor="collab-linkedin" className="block text-xs font-mono uppercase tracking-wider text-[#A2A2A8]">
                          LinkedIn Profile <span className="text-rose-400">*</span>
                        </label>
                        <div className="relative">
                          <div className="absolute inset-y-0 left-0 pl-3.5 flex items-center pointer-events-none text-[#A2A2A8]">
                            <Linkedin className="w-4 h-4" />
                          </div>
                          <input
                            type="text"
                            {...fieldProps('linkedin')}
                          value={formData.linkedin}
                            onChange={(e) => setFormData({ ...formData, linkedin: e.target.value })}
                            placeholder="linkedin.com/in/username"
                            className="w-full bg-[#151515] border border-[#38383C] focus:border-[#F4F4F5] rounded-xl pl-10 pr-4 py-2.5 text-base sm:text-xs text-[#F4F4F5] placeholder:text-[#A2A2A8]/50 focus:outline-none transition-colors"
                          />
                        </div>
                        {errors.linkedin && (
                          <p id="collab-linkedin-error" role="alert" className="text-[11px] text-rose-400 flex items-center gap-1 font-mono">
                            <AlertCircle className="w-3 h-3" /> {errors.linkedin}
                          </p>
                        )}
                      </div>
                    </div>

                    {/* Personal or Company Website (Optional) */}
                    <div className="space-y-1.5">
                      <div className="flex justify-between items-center">
                        <label htmlFor="collab-website" className="block text-xs font-mono uppercase tracking-wider text-[#A2A2A8]">
                          Personal or Company Website
                        </label>
                        <span className="text-[10px] font-mono text-[#A2A2A8]/60 uppercase">Optional</span>
                      </div>
                      <div className="relative">
                        <div className="absolute inset-y-0 left-0 pl-3.5 flex items-center pointer-events-none text-[#A2A2A8]">
                          <Globe className="w-4 h-4" />
                        </div>
                        <input
                          type="text"
                          {...fieldProps('website')}
                          autoComplete="url"
                          value={formData.website}
                          onChange={(e) => setFormData({ ...formData, website: e.target.value })}
                          placeholder="https://portfolio.dev or company.com"
                          className="w-full bg-[#151515] border border-[#38383C] focus:border-[#F4F4F5] rounded-xl pl-10 pr-4 py-2.5 text-base sm:text-xs text-[#F4F4F5] placeholder:text-[#A2A2A8]/50 focus:outline-none transition-colors"
                        />
                      </div>
                      {errors.website && (
                        <p id="collab-website-error" role="alert" className="text-[11px] text-rose-400 flex items-center gap-1 font-mono">
                          <AlertCircle className="w-3 h-3" /> {errors.website}
                        </p>
                      )}
                    </div>

                    {/* Track Selection */}
                    <div className="space-y-1.5">
                      <label htmlFor="collab-track" className="block text-xs font-mono uppercase tracking-wider text-[#A2A2A8]">
                        Primary Research & Engineering Focus
                      </label>
                      <select
                        {...fieldProps('track')}
                          value={formData.track}
                        onChange={(e) => setFormData({ ...formData, track: e.target.value })}
                        className="w-full bg-[#151515] border border-[#38383C] focus:border-[#F4F4F5] rounded-xl px-4 py-2.5 text-base sm:text-xs text-[#F4F4F5] focus:outline-none transition-colors font-sans cursor-pointer"
                      >
                        {COLLAB_TRACKS.map((t) => (
                          <option key={t.id} value={t.id} className="bg-[#151515] text-[#F4F4F5]">
                            {t.title}
                          </option>
                        ))}
                      </select>
                    </div>

                    {/* Brief Proposal / Notes */}
                    <div className="space-y-1.5">
                      <div className="flex justify-between items-center">
                        <label htmlFor="collab-message" className="block text-xs font-mono uppercase tracking-wider text-[#A2A2A8]">
                          Proposal / Contribution Focus <span className="text-rose-400">*</span>
                        </label>
                      </div>
                      <textarea
                        rows={3}
                        {...fieldProps('message')}
                          value={formData.message}
                        onChange={(e) => setFormData({ ...formData, message: e.target.value })}
                        placeholder="Tell us what you'd like to build, an academic paper you'd like to implement, or an algorithmic model to integrate into ZILLERS..."
                        className="w-full bg-[#151515] border border-[#38383C] focus:border-[#F4F4F5] rounded-xl p-3 text-base sm:text-xs text-[#F4F4F5] placeholder:text-[#A2A2A8]/50 focus:outline-none transition-colors resize-none"
                      />
                      {errors.message && (
                        <p id="collab-message-error" role="alert" className="text-[11px] text-rose-400 flex items-center gap-1 font-mono">
                          <AlertCircle className="w-3 h-3" /> {errors.message}
                        </p>
                      )}
                    </div>

                    {/* Open Research Agreement Checkbox */}
                    <div className="space-y-1.5 pt-1">
                      <label className="flex items-start gap-2.5 cursor-pointer">
                        <input
                          type="checkbox"
                          {...fieldProps('termsAccepted')}
                          checked={formData.termsAccepted}
                          onChange={(e) => setFormData({ ...formData, termsAccepted: e.target.checked })}
                          className="mt-0.5 rounded border-[#4D4D51] bg-[#151515] text-white focus:ring-0 cursor-pointer"
                        />
                        <span className="text-[11px] text-[#A2A2A8] leading-tight select-none">
                          I agree to open quantitative research standards and code-sharing principles under{' '}
                          <a
                            href="https://ziennexus.app/"
                            target="_blank"
                            rel="noopener noreferrer"
                            className="text-[#D8D8DC] font-semibold hover:text-white transition-colors"
                            title="Visit Zien Organisation (ziennexus.app)"
                          >
                            Zien Organisation
                          </a>
                          .
                        </span>
                      </label>
                      {errors.termsAccepted && (
                        <p id="collab-termsAccepted-error" role="alert" className="text-[11px] text-rose-400 flex items-center gap-1 font-mono">
                          <AlertCircle className="w-3 h-3" /> {errors.termsAccepted}
                        </p>
                      )}
                    </div>

                    <p className="text-[11px] text-[#A2A2A8] leading-relaxed">
                      We store what you enter here and your IP address, so we can review your proposal and limit spam.
                    </p>

                    {formError && (
                      <p role="alert" className="rounded-xl border border-rose-800/60 bg-rose-950/40 px-4 py-3 text-xs text-rose-200 flex items-start gap-2">
                        <AlertCircle className="w-4 h-4 shrink-0" /> <span>{formError}</span>
                      </p>
                    )}

                    {/* Submit Button */}
                    <button
                      type="submit"
                      disabled={isSubmitting}
                      className="w-full inline-flex items-center justify-center gap-2 py-3 px-6 rounded-full bg-[#F4F4F5] text-[#050505] hover:bg-white text-xs font-semibold uppercase tracking-wider transition-all duration-200 shadow-lg hover:scale-[1.01] active:scale-[0.99] disabled:opacity-50 disabled:pointer-events-none"
                    >
                      {isSubmitting ? (
                        <>
                          <div className="w-4 h-4 border-2 border-[#050505] border-t-transparent rounded-full animate-spin" />
                          <span>Sending your proposal…</span>
                        </>
                      ) : (
                        <>
                          <span>Submit Collaboration Proposal</span>
                          <Send className="w-3.5 h-3.5" />
                        </>
                      )}
                    </button>
                  </form>
                )}
              </AnimatePresence>
            </div>
          </div>

          {/* Right Column: Values, Tracks & Institutional Dossier (5 cols) */}
          <div className="lg:col-span-5 space-y-6">
            {/* Box 1: Why Build in the Open */}
            <div className="rounded-3xl border border-[#38383C] bg-[#090909] p-6 sm:p-7 space-y-3">
              <div className="flex items-center gap-2.5 text-xs font-mono text-[#D8D8DC] uppercase tracking-wider">
                <Sparkles className="w-4 h-4 text-[#F4F4F5]" />
                <span>Our Collaborative Philosophy</span>
              </div>
              <h3 className="text-lg font-semibold text-[#F4F4F5] tracking-tight">
                Peer-reviewed quantitative systems.
              </h3>
              <p className="text-xs text-[#A2A2A8] font-light leading-relaxed">
                Traditional hedge funds lock their algorithmic research behind proprietary siloes. ZILLERS believes
                the future of systematic intelligence is accelerated by open peer-review, transparent statistical
                validation, and collaborative machine learning.
              </p>
            </div>

            {/* Box 2: Institutional Standards */}
            <div className="rounded-3xl border border-[#38383C] bg-[#090909] p-6 sm:p-7 space-y-4">
              <div className="flex items-center gap-2.5 text-xs font-mono text-[#D8D8DC] uppercase tracking-wider">
                <ShieldCheck className="w-4 h-4 text-[#F4F4F5]" />
                <span>Engineering Standards</span>
              </div>

              <div className="space-y-3 text-xs">
                <div className="flex items-start gap-3">
                  <Cpu className="w-4 h-4 text-[#D8D8DC] mt-0.5 shrink-0" />
                  <div>
                    <h4 className="font-semibold text-[#F4F4F5]">Deterministic Risk Architecture</h4>
                    <p className="text-[#A2A2A8] text-[11px] font-light">
                      All execution and decision modules must conform to the 5-Gate governor and fail closed.
                    </p>
                  </div>
                </div>

                <div className="flex items-start gap-3">
                  <Layers className="w-4 h-4 text-[#D8D8DC] mt-0.5 shrink-0" />
                  <div>
                    <h4 className="font-semibold text-[#F4F4F5]">Statistical Validation Required</h4>
                    <p className="text-[#A2A2A8] text-[11px] font-light">
                      Algorithms require Deflated Sharpe Ratio (DSR), walk-forward cross-validation, and transaction cost modeling.
                    </p>
                  </div>
                </div>

                <div className="flex items-start gap-3">
                  <Code2 className="w-4 h-4 text-[#D8D8DC] mt-0.5 shrink-0" />
                  <div>
                    <h4 className="font-semibold text-[#F4F4F5]">Clean Python & C++ Ecosystem</h4>
                    <p className="text-[#A2A2A8] text-[11px] font-light">
                      Zero unvetted runtime dependencies. High test coverage (pytest) and reproducible environment locks.
                    </p>
                  </div>
                </div>
              </div>
            </div>

            {/* Box 3: Parent Organization Sponsorship */}
            <div className="rounded-3xl border border-[#222224] bg-[#050505] p-5 text-xs space-y-2 font-mono">
              <div className="flex items-center justify-between text-[#A2A2A8]">
                <span>PARENT ENTITY</span>
                <a
                  href="https://ziennexus.app/"
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-[#D8D8DC] hover:text-white font-semibold inline-flex items-center gap-1 transition-colors"
                  title="Visit Zien Organisation (ziennexus.app)"
                >
                  <span>ZIEN ORGANISATION</span>
                  <ExternalLink className="w-3 h-3 text-[#A2A2A8]" />
                </a>
              </div>
              <div className="flex justify-between text-[#A2A2A8] text-[11px]">
                <span>INCUBATION SECTOR</span>
                <span className="text-[#D8D8DC]">FinTech / Quantitative Trading</span>
              </div>
              <div className="flex justify-between text-[#A2A2A8] text-[11px]">
                <span>LICENSE TYPE</span>
                <span className="text-[#D8D8DC]">MIT</span>
              </div>
              <div className="pt-2 text-[10px] text-[#A2A2A8]/70 border-t border-[#222224] leading-relaxed">
                Accepted researchers receive direct compute allocation grants for local GPU training and market depth ingest clusters.
              </div>
            </div>
          </div>
        </div>
      </div>
    </section>
  );
};
