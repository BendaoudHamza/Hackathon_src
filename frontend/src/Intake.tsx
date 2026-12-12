import { useEffect, useMemo, useRef, useState, type ChangeEvent, type ReactNode } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import {
  AlertTriangle, ArrowLeft, ArrowRight, CalendarDays, Check, CheckCircle2, ChevronDown, ClipboardList,
  CloudUpload, FileJson, FileText, FolderOpen, Layers3, LoaderCircle, Save, ShieldCheck, X,
} from 'lucide-react';
import {
  ACCEPTED_ATTACHMENTS, MAX_ATTACHMENT_BYTES, MAX_ATTACHMENTS, attachmentCategories, blankClaimFields,
  getImportReferences, getWarnings, parseClaimImport, suggestCategory, validateClaimFields,
  type Attachment, type AttachmentCategory, type Claim, type ClaimFields, type Policy,
} from './domain';
import { store } from './store';
import { AttachmentPreview, AttachmentThumbnail } from './Preview';
import './intake.css';

const steps = [
  { title: 'Incident details', caption: 'Describe the incident', icon: ClipboardList },
  { title: 'Insurance policy', caption: 'Find the policy record', icon: ShieldCheck },
  { title: 'Supporting evidence', caption: 'Add photos and documents', icon: FolderOpen },
  { title: 'Review and submit', caption: 'Check the claim package', icon: CheckCircle2 },
];

const incidentTypes = [
  ['collision', 'Collision'], ['mechanical_failure', 'Mechanical failure'], ['theft', 'Theft'],
  ['glass_damage', 'Glass damage'], ['other', 'Other'],
];

const reporters = [['policyholder', 'Policyholder'], ['representative', 'Representative'], ['third_party', 'Third party'], ['other', 'Other']];
const emptyAttachments: Attachment[] = [];
const fieldLabels: Partial<Record<keyof ClaimFields, string>> = {
  claimId: 'Claim ID', incidentDate: 'Incident date', incidentDescription: 'Incident description', incidentType: 'Incident type',
  estimatedAmount: 'Estimated amount', policyId: 'Policy ID', reportedBy: 'Reported by', currency: 'Currency', declaredAt: 'Declaration timestamp',
};

type PendingFile = {
  id: string;
  file: File;
  category: AttachmentCategory;
  reference: string;
  status: 'ready' | 'uploading' | 'failed';
  error?: string;
  replaces?: Attachment;
};

type FieldsErrors = ReturnType<typeof validateClaimFields>;
type Imports = ReturnType<typeof parseClaimImport>;

function readableError(error: unknown) {
  return error instanceof Error ? error.message : 'The operation failed. Try again.';
}

function formatSize(bytes: number) {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

function enumLabel(value: string) {
  return value.replace(/[_-]/g, ' ').replace(/^./, (first) => first.toUpperCase());
}

function Field({ label, htmlFor, error, children, wide }: { label: string; htmlFor: string; error?: string; children: ReactNode; wide?: boolean }) {
  return <div className={`field${wide ? ' intake-field-wide' : ''}`}>
    <label htmlFor={htmlFor}>{label}</label>
    {children}
    {error && <span className="field-error" id={`${htmlFor}-error`}>{error}</span>}
  </div>;
}

function Notice({ children, type = 'warning' }: { children: ReactNode; type?: 'warning' | 'error' | 'success' }) {
  const Icon = type === 'success' ? CheckCircle2 : AlertTriangle;
  return <div className={`intake-notice ${type}`} role={type === 'error' ? 'alert' : 'status'}><Icon size={17} /><div>{children}</div></div>;
}

function PolicySummary({ policy }: { policy: Policy }) {
  return <div className="intake-policy-summary">
    <div className="intake-policy-header"><span className="intake-tile-icon"><ShieldCheck size={20} /></span><div><strong>{policy.policyId}</strong><small>{enumLabel(policy.product)}</small></div><span className="intake-marker success"><Check size={13} /> Policy found</span></div>
    <dl className="intake-definition-grid">
      <div><dt>Effective date</dt><dd>{policy.effectiveFrom ?? 'Unavailable'}</dd></div>
      <div><dt>Expiration date</dt><dd>{policy.effectiveTo ?? 'Unavailable'}</dd></div>
      <div><dt>Deductible</dt><dd>€{policy.deductibleEur.toLocaleString('en')}</dd></div>
      <div><dt>Coverage</dt><dd>{policy.coverage.map(enumLabel).join(', ') || 'Unavailable'}</dd></div>
      <div><dt>Contract</dt><dd>{policy.contractRef ?? 'Unavailable'}</dd></div>
    </dl>
  </div>;
}

export default function Intake() {
  const { id } = useParams();
  const navigate = useNavigate();
  const [step, setStep] = useState(0);
  const [fields, setFields] = useState(blankClaimFields);
  const [newDraftId] = useState(() => crypto.randomUUID());
  const [claim, setClaim] = useState<Claim | null>(null);
  const [originalPayload, setOriginalPayload] = useState<unknown>();
  const [baseline, setBaseline] = useState(() => JSON.stringify(fields));
  const [dirtyImport, setDirtyImport] = useState(false);
  const [errors, setErrors] = useState<FieldsErrors>({});
  const [loadingDraft, setLoadingDraft] = useState(Boolean(id));
  const [draftError, setDraftError] = useState('');
  const [policies, setPolicies] = useState<Policy[]>([]);
  const [loadingPolicies, setLoadingPolicies] = useState(true);
  const [policyError, setPolicyError] = useState('');
  const [pending, setPending] = useState<PendingFile[]>([]);
  const [imports, setImports] = useState<Imports>([]);
  const [selectedImport, setSelectedImport] = useState('0');
  const [importName, setImportName] = useState('');
  const [dragging, setDragging] = useState(false);
  const [previewId, setPreviewId] = useState<string>();
  const [busy, setBusy] = useState('');
  const [autosavePaused, setAutosavePaused] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const operation = useRef(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const importInput = useRef<HTMLInputElement>(null);
  const replaceInput = useRef<HTMLInputElement>(null);
  const replacing = useRef<Attachment | undefined>(undefined);
  const heading = useRef<HTMLHeadingElement>(null);

  const attachments = claim?.attachments ?? emptyAttachments;
  const references = useMemo(() => getImportReferences(originalPayload), [originalPayload]);
  const policy = policies.find((item) => item.policyId === fields.policyId.trim()) ?? null;
  const warnings = useMemo(() => getWarnings(fields, policy, attachments, originalPayload), [attachments, fields, originalPayload, policy]);
  const dirty = baseline !== JSON.stringify(fields) || dirtyImport || pending.length > 0;

  useEffect(() => {
    let active = true;
    if (id) {
      void store.getClaim(id).then((saved) => {
        if (!active) return;
        if (!saved) {
          setDraftError('This draft is unavailable. Check the claim ID and your account.');
          return;
        }
        if (saved.status !== 'draft') {
          void navigate(`/claims/${saved.id}`, { replace: true });
          return;
        }
        const hydrated = Object.fromEntries(Object.keys(blankClaimFields()).map((key) => [key, saved[key as keyof ClaimFields]])) as unknown as ClaimFields;
        setClaim(saved);
        setFields(hydrated);
        setBaseline(JSON.stringify(hydrated));
        setOriginalPayload(saved.originalPayload);
      }).catch((problem: unknown) => { if (active) setDraftError(readableError(problem)); })
        .finally(() => { if (active) setLoadingDraft(false); });
    }
    return () => { active = false; };
  }, [id, navigate]);

  useEffect(() => {
    let active = true;
    void store.getPolicies().then((records) => { if (active) setPolicies(records); })
      .catch((problem: unknown) => { if (active) setPolicyError(readableError(problem)); })
      .finally(() => { if (active) setLoadingPolicies(false); });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    if (!dirty) return;
    function beforeUnload(event: BeforeUnloadEvent) {
      event.preventDefault();
      event.returnValue = '';
    }
    function onLink(event: MouseEvent) {
      if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      const node = event.target;
      const link = node instanceof Element ? node.closest<HTMLAnchorElement>('a[href]') : null;
      if (!link || link.hasAttribute('download') || link.target === '_blank' || link.origin !== window.location.origin || link.pathname === window.location.pathname) return;
      if (!window.confirm('Leave this claim? Unsaved changes will be lost.')) {
        event.preventDefault();
        event.stopPropagation();
      }
    }
    window.addEventListener('beforeunload', beforeUnload);
    document.addEventListener('click', onLink, true);
    return () => {
      window.removeEventListener('beforeunload', beforeUnload);
      document.removeEventListener('click', onLink, true);
    };
  }, [dirty]);

  useEffect(() => {
    if (!claim || !dirty || pending.length || busy || autosavePaused) return;
    const timer = window.setTimeout(() => {
      if (operation.current) return;
      operation.current = true;
      setBusy('Autosaving draft…');
      void store.saveDraft({ id: claim.id, expectedUpdatedAt: claim.updatedAt, fields, originalPayload, warnings }).then((saved) => {
        setClaim(saved);
        setBaseline(JSON.stringify(fields));
        setDirtyImport(false);
      }).catch((problem: unknown) => {
        setAutosavePaused(true);
        setError(`Autosave paused. Use Save draft to retry. ${readableError(problem)}`);
      }).finally(() => {
        operation.current = false;
        setBusy('');
      });
    }, 2200);
    return () => window.clearTimeout(timer);
  }, [autosavePaused, busy, claim, dirty, fields, originalPayload, pending.length, warnings]);

  async function run(label: string, action: () => Promise<void>) {
    if (operation.current) return;
    operation.current = true;
    setBusy(label);
    setMessage('');
    setError('');
    try {
      await action();
    } catch (problem) {
      setError(readableError(problem));
    } finally {
      operation.current = false;
      setBusy('');
    }
  }

  function change<K extends keyof ClaimFields>(key: K, value: ClaimFields[K]) {
    setFields((current) => ({ ...current, [key]: value }));
    setErrors((current) => ({ ...current, [key]: undefined }));
    setMessage('');
  }

  function changeStep(next: number) {
    setStep(next);
    setMessage('');
    setError('');
    requestAnimationFrame(() => heading.current?.focus());
  }

  function applyImport(choice: Imports[number]) {
    if (attachments.length || pending.length) throw new Error('Remove the existing attachments before importing another claim.');
    setOriginalPayload(choice.originalPayload);
    setFields(choice.fields);
    setDirtyImport(true);
    setImports([]);
    setErrors({});
    changeStep(0);
    setMessage(`Imported ${choice.fields.claimId || 'claim'}. Review the populated fields before continuing.`);
  }

  async function readImport(event: ChangeEvent<HTMLInputElement>) {
    const file = event.currentTarget.files?.[0];
    event.currentTarget.value = '';
    if (!file) return;
    await run('Importing claim…', async () => {
      if (file.size > MAX_ATTACHMENT_BYTES) throw new Error('The claim JSON exceeds the allowed size.');
      const items = parseClaimImport(await file.text());
      setImportName(file.name);
      if (items.length === 1) applyImport(items[0]);
      else {
        setSelectedImport('0');
        setImports(items);
      }
    });
  }

  function queueFiles(files: File[], replacement?: Attachment) {
    setError('');
    setMessage('');
    const issues: string[] = [];
    const accepted = ACCEPTED_ATTACHMENTS.split(',').filter((value) => value.startsWith('.'));
    const queued: PendingFile[] = [];
    for (const file of files) {
      const extension = `.${file.name.split('.').at(-1)?.toLowerCase() ?? ''}`;
      if ((accepted.length && !accepted.includes(extension)) || file.size === 0 || file.size > MAX_ATTACHMENT_BYTES) {
        issues.push(`${file.name}: ${file.size > MAX_ATTACHMENT_BYTES ? 'file exceeds the size limit' : 'unsupported or empty file'}.`);
        continue;
      }
      if (attachments.length + pending.length + queued.length >= MAX_ATTACHMENTS) {
        issues.push(`This claim can hold up to ${MAX_ATTACHMENTS} attachments.`);
        break;
      }
      if (pending.concat(queued).some((item) => item.file.name === file.name && item.file.size === file.size && item.file.lastModified === file.lastModified)) {
        issues.push(`${file.name} is already selected.`);
        continue;
      }
      const matched = references.filter((reference) => reference.filename.toLowerCase() === file.name.toLowerCase());
      const reference = matched.length === 1 ? matched[0] : undefined;
      queued.push({
        id: crypto.randomUUID(), file, category: replacement?.category ?? reference?.category ?? suggestCategory(file),
        reference: replacement?.originalReference ?? reference?.path ?? '', status: 'ready', replaces: replacement,
      });
    }
    if (issues.length) setError(issues.join(' '));
    if (queued.length) setPending((current) => [...current, ...queued]);
  }

  function patchFile(fileId: string, patch: Partial<PendingFile>) {
    setPending((current) => current.map((file) => file.id === fileId ? { ...file, ...patch } : file));
  }

  async function persist() {
    const saved = await store.saveDraft({ id: claim?.id ?? newDraftId, expectedUpdatedAt: claim?.updatedAt, fields, originalPayload, warnings });
    setClaim(saved);
    setBaseline(JSON.stringify(fields));
    setDirtyImport(false);
    setAutosavePaused(false);
    return saved;
  }

  async function refreshAttachments(optimistic: Claim) {
    try { setClaim(await store.getClaim(optimistic.id) ?? optimistic); }
    catch { setClaim(optimistic); }
  }

  async function uploadFiles(files: PendingFile[]) {
    let saved = await persist();
    let hasFailures = false;
    let removeError = '';
    for (const item of files) {
      patchFile(item.id, { status: 'uploading', error: undefined });
      let attachment: Attachment;
      try {
        attachment = await store.uploadAttachment(saved.id, item.file, item.category, item.reference || undefined, item.replaces?.id, item.id);
      } catch (problem) {
        hasFailures = true;
        patchFile(item.id, { status: 'failed', error: readableError(problem) });
        continue;
      }
      let stored = [...saved.attachments.filter((entry) => entry.id !== attachment.id), attachment];
      if (item.replaces && item.replaces.id !== attachment.id) {
        try {
          await store.removeAttachment(item.replaces);
          stored = stored.filter((entry) => entry.id !== item.replaces?.id);
        } catch (problem) {
          removeError = `Replacement uploaded. The previous attachment could not be removed: ${readableError(problem)}`;
        }
      }
      saved = { ...saved, attachments: stored };
      setPending((current) => current.filter((file) => file.id !== item.id));
      setPreviewId((current) => current === item.id ? attachment.id : current);
      setClaim(saved);
    }
    if (removeError) setError(removeError);
    if (hasFailures) setError('Some files could not be uploaded. Retry or remove the affected files.');
    await refreshAttachments(saved);
    return !hasFailures && !removeError;
  }

  function saveDraft() {
    return run('Saving draft…', async () => {
      if (pending.length) {
        const uploaded = await uploadFiles(pending);
        if (!uploaded) return;
      } else await persist();
      setMessage('Draft saved. You can resume it from your claims list.');
    });
  }

  function advance() {
    return run('Checking claim…', async () => {
      const result = validateClaimFields(fields);
      if (step === 0) {
        delete result.policyId;
        setErrors(result);
        if (Object.values(result).some(Boolean)) return;
      }
      if (step === 1 && (result.policyId || !policy)) {
        setErrors({ policyId: result.policyId ?? (policyError ? 'Policy records are unavailable. Retry the lookup.' : 'Select a policy from the catalog.') });
        return;
      }
      if (step === 2 && pending.length && !(await uploadFiles(pending))) return;
      changeStep(step + 1);
    });
  }

  function submit() {
    return run('Submitting claim…', async () => {
      const savedClaim = await store.getClaim(claim?.id ?? newDraftId);
      if (savedClaim?.status === 'submitted') {
        void navigate(`/claims/${savedClaim.id}`, { replace: true });
        return;
      }
      const result = validateClaimFields(fields);
      if (!policy && !result.policyId) result.policyId = 'Select a policy from the catalog.';
      if (Object.values(result).some(Boolean)) {
        setErrors(result);
        changeStep(result.policyId ? 1 : 0);
        return;
      }
      if (pending.length || attachments.some((file) => file.status !== 'uploaded')) {
        changeStep(2);
        setError('Resolve outstanding uploads before submitting.');
        return;
      }
      const saved = await persist();
      await store.submitClaim(saved.id, saved.updatedAt);
      void navigate(`/claims/${saved.id}`, { replace: true });
    });
  }

  function removeAttached(file: Attachment) {
    return run('Removing attachment…', async () => {
      await store.removeAttachment(file);
      if (claim) await refreshAttachments({ ...claim, attachments: claim.attachments.filter((item) => item.id !== file.id) });
      setPreviewId((current) => current === file.id ? undefined : current);
    });
  }

  function updateReference(file: Attachment, path: string) {
    return run('Updating attachment reference…', async () => {
      const updated = await store.updateAttachmentReference(file, path || null);
      if (claim) await refreshAttachments({ ...claim, attachments: claim.attachments.map((attachment) => attachment.id === file.id ? updated : attachment) });
    });
  }

  function refetchPolicies() {
    return run('Looking up policies…', async () => {
      setPolicyError('');
      setLoadingPolicies(true);
      try { setPolicies(await store.getPolicies()); }
      catch (problem) { setPolicyError(readableError(problem)); }
      finally { setLoadingPolicies(false); }
    });
  }

  function fieldProps(key: keyof ClaimFields) {
    return {
      id: key, value: fields[key], 'aria-invalid': Boolean(errors[key]),
      'aria-describedby': errors[key] ? `${key}-error` : undefined,
      onChange: (event: ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) => change(key, event.target.value),
    };
  }

  if (loadingDraft) return <div className="card intake-pending" role="status"><LoaderCircle className="intake-spinner" size={22} /> Opening draft…</div>;
  if (draftError) return <Notice type="error">{draftError}</Notice>;

  const selectedFile = pending.find((item) => item.id === previewId);
  const selectedAttachment = attachments.find((item) => item.id === previewId && item.status === 'uploaded');
  const missingCount = references.filter((reference) => !attachments.some((item) => item.status === 'uploaded' && item.originalReference === reference.path)).length;

  return <div className="intake-page">
    <div className="intake-title-row">
      <div><h1>{id ? 'Resume claim draft' : 'New claim'}</h1><p className="subtle">Record an incident, select the policy, and attach the available evidence.</p></div>
      <button type="button" className="button secondary" onClick={() => void saveDraft()} disabled={Boolean(busy)}><Save size={16} /> Save draft</button>
    </div>

    <ol className="intake-steps" aria-label="Claim submission steps">
      {steps.map(({ title, caption, icon: Icon }, index) => <li key={title} className={index === step ? 'current' : index < step ? 'complete' : undefined} aria-current={index === step ? 'step' : undefined}>
        <button type="button" disabled={index >= step || Boolean(busy)} onClick={() => changeStep(index)}><span className="intake-step-icon">{index < step ? <Check size={17} /> : <Icon size={17} />}</span><span><strong>{title}</strong><small>{caption}</small></span></button>
      </li>)}
    </ol>

    <div className="intake-layout">
      <section className="card intake-form-card" aria-labelledby="intake-step-title">
        <header className="intake-form-header"><h2 id="intake-step-title" ref={heading} tabIndex={-1}>{steps[step].title}</h2><span className="intake-step-count">Step {step + 1} of {steps.length}</span></header>
        <div className="intake-form-body">
          {error && <Notice type="error">{error}</Notice>}
          {message && <Notice type="success">{message}</Notice>}
          <fieldset className="intake-fieldset" disabled={Boolean(busy)}>
            {step === 0 && <>
              <div className="intake-import-row">
                <span className="intake-tile-icon"><FileJson size={19} /></span>
                <div><strong>Import claim JSON</strong><small>Populate these fields from a sample claim or a claim bundle.</small></div>
                <button className="button secondary" type="button" onClick={() => importInput.current?.click()}>Import JSON</button>
                <input ref={importInput} type="file" accept=".json,application/json" aria-label="Import claim JSON file" onChange={(event) => void readImport(event)} hidden />
              </div>
              {imports.length > 1 && <div className="intake-select-import">
                <label htmlFor="import-claim">Choose a claim from {importName}</label>
                <div><select title="Choose supplied claim" id="import-claim" value={selectedImport} onChange={(event) => setSelectedImport(event.target.value)}>{imports.map((item, index) => <option key={`${item.fields.claimId}-${index}`} value={String(index)}>{item.fields.claimId || `Claim ${index + 1}`}</option>)}</select>
                  <button type="button" className="button secondary" onClick={() => void run('Importing claim…', async () => applyImport(imports[Number(selectedImport)]))}>Use this claim</button></div>
              </div>}
              <div className="intake-grid">
                <Field label="Claim ID" htmlFor="claimId" error={errors.claimId}><input placeholder="Claim identifier" {...fieldProps('claimId')} /></Field>
                <Field label="Domain" htmlFor="intake-domain"><input id="intake-domain" value="Automobile" readOnly /></Field>
                <Field label="Incident date" htmlFor="incidentDate" error={errors.incidentDate}><input type="date" {...fieldProps('incidentDate')} /></Field>
                <Field label="Incident type" htmlFor="incidentType" error={errors.incidentType}><select {...fieldProps('incidentType')}><option value="">Select an incident type</option>{fields.incidentType && !incidentTypes.some(([value]) => value === fields.incidentType) && <option value={fields.incidentType}>{enumLabel(fields.incidentType)}</option>}{incidentTypes.map(([value, label]) => <option value={value} key={value}>{label}</option>)}</select></Field>
                <Field label="Incident location" htmlFor="incidentLocation" error={errors.incidentLocation}><input placeholder="Example: Parking area A" {...fieldProps('incidentLocation')} /></Field>
                <Field label="Reported by" htmlFor="reportedBy" error={errors.reportedBy}><select {...fieldProps('reportedBy')}><option value="">Select who reported the claim</option>{fields.reportedBy && !reporters.some(([value]) => value === fields.reportedBy) && <option value={fields.reportedBy}>{enumLabel(fields.reportedBy)}</option>}{reporters.map(([value, label]) => <option value={value} key={value}>{label}</option>)}</select></Field>
                <Field label="Estimated amount" htmlFor="estimatedAmount" error={errors.estimatedAmount}><input type="number" min={0} step="0.01" inputMode="decimal" placeholder="0.00" {...fieldProps('estimatedAmount')} /></Field>
                <Field label="Currency" htmlFor="currency" error={errors.currency ? 'Use EUR for this claim.' : undefined}><select {...fieldProps('currency')}>
                  {fields.currency !== 'EUR' && <option value={fields.currency}>{fields.currency || 'Select currency'}{fields.currency && ' (unsupported)'}</option>}
                  <option value="EUR">EUR · Euro</option>
                </select></Field>
                <Field label="Incident description" htmlFor="incidentDescription" error={errors.incidentDescription} wide><textarea rows={4} placeholder="Describe the incident and visible damage" {...fieldProps('incidentDescription')} /></Field>
                <Field label="Declaration timestamp" htmlFor="intake-declared" error={errors.declaredAt} wide><input id="intake-declared" readOnly value={fields.declaredAt} placeholder="Recorded on submission" />
                  {fields.declaredAt && <button type="button" className="intake-text-button intake-clear-time" onClick={() => change('declaredAt', '')}>Use the submission timestamp</button>}
                </Field>
              </div>
            </>}

            {step === 1 && <>
              <p className="intake-step-description subtle">Select an existing policy to include its official record in the claim.</p>
              <Field label="Policy ID" htmlFor="policyId" error={errors.policyId}><input placeholder="Search by policy ID" list="intake-policies" {...fieldProps('policyId')} /><datalist id="intake-policies">{policies.map((entry) => <option value={entry.policyId} key={entry.policyId}>{entry.product}</option>)}</datalist></Field>
              {loadingPolicies && <div className="intake-inline-status" role="status"><LoaderCircle className="intake-spinner" size={16} /> Loading policy records…</div>}
              {policyError && <Notice type="error">Policy lookup failed. {policyError} <button type="button" className="button secondary" onClick={() => void refetchPolicies()}>Retry policy lookup</button></Notice>}
              {policy && <PolicySummary policy={policy} />}
              {!loadingPolicies && !policyError && !policy && <div className="intake-policy-options">
                <p className="subtle">{fields.policyId ? 'Choose a matching policy' : 'Available policies'}</p>
                {policies.filter((entry) => entry.policyId.includes(fields.policyId.trim().toUpperCase())).map((entry) => <button type="button" className="intake-policy-option" key={entry.policyId} onClick={() => change('policyId', entry.policyId)}><span><ShieldCheck size={16} /> {entry.policyId}</span><span className="subtle">{enumLabel(entry.product)} <ArrowRight size={15} /></span></button>)}
                {fields.policyId && !policies.some((entry) => entry.policyId.includes(fields.policyId.trim().toUpperCase())) && <Notice>Policy not found. Check the ID or clear the search to view all policies.</Notice>}
              </div>}
              {policy && warnings.filter((warning) => /policy|cover/i.test(warning)).map((warning) => <Notice key={warning}>{warning}</Notice>)}
            </>}

            {step === 2 && <>
              <p className="intake-step-description subtle">Upload photographs, repair estimates, or other supporting documents. Confirm each file’s category before uploading.</p>
              <div className={`intake-drop${dragging ? ' dragging' : ''}`} onDragOver={(event) => { event.preventDefault(); if (!busy) setDragging(true); }} onDragLeave={() => setDragging(false)} onDrop={(event) => { event.preventDefault(); setDragging(false); if (!busy) queueFiles(Array.from(event.dataTransfer.files)); }}>
                <span className="intake-upload-mark"><CloudUpload size={24} /></span><strong>Drag and drop evidence here</strong><small>JPG, PNG, WebP, PDF, TXT, JSON or SVG · {formatSize(MAX_ATTACHMENT_BYTES)} per file</small>
                <button className="button secondary" type="button" onClick={() => fileInput.current?.click()}>Browse files</button>
                <input ref={fileInput} type="file" multiple accept={ACCEPTED_ATTACHMENTS} aria-label="Select supporting evidence files" hidden onChange={(event) => { queueFiles(Array.from(event.currentTarget.files ?? [])); event.currentTarget.value = ''; }} />
                <input ref={replaceInput} type="file" accept={ACCEPTED_ATTACHMENTS} aria-label="Select replacement attachment" hidden onChange={(event) => { queueFiles(Array.from(event.currentTarget.files ?? []), replacing.current); replacing.current = undefined; event.currentTarget.value = ''; }} />
              </div>
              {references.length > 0 && <details className="intake-references" open={missingCount > 0}><summary><FileText size={16} /> Imported attachment references <span>{references.length - missingCount}/{references.length} matched</span><ChevronDown size={15} /></summary><ul>{references.map((reference, index) => <li key={`${reference.path}-${index}`}><code title={reference.path}>{reference.filename}</code><span>{attachments.some((item) => item.status === 'uploaded' && item.originalReference === reference.path) ? 'Matched' : 'Awaiting upload'}</span></li>)}</ul></details>}
              {pending.map((item) => <div className="intake-file-row" key={item.id}>
                <div className="intake-file-top"><AttachmentThumbnail filename={item.file.name} format={item.file.name.split('.').at(-1) ?? ''} load={async () => item.file} previewKey={item.id} /><div className="intake-file-name"><strong>{item.file.name}</strong><small>{formatSize(item.file.size)}{item.replaces ? ` · Replaces ${item.replaces.filename}` : ''}</small></div><span className={`intake-marker ${item.status}`}>{item.status === 'ready' ? 'Ready to upload' : item.status === 'failed' ? 'Upload failed' : 'Uploading…'}</span><button type="button" className="intake-icon-button" title={`Remove ${item.file.name}`} aria-label={`Remove ${item.file.name}`} onClick={() => setPending((current) => current.filter((entry) => entry.id !== item.id))}><X size={17} /></button></div>
                <div className="intake-file-controls"><label>Category<select value={item.category} onChange={(event) => patchFile(item.id, { category: event.target.value as AttachmentCategory })}>{Object.entries(attachmentCategories).map(([value, label]) => <option value={value} key={value}>{label}</option>)}</select></label>
                  {references.length > 0 && <label>Match imported attachment<select value={item.reference} onChange={(event) => patchFile(item.id, { reference: event.target.value })}><option value="">Choose a reference</option>{references.map((reference, index) => <option key={`${reference.path}-${index}`} value={reference.path} title={reference.path}>{reference.filename}</option>)}</select></label>}
                  <div className="intake-file-actions"><button type="button" className="button secondary" onClick={() => setPreviewId(item.id)}>Preview</button>{item.status === 'failed' && <button type="button" className="button secondary" onClick={() => void run('Retrying upload…', async () => { await uploadFiles([item]); })}>Retry</button>}</div>
                </div>
                {item.error && <p className="field-error" role="alert">{item.error}</p>}
              </div>)}
              {attachments.map((item) => <div className="intake-file-row" key={item.id}>
                <div className="intake-file-top"><AttachmentThumbnail filename={item.filename} format={item.status === 'uploaded' ? item.mime : ''} previewKey={item.id} load={() => store.getAttachmentPreview(item)} /><div className="intake-file-name"><strong>{item.filename}</strong><small>{attachmentCategories[item.category]} · {item.extension.toUpperCase()} · {formatSize(item.size)}</small></div><span className={`intake-marker ${item.status === 'uploaded' ? 'success' : 'failed'}`}>{item.status === 'uploaded' ? 'Stored' : enumLabel(item.status)}</span><button type="button" className="intake-icon-button" title={`Remove ${item.filename}`} aria-label={`Remove ${item.filename}`} onClick={() => void removeAttached(item)}><X size={17} /></button></div>
                <div className="intake-file-controls">
                  {item.status === 'uploaded' && references.length > 0 && <label>Match imported attachment<select value={item.originalReference ?? ''} onChange={(event) => void updateReference(item, event.target.value)}><option value="">Choose a reference</option>{references.map((reference, index) => <option key={`${reference.path}-${index}`} value={reference.path} title={reference.path}>{reference.filename}</option>)}</select></label>}
                  <div className="intake-uploaded-actions">{item.status === 'uploaded' && <button type="button" className="button secondary" onClick={() => setPreviewId(item.id)}>Preview</button>}<button type="button" className="button secondary" onClick={() => { replacing.current = item; replaceInput.current?.click(); }}>Replace</button></div>
                </div>
              </div>)}
              {pending.length > 0 && <button type="button" className="button secondary intake-upload-action" onClick={() => void run('Uploading evidence…', async () => { if (await uploadFiles(pending)) setMessage('Attachments stored.'); })}><CloudUpload size={17} /> Upload files ({pending.length})</button>}
              {selectedFile && <AttachmentPreview filename={selectedFile.file.name} format={selectedFile.file.name.split('.').at(-1) ?? ''} load={async () => selectedFile.file} previewKey={selectedFile.id} compact />}
              {selectedAttachment && <AttachmentPreview filename={selectedAttachment.filename} format={selectedAttachment.mime} previewKey={selectedAttachment.id} load={() => store.getAttachmentPreview(selectedAttachment)} compact />}
              {warnings.filter((warning) => /estimate|evidence|attachment/i.test(warning)).map((warning) => <Notice key={warning}>{warning}</Notice>)}
            </>}

            {step === 3 && <>
              <p className="intake-step-description subtle">Confirm the incident, policy and stored evidence before submitting.</p>
              <div className="intake-review-section"><header><h3><ClipboardList size={17} /> Incident</h3><button className="intake-text-button" type="button" onClick={() => changeStep(0)}>Edit incident</button></header>
                <dl className="intake-definition-grid"><div><dt>Claim ID</dt><dd>{fields.claimId}</dd></div><div><dt>Incident date</dt><dd>{fields.incidentDate}</dd></div><div><dt>Incident type</dt><dd>{enumLabel(fields.incidentType)}</dd></div><div><dt>Estimated amount</dt><dd>€{Number(fields.estimatedAmount).toLocaleString('en')}</dd></div><div><dt>Location</dt><dd>{fields.incidentLocation || 'Not provided'}</dd></div><div><dt>Description</dt><dd>{fields.incidentDescription}</dd></div></dl>
              </div>
              <div className="intake-review-section"><header><h3><ShieldCheck size={17} /> Policy</h3><button className="intake-text-button" type="button" onClick={() => changeStep(1)}>Edit policy</button></header>{policy && <p><strong>{policy.policyId}</strong> · {policy.coverage.map(enumLabel).join(', ')} · €{policy.deductibleEur} deductible</p>}</div>
              <div className="intake-review-section"><header><h3><FolderOpen size={17} /> Evidence ({attachments.length})</h3><button className="intake-text-button" type="button" onClick={() => changeStep(2)}>Edit attachments</button></header>{attachments.length ? <ul>{attachments.map((file) => <li key={file.id}><span>{file.filename}</span><span className="subtle">{attachmentCategories[file.category]} · {enumLabel(file.status)}</span></li>)}</ul> : <p className="subtle">No files attached.</p>}</div>
              {warnings.map((warning) => <Notice key={warning}>{warning}</Notice>)}
              {Object.entries(errors).filter(([, value]) => value).map(([key, value]) => <Notice key={key} type="error">{fieldLabels[key as keyof ClaimFields] ?? key}: {value}</Notice>)}
            </>}
          </fieldset>
        </div>
        <footer className="intake-form-footer">
          <button type="button" className="button secondary" disabled={step === 0 || Boolean(busy)} onClick={() => changeStep(step - 1)}><ArrowLeft size={16} /> Previous</button>
          <div className="intake-footer-actions">{busy && <span className="subtle" role="status"><LoaderCircle className="intake-spinner" size={15} /> {busy}</span>}
            {step < 3 ? <button type="button" className="button primary" disabled={Boolean(busy) || (step === 1 && loadingPolicies)} onClick={() => void advance()}>Continue <ArrowRight size={16} /></button>
              : <button type="button" className="button primary" disabled={Boolean(busy)} onClick={() => void submit()}>Submit claim <ArrowRight size={16} /></button>}
          </div>
        </footer>
      </section>

      <aside className="intake-sidebar" aria-label="Claim summary">
        <section className="card intake-summary"><div className="intake-summary-title"><span className="intake-tile-icon"><Layers3 size={18} /></span><h2>Claim summary</h2></div>
          <dl><div><dt>Claim ID</dt><dd>{fields.claimId || 'Pending'}</dd></div><div><dt>Incident</dt><dd>{fields.incidentType ? enumLabel(fields.incidentType) : 'Pending'}</dd></div><div><dt>Policy</dt><dd>{policy?.policyId ?? 'Pending'}</dd></div><div><dt>Stored attachments</dt><dd>{attachments.filter((file) => file.status === 'uploaded').length}</dd></div></dl>
          <div className="intake-summary-state"><span className="intake-marker"><span className="intake-dot" /> Draft</span><span className="subtle">{dirty ? 'Unsaved changes' : claim ? 'Saved draft' : 'New claim'}</span></div>
        </section>
        <div className="intake-helper"><CalendarDays size={17} /><p>Use the incident date from the claim. The declaration timestamp is recorded when you submit.</p></div>
      </aside>
    </div>
  </div>;
}
