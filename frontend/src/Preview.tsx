import { Download, FileText, ImageOff, LoaderCircle } from 'lucide-react';
import { lazy, Suspense, useEffect, useRef, useState } from 'react';
import './intake.css';

const PdfPreview = lazy(() => import('./PdfPreview'));

type PreviewProps = {
  filename: string;
  format: string;
  load: () => Promise<Blob>;
  previewKey?: string;
  compact?: boolean;
};

type PreviewResult = {
  key: string;
  href?: string;
  message?: string;
  text?: string;
  truncated?: boolean;
};

const mimeTypes: Record<string, string> = {
  jpg: 'image/jpeg',
  jpeg: 'image/jpeg',
  png: 'image/png',
  webp: 'image/webp',
  svg: 'image/svg+xml',
  pdf: 'application/pdf',
  txt: 'text/plain',
  json: 'application/json',
};

const textLimit = 48 * 1024;

function imageMimeType(format: string) {
  const value = format.toLowerCase();
  const mime = mimeTypes[value] ?? value;
  return ['image/jpeg', 'image/png', 'image/webp', 'image/svg+xml'].includes(mime) ? mime : null;
}

export function AttachmentThumbnail({ filename, format, load, previewKey }: PreviewProps) {
  const [thumbnail, setThumbnail] = useState<{ key: string; href: string }>();
  const loader = useRef(load);
  const mime = imageMimeType(format);
  const key = `${previewKey ?? filename}/${mime}`;

  useEffect(() => { loader.current = load; }, [load]);
  useEffect(() => {
    if (!mime) return;
    let active = true;
    let href: string | undefined;
    void loader.current().then((blob) => {
      if (!active) return;
      href = URL.createObjectURL(blob.slice(0, blob.size, mime));
      setThumbnail({ key, href });
    }).catch(() => { /* Full preview reports loading errors. */ });
    return () => {
      active = false;
      if (href) URL.revokeObjectURL(href);
    };
  }, [key, mime]);

  return <span className="intake-tile-icon intake-thumbnail" aria-hidden="true">
    {mime && thumbnail?.key === key ? <img alt="" src={thumbnail.href} /> : <FileText size={17} />}
  </span>;
}

export function AttachmentPreview({ filename, format, load, previewKey, compact }: PreviewProps) {
  const [response, setResponse] = useState<PreviewResult>();
  const loadBlob = useRef(load);
  const mime = mimeTypes[format.toLowerCase()] ?? format.toLowerCase();
  const assetKey = `${previewKey ?? filename}/${mime}`;
  const isImage = Boolean(imageMimeType(mime));
  const isText = mime === 'text/plain' || mime === 'application/json';
  const isPdf = mime === 'application/pdf';
  const result = response?.key === assetKey ? response : undefined;

  useEffect(() => {
    loadBlob.current = load;
  }, [load]);

  useEffect(() => {
    let active = true;
    let objectUrl: string | undefined;
    async function open() {
      try {
        const blob = await loadBlob.current();
        const text = isText ? await blob.slice(0, textLimit).text() : undefined;
        if (!active) return;
        const safeMime = isImage || isPdf || isText ? mime : 'application/octet-stream';
        objectUrl = URL.createObjectURL(blob.slice(0, blob.size, safeMime));
        setResponse({ key: assetKey, href: objectUrl, text, truncated: isText && blob.size > textLimit });
      } catch (error) {
        if (active) setResponse({ key: assetKey, message: error instanceof Error ? error.message : 'Could not open this attachment.' });
      }
    }

    void open();
    return () => {
      active = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [assetKey, isImage, isPdf, isText, mime]);

  if (!result) return <div className="attachment-preview-empty" role="status"><LoaderCircle size={17} className="intake-spinner" /> Opening attachment…</div>;
  if (result.message || !result.href) return <div className="attachment-preview-empty" role="alert"><ImageOff size={17} /> {result.message ?? 'Attachment unavailable.'}</div>;

  return <section className={`attachment-preview${compact ? ' compact' : ''}`} aria-label={`Preview of ${filename}`}>
    <div className="attachment-preview-toolbar">
      <span title={filename}><FileText size={15} /> {filename}</span>
      <a href={result.href} download={filename} className="button secondary preview-download"><Download size={15} /> Download</a>
    </div>
    {isImage && <div className="attachment-preview-image"><img alt={filename} src={result.href} /></div>}
    {isPdf && <Suspense fallback={<p className="attachment-preview-empty" role="status">Opening the PDF viewer…</p>}><PdfPreview key={result.href} href={result.href} filename={filename} /></Suspense>}
    {isText && <div className="attachment-preview-text" tabIndex={0}><pre>{result.text}</pre>{result.truncated && <p className="subtle">Preview shortened. Download to view the full document.</p>}</div>}
    {!isImage && !isPdf && !isText && <div className="attachment-preview-empty">Download this file to view it.</div>}
  </section>;
}
