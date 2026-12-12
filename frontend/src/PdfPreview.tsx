import { useEffect, useRef, useState } from 'react'
import { ChevronLeft, ChevronRight, LoaderCircle } from 'lucide-react'
import { getDocument, GlobalWorkerOptions, type PDFDocumentProxy, type RenderTask } from 'pdfjs-dist'
import workerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url'

GlobalWorkerOptions.workerSrc = workerUrl

export default function PdfPreview({ href, filename }: { href: string; filename: string }) {
  const [pdf, setPdf] = useState<PDFDocumentProxy>()
  const [pageNumber, setPageNumber] = useState(1)
  const [painted, setPainted] = useState(0)
  const [error, setError] = useState('')
  const canvasRef = useRef<HTMLCanvasElement>(null)

  useEffect(() => {
    let active = true
    const loading = getDocument({ url: href, isEvalSupported: false, enableXfa: false })
    void loading.promise.then((loaded) => {
      if (active) setPdf(loaded)
    }).catch(() => {
      if (active) setError('This PDF could not be opened. Download the original to view it.')
    })
    return () => { active = false; void loading.destroy().catch(() => undefined) }
  }, [href])

  useEffect(() => {
    if (!pdf) return
    let active = true
    let render: RenderTask | undefined
    void pdf.getPage(pageNumber).then(async (page) => {
      const canvas = canvasRef.current
      if (!active || !canvas) return
      const original = page.getViewport({ scale: 1 })
      const scale = Math.min(1.6, 1050 / original.width, 1500 / original.height)
      const viewport = page.getViewport({ scale })
      canvas.width = Math.max(1, Math.ceil(viewport.width))
      canvas.height = Math.max(1, Math.ceil(viewport.height))
      render = page.render({ canvas, viewport })
      await render.promise
      if (active) setPainted(pageNumber)
    }).catch(() => {
      if (active) setError('This PDF page could not be displayed. Download the original to view it.')
    })
    return () => { active = false; render?.cancel() }
  }, [pageNumber, pdf])

  const ready = painted === pageNumber && !error
  return <div className="pdf-viewer">
    {pdf && <div className="pdf-pagination" aria-label="PDF pages">
      <button type="button" className="icon-button" aria-label="Previous PDF page" disabled={pageNumber <= 1} onClick={() => { setError(''); setPageNumber(pageNumber - 1) }}><ChevronLeft size={16} /></button>
      <span>Page {pageNumber} of {pdf.numPages}</span>
      <button type="button" className="icon-button" aria-label="Next PDF page" disabled={pageNumber >= pdf.numPages} onClick={() => { setError(''); setPageNumber(pageNumber + 1) }}><ChevronRight size={16} /></button>
    </div>}
    {!ready && <p className="attachment-preview-empty" role={error ? 'alert' : 'status'}>{error || <><LoaderCircle size={16} className="intake-spinner" /> Rendering PDF page…</>}</p>}
    <div className="pdf-sheet" hidden={!ready}><canvas ref={canvasRef} role="img" aria-label={`PDF preview of ${filename}`} /></div>
  </div>
}
